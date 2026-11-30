"""Checked human skill controls sharing the canonical coordination lifecycle."""
from core_router import TurnDecision


def skill_permissions(runtime, steps):
    settings = runtime.read_json_file(runtime.SETTINGS_FILE, {})
    if not settings.get('system_control_enabled', True):
        raise ValueError('System control is off in Atlas Settings.')
    if steps and not settings.get('screen_access_enabled', True):
        raise ValueError('Screen access is off in Atlas Settings.')
    browser = any(not s['action'].startswith('desktop_') and s['action'] != 'launch_app' for s in steps)
    if browser and not settings.get('browser_launch_enabled', True):
        raise ValueError('Browser control is off in Atlas Settings.')


class SkillApi:
    def __init__(self, service):
        self.service = service

    @staticmethod
    def route(path):
        prefix = '/api/bots/agents/'
        if not path.startswith(prefix):
            return None
        parts = path[len(prefix):].split('/')
        if len(parts) not in (2, 3, 4) or parts[1] != 'skills' or any(not p for p in parts):
            return None
        return parts

    def get(self, path, query):
        from bot_api import fields, BotApiError
        parts = self.route(path)
        if parts is None or len(parts) != 2:
            raise BotApiError('Not found', 404)
        fields(query, ())
        return dict(bot_id=parts[0], skills=self.service.skills.list(parts[0]))

    def post(self, path, payload, *, source='user'):
        from bot_api import BotApiError
        from agent_catalog import CatalogConflict
        parts = self.route(path)
        if parts is None:
            raise BotApiError('Not found', 404)
        if source != 'user':
            raise ValueError('Skill changes and tests require an explicit human action')
        if not isinstance(payload, dict):
            raise ValueError('Skill request must be an object')
        service = self.service
        owner = parts[0]
        with service.coordinator.lock:
            try:
                if len(parts) == 2:
                    return service.skills.create(owner, payload)
                identity = parts[2]
                if len(parts) == 3 and identity == 'draft':
                    text_req = str(payload.get('text') or payload.get('request') or '').strip()
                    if not text_req or len(text_req) > 1000:
                        raise ValueError('Provide a skill description between 1 and 1000 characters')
                    snapshot = service.runtime.provider_snapshot()
                    if snapshot.mode != 'local_only':
                        try:
                            from skill_learning import validate_draft
                            proposal = validate_draft(service.skill_learning.draft_skill(owner, text_req, snapshot))
                            return service.skills.create(owner, proposal)
                        except Exception:
                            pass
                    import re
                    raw_name = str(payload.get('name') or text_req[:48]).strip()
                    slug = re.sub(r'[^a-z0-9]+', '-', raw_name.lower()).strip('-')[:40] or 'custom-skill'
                    fallback = {
                        'name': raw_name[:80] or 'Custom Skill',
                        'description': text_req[:240],
                        'trigger': str(payload.get('trigger') or slug.replace('-', ' '))[:120],
                        'parameters': {},
                        'steps': [
                            {'action': 'launch_app', 'target': 'notepad'},
                            {'action': 'desktop_verify_text', 'target': 'Notepad', 'app': 'notepad'},
                        ],
                        'checks': [1],
                    }
                    return service.skills.create(owner, fallback)
                if 'expected_revision' not in payload:
                    raise ValueError('expected_revision is required')
                revision = payload['expected_revision']
                if len(parts) == 3:
                    return service.skills.update(owner, identity,
                        {k: v for k, v in payload.items() if k != 'expected_revision'}, revision)
                operation = parts[3]
                if operation == 'enabled':
                    if set(payload) != {'enabled', 'expected_revision'}:
                        raise ValueError('Supply enabled and expected_revision only')
                    return service.skills.set_enabled(owner, identity, payload['enabled'], revision)
                if operation not in ('test', 'run'):
                    raise BotApiError('Not found', 404)
                if set(payload) != {'thread_id', 'parameters', 'expected_revision'}:
                    raise ValueError('Supply thread_id, parameters and expected_revision only')
                service._thread(payload['thread_id'], owner)
                invocation = service.skills.render(owner, identity, payload['parameters'], revision)
                capture = invocation['snapshot']
                if operation == 'run' and (capture['status'] != 'verified' or not capture['enabled']):
                    raise ValueError('Skill is not enabled and verified; test it first')
                skill_permissions(service.runtime, invocation['plan']['steps'])
                decision = TurnDecision(invocation['plan'], None, 'core', service.runtime.provider_snapshot(), capture)
                task = service._start(payload['thread_id'], operation + ' skill ' + identity, first_decision=decision)
                return dict(task_id=task['id'], state=task['state'], bot_id=owner,
                            thread_id=payload['thread_id'], skill_id=identity, revision=revision,
                            operation=operation, approval_required=False)
            except CatalogConflict as exc:
                raise BotApiError(str(exc), 409) from exc
            except OSError as exc:
                raise BotApiError('Skill could not be saved.', 500) from exc
