"""Serialized, recoverable human-authored governance/settings transactions."""
from copy import deepcopy
from dataclasses import asdict
import base64
import json
import os
from pathlib import Path
import re
import threading
from uuid import uuid4

from bot_registry import load_registry


class CatalogConflict(ValueError):
    pass


class AgentCatalog:
    _locks_guard = threading.Lock()
    _locks = {}

    def __init__(self, registry_path: Path, data_dir: Path, vault: Path):
        self.registry_path, self.data_dir, self.vault = map(Path, (registry_path, data_dir, vault))
        self.settings_path = self.data_dir / 'agent-settings.json'
        self.journal_path = self.data_dir / 'agent-catalog-journal.json'
        with self._locks_guard:
            self.lock = self._locks.setdefault(str(self.registry_path.resolve()).lower(), threading.RLock())
        self._safe(self.data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        with self.lock:
            self._reload()
            self._provision_existing()

    def _provision_existing(self):
        from agent_memory import AgentMemory
        for agent in self.snapshot()["bots"]:
            folder = self.vault / "Agents" / agent["id"]
            self._safe(folder / "Identity.md")
            if (folder / "Identity.md").exists():
                continue
            journal = {"registry": self.registry, "settings": self.settings if self.settings_path.exists() else None,
                       "created_identity": agent["id"], "created_folder": not folder.exists()}
            self._atomic(self.journal_path, journal)
            try:
                AgentMemory(self.vault, self.data_dir).provision(agent)
                self.journal_path.unlink()
            except BaseException:
                self._restore(journal)
                self.journal_path.unlink()
                raise

    def _reload(self):
        # Every public read/mutation calls this under the registry lock. A
        # retained rollback journal is a barrier: never load partial files or
        # start a replacement transaction until recovery has completed.
        self._recover()
        self.registry = json.loads(self.registry_path.read_text(encoding='utf-8'))
        load_registry(self.registry_path)
        self.settings = (json.loads(self.settings_path.read_text(encoding='utf-8'))
                         if self.settings_path.exists() else {'revision': 0, 'agents': {}})

    @staticmethod
    def _safe(path):
        if any(part.is_symlink() or (hasattr(part, 'is_junction') and part.is_junction())
               for part in (path, *path.parents)):
            raise ValueError('Symlinked catalog/provisioning paths are unsupported')

    @staticmethod
    def _atomic(path, value):
        AgentCatalog._safe(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + '.' + uuid4().hex + '.tmp')
        try:
            with temporary.open('w', encoding='utf-8') as stream:
                json.dump(value, stream, ensure_ascii=False, indent=2)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)

    def _restore(self, journal):
        # Recovery deliberately uses the primitive, independent of a failed
        # operation writer. Journal remains present if recovery also fails.
        # Provisioning an existing identity never edits governance/settings.
        if not journal.get('created_identity'):
            AgentCatalog._atomic(self.registry_path, journal['registry'])
            if journal['settings'] is None:
                self.settings_path.unlink(missing_ok=True)
            else:
                AgentCatalog._atomic(self.settings_path, journal['settings'])
        for agent_id, previous in journal.get('updated_identities', {}).items():
            if not re.fullmatch(r'[a-z][a-z0-9-]*', agent_id):
                raise ValueError('Invalid journal identity')
            path = self.vault / 'Agents' / agent_id / 'Identity.md'
            self._safe(path)
            if previous is None:
                path.unlink(missing_ok=True)
            else:
                AgentCatalog._atomic_bytes(path, base64.b64decode(previous, validate=True))
        folder = journal.get('created_id') or journal.get('created_identity')
        if folder:
            path = self.vault / 'Agents' / folder
            self._safe(path)
            (path / 'Identity.md').unlink(missing_ok=True)
            if path.exists() and (journal.get('created_id') or journal.get('created_folder')): path.rmdir()

    def _recover(self):
        self._safe(self.journal_path)
        if self.journal_path.exists():
            journal = json.loads(self.journal_path.read_text(encoding='utf-8'))
            identity = journal.get('created_id') or journal.get('created_identity')
            if identity and not re.fullmatch(r'[a-z][a-z0-9-]*', identity):
                raise ValueError('Invalid journal agent identity')
            self._restore(journal)
            self.journal_path.unlink()

    def snapshot(self):
        with self.lock:
            self._reload()
            bots = []
            for definition in load_registry(self.registry_path).values():
                record = asdict(definition)
                record.update(color='#F2B36D' if definition.id == 'atlas' else '#79B8D2',
                              instructions='', revision=0)
                record.update(self.settings['agents'].get(definition.id, {}))
                record['memory_path'] = str(self.vault / 'Agents' / definition.id)
                bots.append(record)
            return deepcopy({'revision': self.settings['revision'], 'bots': bots})

    @staticmethod
    def _validate(payload, create=False):
        if not isinstance(payload, dict) or not payload or set(payload) - {'name', 'role', 'instructions', 'color'}:
            raise ValueError('Unsupported agent settings fields')
        if create and not {'name', 'role'} <= set(payload):
            raise ValueError('Name and role are required')
        for key, value in payload.items():
            limit = {'instructions': 12000, 'role': 2000, 'name': 80, 'color': 7}[key]
            if not isinstance(value, str) or len(value) > limit or (key != 'instructions' and not value.strip()):
                raise ValueError('Invalid agent ' + key)
        if 'name' in payload and any(c in payload['name'] for c in '/\\'):
            raise ValueError('Names cannot contain path separators')
        if payload.get('role', '').strip() == 'main_manager':
            raise ValueError('Atlas is the sole main manager')
        if 'color' in payload and not re.fullmatch(r'#[0-9a-fA-F]{6}', payload['color']):
            raise ValueError('Color must be #RRGGBB')

    @staticmethod
    def _atomic_bytes(path, value):
        AgentCatalog._safe(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + '.' + uuid4().hex + '.tmp')
        try:
            with temporary.open('wb') as stream:
                stream.write(value)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)

    @staticmethod
    def _atomic_text(path, value):
        AgentCatalog._atomic_bytes(path, value.encode('utf-8'))

    def _commit(self, registry, settings, created_id=None, *, identities=None):
        journal = {'registry': self.registry, 'settings': self.settings if self.settings_path.exists() else None,
                   'created_id': created_id}
        folder = self.vault / 'Agents' / created_id if created_id else None
        for path in (self.registry_path, self.settings_path, self.journal_path, folder or self.vault): self._safe(path)
        if folder and folder.exists(): raise ValueError('Agent memory path already exists')
        identities = identities or {}
        journal['updated_identities'] = {}
        for agent_id in identities:
            path = self.vault / 'Agents' / agent_id / 'Identity.md'
            self._safe(path)
            journal['updated_identities'][agent_id] = base64.b64encode(path.read_bytes()).decode('ascii') if path.exists() else None
        self._atomic(self.journal_path, journal)
        try:
            if folder:
                from agent_memory import AgentMemory
                agent = dict(next(a for a in registry['agents'] if a['id'] == created_id))
                agent['instructions'] = settings['agents'][created_id]['instructions']
                AgentMemory(self.vault, self.data_dir).provision(agent)
            self._atomic(self.registry_path, registry)
            self._atomic(self.settings_path, settings)
            for agent_id, content in identities.items():
                self._atomic_text(self.vault / 'Agents' / agent_id / 'Identity.md', content)
            self.journal_path.unlink()  # commit point; startup rolls back any retained journal
        except BaseException:
            self._restore(journal)
            self.journal_path.unlink()
            raise
        self.registry, self.settings = registry, settings

    def create(self, payload):
        self._validate(payload, True)
        with self.lock:
            self._reload()
            base = re.sub(r'[^a-z0-9]+', '-', payload['name'].lower()).strip('-')[:48]
            if not base or not base[0].isalpha(): base = 'agent-' + base
            existing = {a['id'] for a in self.registry['agents']}
            agent_id, suffix = base, 2
            while agent_id in existing or (self.vault / 'Agents' / agent_id).exists():
                agent_id, suffix = f'{base}-{suffix}', suffix + 1
            registry, settings = deepcopy(self.registry), deepcopy(self.settings)
            registry['agents'].append(dict(id=agent_id, name=payload['name'].strip(), role=payload['role'].strip(),
                                          manager='atlas', status='active', responsibilities=[payload['role'].strip()]))
            settings['revision'] += 1
            settings['agents'][agent_id] = dict(color=payload.get('color', '#79B8D2'),
                                              instructions=payload.get('instructions', ''), revision=1)
            self._commit(registry, settings, agent_id)
            return next(b for b in self.snapshot()['bots'] if b['id'] == agent_id)

    def update(self, agent_id, payload, expected_revision):
        self._validate(payload)
        if not isinstance(agent_id, str) or not re.fullmatch(r'[a-z][a-z0-9-]*', agent_id): raise ValueError('Invalid agent ID')
        if agent_id == 'atlas' and 'role' in payload: raise ValueError('Atlas root role is immutable')
        with self.lock:
            current = next((b for b in self.snapshot()['bots'] if b['id'] == agent_id), None)
            if current is None: raise ValueError('Unknown agent')
            if type(expected_revision) is not int or expected_revision != current['revision']:
                raise CatalogConflict('Settings changed; refresh and retry')
            registry, settings = deepcopy(self.registry), deepcopy(self.settings)
            agent = next(a for a in registry['agents'] if a['id'] == agent_id)
            for key in ('name', 'role'):
                if key in payload: agent[key] = payload[key].strip()
            if 'role' in payload: agent['responsibilities'] = [agent['role']]
            entry = settings['agents'].setdefault(agent_id, {})
            entry.update({k: v for k, v in payload.items() if k in ('color', 'instructions')})
            entry['revision'] = current['revision'] + 1
            settings['revision'] += 1
            identities = {}
            if set(payload) & {'name', 'role', 'instructions'}:
                identity_path = self.vault / 'Agents' / agent_id / 'Identity.md'
                self._safe(identity_path)
                previous = identity_path.read_bytes().decode('utf-8') if identity_path.exists() else ''
                # Keep manual notes and original identity intact, while appending
                # a readable, authoritative revision with the current settings.
                identities[agent_id] = (previous + '\n\n## Registered settings revision\n\n'
                    + f'Revision: {entry["revision"]}\nName: {agent["name"]}\nID: {agent_id}\n'
                    + f'Manager: {agent["manager"] or "root"}\nRole: {agent["role"]}\n\n'
                    + 'Instructions:\n' + entry.get('instructions', '') + '\n')
            self._commit(registry, settings, identities=identities)
            return next(b for b in self.snapshot()['bots'] if b['id'] == agent_id)

    def delete(self, agent_id):
        if agent_id == 'atlas':
            raise ValueError('Atlas root manager cannot be deleted')
        if not isinstance(agent_id, str) or not re.fullmatch(r'[a-z][a-z0-9-]*', agent_id):
            raise ValueError('Invalid agent ID')
        with self.lock:
            self._reload()
            if not any(agent['id'] == agent_id for agent in self.registry['agents']):
                raise ValueError('Unknown agent')
            registry, settings = deepcopy(self.registry), deepcopy(self.settings)
            registry['agents'] = [agent for agent in registry['agents'] if agent['id'] != agent_id]
            settings['agents'].pop(agent_id, None)
            settings['revision'] = settings.get('revision', 0) + 1
            self._commit(registry, settings)
            return {'ok': True, 'id': agent_id}
