"""Versioned owner-scoped declarative skills; no execution or public verification."""
import base64
from copy import deepcopy
import json
from hashlib import sha256
from pathlib import Path
import re
import threading
from uuid import uuid4

from action_engine import validate_steps
from agent_catalog import AgentCatalog, CatalogConflict
from bot_planner import parse_bot_plan
from llm_brain import ACTIONS

_ID = re.compile(r'[a-z][a-z0-9-]*\Z')
_PARAMETER = re.compile(r'[a-z][a-z0-9_]*\Z')
_PLACEHOLDER = re.compile(r'\$\{([a-z][a-z0-9_]*)\}\Z')
_UNSET = object()
_FIELDS = {'name', 'description', 'trigger', 'parameters', 'steps', 'checks'}


class SkillCatalog:
    _guard = threading.Lock()
    _locks = {}

    def __init__(self, data_dir, shipped_dir, agent_memory, agent_catalog):
        self.directory = Path(data_dir) / 'skills'
        self.shipped_dir = Path(shipped_dir)
        self.memory, self.agents = agent_memory, agent_catalog
        self.journal = self.directory / '.transaction.json'
        for path in (self.directory, self.shipped_dir, self.memory.vault):
            AgentCatalog._safe(path)
        self.directory.mkdir(parents=True, exist_ok=True)
        with self._guard:
            self.lock = self._locks.setdefault(str(self.directory.resolve()).casefold(), threading.RLock())
        with self.lock:
            self._load()

    @staticmethod
    def _id(value):
        if not isinstance(value, str) or not _ID.fullmatch(value) or len(value) > 100:
            raise ValueError('Invalid skill or agent ID')
        return value

    def _owners(self):
        return {bot['id'] for bot in self.agents.snapshot()['bots']}

    def _owner(self, bot_id):
        self._id(bot_id)
        if bot_id not in self._owners():
            raise ValueError('Unknown agent')

    def _paths(self, owner, skill_id):
        self._owner(owner)
        self._id(skill_id)
        private = self.directory / (skill_id + '.json')
        summary = self.memory.vault / 'Agents' / owner / ('Skill-' + skill_id + '.md')
        for path in (private, summary, self.journal):
            AgentCatalog._safe(path)
        if not self.memory._allowed(owner, summary):
            raise ValueError('Invalid skill summary ownership path')
        return private, summary

    @staticmethod
    def _decode(value):
        return None if value is None else base64.b64decode(value, validate=True)

    def _restore(self, journal):
        if set(journal) != {'owner', 'id', 'json', 'summary'}:
            raise ValueError('Invalid skill transaction')
        paths = self._paths(journal['owner'], journal['id'])
        # Validate both rollback values before touching either file.
        previous = [self._decode(journal[key]) for key in ('json', 'summary')]
        for path, content in zip(paths, previous):
            if content is None:
                path.unlink(missing_ok=True)
            else:
                AgentCatalog._atomic_bytes(path, content)

    def _recover(self):
        AgentCatalog._safe(self.journal)
        if self.journal.exists():
            self._restore(json.loads(self.journal.read_text(encoding='utf-8')))
            self.journal.unlink()

    def _load(self):
        for path in (self.directory, self.shipped_dir):
            AgentCatalog._safe(path)
        self._recover()
        result = {}
        owners = self._owners()
        for directory, readonly in ((self.directory, False), (self.shipped_dir, True)):
            for path in sorted(directory.glob('*.json')):
                if path == self.journal:
                    continue
                AgentCatalog._safe(path)
                value = json.loads(path.read_text(encoding='utf-8'))
                if not readonly and isinstance(value, dict) and value.get('owner') not in owners:
                    continue
                self._record(value, owners)
                if path.stem != value['id']:
                    raise ValueError('Skill filename must match its ID')
                if value['id'] in result:
                    raise ValueError('Duplicate private/shipped skill ID')
                if readonly and (value['enabled'] or value['status'] != 'draft'):
                    raise ValueError('Shipped skills are disabled draft templates')
                result[value['id']] = (value, readonly)
        return result

    def _record(self, value, owners):
        if not isinstance(value, dict) or set(value) - (_FIELDS | {'id', 'owner', 'revision', 'status', 'enabled', 'provenance'}):
            raise ValueError('Unsupported skill fields')
        if not _FIELDS | {'id', 'owner', 'revision', 'status', 'enabled'} <= set(value):
            raise ValueError('Incomplete skill')
        self._id(value['id'])
        if not isinstance(value['owner'], str) or value['owner'] not in owners:
            raise ValueError('Unknown skill owner')
        if type(value['revision']) is not int or value['revision'] < 1 or type(value['enabled']) is not bool:
            raise ValueError('Invalid skill revision/enabled')
        if value['status'] not in ('draft', 'verified') or (value['enabled'] and value['status'] != 'verified'):
            raise ValueError('Invalid skill verification state')
        self._definition({key: value[key] for key in _FIELDS})
        if value['status'] == 'verified' and not value['checks']:
            raise ValueError('Verification requires explicit checks')
        if 'provenance' in value and (not isinstance(value['provenance'], dict) or len(json.dumps(value['provenance'])) > 4000):
            raise ValueError('Invalid provenance')

    @staticmethod
    def _definition(payload):
        if not isinstance(payload, dict) or set(payload) != _FIELDS:
            raise ValueError('Supply only skill definition fields')
        for key, limit in (('name', 80), ('description', 2000), ('trigger', 200)):
            text = payload[key]
            if not isinstance(text, str) or len(text) > limit or (key != 'description' and not text.strip()):
                raise ValueError('Invalid skill ' + key)
        parameters = payload['parameters']
        if not isinstance(parameters, dict) or len(parameters) > 16:
            raise ValueError('Invalid parameter schema')
        for name, schema in parameters.items():
            if not isinstance(name, str) or not _PARAMETER.fullmatch(name) or len(name) > 40 or not isinstance(schema, dict):
                raise ValueError('Invalid parameter name/schema')
            if schema.get('type') == 'string':
                if set(schema) - {'type', 'min_length', 'max_length'} or 'max_length' not in schema:
                    raise ValueError('Strings require bounded lengths')
                lower, upper = schema.get('min_length', 0), schema['max_length']
                if type(lower) is not int or type(upper) is not int or not 0 <= lower <= upper <= 1000 or upper < 1:
                    raise ValueError('Invalid string bounds')
            elif schema.get('type') == 'enum':
                values = schema.get('values')
                if set(schema) != {'type', 'values'} or not isinstance(values, list) or not 1 <= len(values) <= 50:
                    raise ValueError('Invalid enum')
                if any(not isinstance(v, str) or not v or len(v) > 1000 or '${' in v for v in values) or len(set(values)) != len(values):
                    raise ValueError('Invalid enum values')
            else:
                raise ValueError('Only bounded strings and enums are supported')
        steps, checks = payload['steps'], payload['checks']
        if not isinstance(steps, list) or not 1 <= len(steps) <= 8:
            raise ValueError('Give 1 to 8 skill steps')
        samples = []
        for step in steps:
            if not isinstance(step, dict) or set(step) - {'action', 'target', 'value', 'app'} or not isinstance(step.get('action'), str) or step['action'] not in ACTIONS:
                raise ValueError('Unsupported skill action/fields')
            sample = dict(step)
            for field, limit in (('target', 200), ('value', 1000), ('app', 80)):
                value = step.get(field, '')
                if not isinstance(value, str):
                    raise ValueError('Step fields must be text')
                match = _PLACEHOLDER.fullmatch(value)
                if match:
                    if match[1] not in parameters:
                        raise ValueError('Unknown parameter placeholder')
                    # Validate every literal field now; actual parameters are
                    # validated as a coherent rendered plan by render().
                    sample[field] = ('https://example.com' if step['action'] == 'open' else
                                     'Enter' if step['action'] in ('press', 'desktop_press') else
                                     'notepad' if step['action'] == 'launch_app' else 'x') if field == 'target' else ''
                elif '${' in value or len(value) > limit:
                    raise ValueError('Only bounded literal or whole-field placeholders are supported')
            samples.append(sample)
        SkillCatalog._plan(samples)
        if not isinstance(checks, list) or any(type(index) is not int or not 0 <= index < len(steps) or steps[index]['action'] not in ('verify_text', 'desktop_verify_text') for index in checks) or len(set(checks)) != len(checks):
            raise ValueError('Checks must be unique explicit verification step indexes')

    @staticmethod
    def _plan(steps):
        for step in steps:
            for field, limit in (('target', 200), ('value', 1000), ('app', 80)):
                if len(step.get(field, '')) > limit:
                    raise ValueError('Rendered field exceeds engine limits')
            if step['action'] in ('verify_text', 'desktop_verify_text') and not step.get('target', '').strip():
                raise ValueError('Verification requires explicit text')
            if not step['action'].startswith('desktop_') and step.get('app', ''):
                raise ValueError('Only desktop actions may set an app')
        parsed = parse_bot_plan(json.dumps(dict(kind='task', steps=steps)), set())
        clean = validate_steps(parsed['steps'])
        parsed['steps'] = [{key: value for key, value in step.items() if key != 'state'} for step in clean]
        return parsed

    def _write_summary(self, path, skill):
        text = ('# Skill: ' + skill['name'] + '\n\nOwner: ' + skill['owner'] + '\nID: ' + skill['id'] +
                '\nRevision: ' + str(skill['revision']) + '\nVerified: ' + str(skill['status'] == 'verified').lower() +
                '\nEnabled: ' + str(skill['enabled']).lower() + '\n\n' + skill['description'] +
                '\n\n```json\n' + json.dumps(skill, ensure_ascii=False, indent=2) + '\n```\n')
        AgentCatalog._atomic_text(path, text)

    def _commit(self, skill):
        private, summary = self._paths(skill['owner'], skill['id'])
        journal = dict(owner=skill['owner'], id=skill['id'])
        for key, path in (('json', private), ('summary', summary)):
            journal[key] = base64.b64encode(path.read_bytes()).decode('ascii') if path.exists() else None
        AgentCatalog._atomic(self.journal, journal)
        try:
            AgentCatalog._atomic(private, skill)
            self._write_summary(summary, skill)
            self.journal.unlink()  # Commit point; a retained journal is a read barrier.
        except BaseException:
            self._restore(journal)
            self.journal.unlink()
            raise
        return deepcopy(skill)

    def list(self, bot_id):
        with self.lock:
            self._owner(bot_id)
            return deepcopy([record for record, _ in self._load().values() if bot_id == 'atlas' or record['owner'] == bot_id])

    def create(self, bot_id, payload):
        self._definition(payload)
        with self.lock:
            self._owner(bot_id)
            records = self._load()
            skill_id = 'skill-' + uuid4().hex
            while skill_id in records:
                skill_id = 'skill-' + uuid4().hex
            return self._commit(dict(deepcopy(payload), id=skill_id, owner=bot_id, revision=1, status='draft', enabled=False))

    def _import_legacy(self, bot_id, payload, source_key, source_hash):
        """Trusted migration-only seam; source changes conflict, user edits survive."""
        self._definition(payload)
        if not isinstance(source_key, str) or not source_key or len(source_key) > 1000 or not isinstance(source_hash, str) or not re.fullmatch(r'[0-9a-f]{64}', source_hash):
            raise ValueError('Invalid legacy source identity/hash')
        with self.lock:
            self._owner(bot_id)
            identity = 'legacy-' + sha256((bot_id + '\0' + source_key).encode()).hexdigest()[:32]
            records = self._load()
            provenance = dict(legacy_source=source_key, source_hash=source_hash)
            existing = records.get(identity)
            if existing:
                if existing[1] or existing[0]['owner'] != bot_id or existing[0].get('provenance') != provenance:
                    raise CatalogConflict('Legacy source changed or ID collision; review explicitly')
                return deepcopy(existing[0])
            return self._commit(dict(deepcopy(payload), id=identity, owner=bot_id,
                                     revision=1, status='draft', enabled=False, provenance=provenance))

    def _get(self, bot_id, skill_id, expected_revision=_UNSET, *, mutable=False):
        self._owner(bot_id)
        self._id(skill_id)
        entry = self._load().get(skill_id)
        if entry is None or entry[0]['owner'] != bot_id:
            raise ValueError('Skill must belong to selected agent; delegate to its owner')
        value, readonly = entry
        if mutable and readonly:
            raise ValueError('Shipped templates are read-only; create a private copy')
        if expected_revision is not _UNSET and (type(expected_revision) is not int or expected_revision != value['revision']):
            raise CatalogConflict('Skill changed; refresh and retry')
        return deepcopy(value)

    def update(self, bot_id, skill_id, changes, expected_revision):
        if not isinstance(changes, dict) or not changes or set(changes) - _FIELDS:
            raise ValueError('Supply only editable skill definition fields')
        with self.lock:
            current = self._get(bot_id, skill_id, expected_revision, mutable=True)
            changed = deepcopy(current)
            changed.update(deepcopy(changes))
            self._definition({key: changed[key] for key in _FIELDS})
            if any(changed[key] != current[key] for key in ('steps', 'checks', 'parameters')):
                changed.update(status='draft', enabled=False)
            changed['revision'] += 1
            return self._commit(changed)

    def set_enabled(self, bot_id, skill_id, enabled, expected_revision):
        if type(enabled) is not bool:
            raise ValueError('Enabled must be boolean')
        with self.lock:
            current = self._get(bot_id, skill_id, expected_revision, mutable=True)
            if enabled and current['status'] != 'verified':
                raise ValueError('Test explicit checks successfully before enabling')
            current.update(enabled=enabled, revision=current['revision'] + 1)
            return self._commit(current)

    def render(self, bot_id, skill_id, parameters, expected_revision):
        with self.lock:
            skill = self._get(bot_id, skill_id, expected_revision)
            if not isinstance(parameters, dict) or set(parameters) != set(skill['parameters']):
                raise ValueError('Supply all declared parameters and no unknown parameters')
            for name, schema in skill['parameters'].items():
                value = parameters[name]
                if not isinstance(value, str) or '${' in value:
                    raise ValueError('Parameters must be literal text')
                if schema['type'] == 'enum':
                    valid = value in schema['values']
                else:
                    valid = schema.get('min_length', 0) <= len(value) <= schema['max_length']
                if not valid:
                    raise ValueError('Invalid parameter: ' + name)
            steps = deepcopy(skill['steps'])
            for step in steps:
                for field in ('target', 'value', 'app'):
                    match = _PLACEHOLDER.fullmatch(step.get(field, ''))
                    if match:
                        step[field] = parameters[match[1]]
            plan = self._plan(steps)
            snapshot = deepcopy(skill)
            snapshot['parameters_values'] = deepcopy(parameters)
            snapshot['rendered_steps'] = deepcopy(plan['steps'])
            return dict(owner=bot_id, plan=plan, snapshot=snapshot)

    def resolve(self, bot_id, message):
        if not isinstance(message, str):
            raise ValueError('Skill request must be text')
        with self.lock:
            self._owner(bot_id)
            records = self._load()
            match = re.fullmatch(r'run skill ([^\s]+)(?:\s+(.*))?', message.strip(), re.DOTALL)
            if match:
                skill = self._get(bot_id, match[1])
                try:
                    parameters = json.loads(match[2]) if match[2] else {}
                except (ValueError, TypeError):
                    raise ValueError('Supply trailing JSON parameters') from None
            else:
                candidates = [value for value, _ in records.values() if value['owner'] == bot_id and value['enabled'] and value['status'] == 'verified' and value['trigger'] == message.strip()]
                if not candidates:
                    return None
                if len(candidates) > 1:
                    raise ValueError('Ambiguous trigger; use an explicit skill ID')
                skill, parameters = candidates[0], {}
            if not skill['enabled'] or skill['status'] != 'verified':
                raise ValueError('Skill is not enabled and verified; test it first')
            return self.render(bot_id, skill['id'], parameters, skill['revision'])

    def record_run(self, skill_snapshot, task_snapshot):
        """Trusted coordinator-only result recording, never a public edit field.

        Evidence is read from the actual owned engine under its lock. The
        submission digest includes fill values without exposing those values.
        """
        from action_engine import steps_digest
        capture, task = deepcopy(skill_snapshot), deepcopy(task_snapshot)
        if not isinstance(capture, dict) or not isinstance(task, dict):
            raise ValueError('Invalid skill run capture')
        owner, identity, revision = capture['owner'], capture['id'], capture['revision']
        evidence, submission = task.get('skill_evidence', {}), task.get('skill_submission', {})
        expected_steps = capture.get('rendered_steps', [])
        checks = capture.get('checks', [])
        actual_steps = evidence.get('steps', [])
        progress = [dict(index=i, action=step.get('action'), state=step.get('state', 'pending'),
                         verification=step.get('verification', ''), result=step.get('result', '')[:500])
                    for i, step in enumerate(actual_steps)]
        matched = bool(expected_steps) and (
            task.get('origin_bot_id') == owner and task.get('current_bot', owner) == owner and
            task.get('skill_snapshot') == capture and
            submission.get('job_id') == evidence.get('job_id') and
            {'kind': 'browser', 'id': evidence.get('job_id')} in task.get('jobs', []) and
            submission.get('steps_digest') == evidence.get('steps_digest') == steps_digest(expected_steps) and
            len(actual_steps) == len(expected_steps))
        if matched:
            matched = all(all(actual.get(key, '') == expected.get(key, '') for key in ('action', 'target', 'app'))
                          for actual, expected in zip(actual_steps, expected_steps))
        passed = bool(matched and checks and task.get('state') == 'completed' and evidence.get('state') == 'completed'
                      and all(step.get('state') == 'done' for step in actual_steps)
                      and all(type(index) is int and 0 <= index < len(actual_steps) and
                              actual_steps[index].get('action') in ('verify_text', 'desktop_verify_text') and
                              actual_steps[index].get('verification') == 'verified' for index in checks))
        result = dict(task_id=task.get('id'), skill_id=identity, owner=owner, revision=revision,
                      state=task.get('state'), verified=False, checks=[dict(index=i,
                      state=actual_steps[i].get('state', 'pending') if i < len(actual_steps) else 'pending',
                      verification=actual_steps[i].get('verification', '') if i < len(actual_steps) else '') for i in checks],
                      progress=progress)
        with self.lock:
            current = self._get(owner, identity)
            if current['revision'] != revision:
                result['reason'] = 'Skill changed; this outcome belongs only to the captured revision.'
                return result
            if self._load()[identity][1]:
                result['reason'] = 'Shipped templates are read-only; create a private copy.'
                return result
            result['verified'] = passed
            result['reason'] = ('Declared checks passed in the owned completed run.' if passed else
                                'The captured run did not complete all declared verification checks.')
            provenance = deepcopy(current.get('provenance', {}))
            # Store bounded check outcomes in the same skill and Obsidian transaction.
            provenance['last_run'] = {k: v for k, v in result.items() if k != 'progress'}
            current['provenance'] = provenance
            if passed:
                current['status'] = 'verified'
            self._record(current, self._owners())
            self._commit(current)
        return result
