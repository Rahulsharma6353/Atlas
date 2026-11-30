"""Shared validated execution; generated bot content never enters chat consent."""

import json
import re

from llm_brain import parse_plan
from bot_planner import get_bot, parse_bot_plan
from request_policy import is_information_question

_UNSELECTED = object()


def _validate_request(bot_id, message, plan, source):
    get_bot(bot_id)
    if not isinstance(message, str) or not message.strip() or not isinstance(source, str):
        raise ValueError('Invalid bot execution request')
    return parse_bot_plan(json.dumps(plan), set())


def plain_task_executor(message, selected=_UNSELECTED):
    """A plain request starts. A question still needs the second check."""
    if selected is not _UNSELECTED:
        return selected
    if not is_information_question(message):
        return 'core'
    return None


def select_execution(bot_id: str, message: str, plan: dict, source: str):
    """Read-only executor selection, safe to discard after cancellation.

    Coordination may wait for this remote decision separately from dispatch.
    No memory writes, engine submissions, or process launches occur here.
    """
    parsed = _validate_request(bot_id, message, plan, source)
    if parsed['kind'] not in ('task', 'image'):
        return None
    import server
    if parsed['kind'] == 'task' and not server.read_json_file(server.SETTINGS_FILE, {}).get('system_control_enabled', True):
        raise RuntimeError('System control is off in Settings')
    return server.decide_execution(message, parsed)


def execute_plan(bot_id: str, message: str, plan: dict, source: str, *,
                 executor_decision=_UNSELECTED, before_dispatch=None) -> dict:
    parsed = _validate_request(bot_id, message, plan, source)
    # All generated execution, including direct bot chat, has bot provenance.
    return _execute_plan(message, parsed, 'bot', bot_id=bot_id, executor_decision=executor_decision,
                         before_dispatch=before_dispatch)


def _execute_plan(message: str, plan: dict, source: str, *,
                  bot_id="atlas", executor_decision=_UNSELECTED, before_dispatch=None) -> dict:
    """Shared dispatch. Coordinator supplies a selected decision and guard.

    The coordinator holds its lock through dispatch and the guard checks its
    cancellation event/deadline immediately before each effect. Ordinary
    direct/legacy callers retain their existing selection/dispatch behavior.
    """
    import server
    plan = parse_plan(json.dumps(plan))
    routing = {'engine': 'llm', 'model': server.current_model(), 'action': plan['kind']}
    answer = plan['answer']
    task = None
    image_job = None
    state = 'replied'
    if plan['kind'] == 'memory':
        if not re.search(r'\b(?:remember|save|store|memorize|note)\b', message, re.I) or not plan['memory'].strip():
            raise ValueError('Memory changes require a save or remember request')
        if before_dispatch:
            before_dispatch()
        if bot_id == 'atlas':
            from task_memory import save_to_profile
            save_to_profile(server.VAULT, plan['memory'])
            answer = 'Saved to Atlas profile.'
            state = 'completed'
        else:
            from agent_memory import AgentMemory
            path = AgentMemory(server.VAULT, server.DATA).save_lesson(bot_id, plan['memory'], before_write=before_dispatch)
            answer = 'Saved to Obsidian for ' + bot_id + ': ' + path.name
            state = 'completed'
    elif plan['kind'] == 'image':
        executor = server.decide_execution(message, plan) if executor_decision is _UNSELECTED else executor_decision
        if not executor:
            answer = 'Please clarify what image you want to generate. Nothing was generated.'
            state = 'needs-clarification'
        else:
            if before_dispatch:
                before_dispatch()
            image_job = server.IMAGES.submit(plan['image'])
            routing['executor'] = executor
            answer = 'Local image generation started. Open Images to follow progress.'
            state = image_job.get('state', 'unknown')
    elif plan['kind'] == 'task':
        if not server.read_json_file(server.SETTINGS_FILE, {}).get('system_control_enabled', True):
            raise RuntimeError('System control is off in Settings')
        if executor_decision is not _UNSELECTED:
            executor = executor_decision
        else:
            executor = server.decide_execution(message, plan) or plain_task_executor(message)
        if not executor:
            answer = 'The executor could not confirm this plan. Please clarify the target or task. Nothing was changed.'
            routing['action'] = 'needs-clarification'
            state = 'needs-clarification'
        elif plan['steps']:
            if before_dispatch:
                before_dispatch()
            task = server.BROWSER_ACTIONS.submit(message, plan['steps'], source)
            routing['executor'] = executor
            answer = 'Working on it with ' + executor.capitalize() + '. I will tell you when it is done.'
        else:
            literal = plan['command']
            cleaned_lit = server.clean_command(literal)
            import bot_computer
            bc_probe = re.match(r'^(?:open|launch|visit|browse|start|go\s+to|search|show)\b', cleaned_lit, re.I)
            if not bc_probe:
                raise ValueError('The plan needs a supported literal launch or owner-scoped skill')
            if before_dispatch:
                before_dispatch()
            bc_res = bot_computer.manager(server.DATA).handle_chat_command(bot_id, cleaned_lit, vault_path=server.VAULT, data_dir=server.DATA)
            if bc_res is not None:
                answer = bc_res['answer']
                state = 'started'
                routing['executor'] = executor
                routing['action'] = 'bot-computer'
            else:
                result = server.quick_action(cleaned_lit)
                if not result:
                    local_res = server.local_response(cleaned_lit, {'engine': 'llm', 'action': 'task'}, source=source)
                    if isinstance(local_res, tuple):
                        result = local_res
                    elif isinstance(local_res, dict) and local_res.get('answer'):
                        result = (local_res['answer'], (local_res.get('routing') or {}).get('action', 'task'))
                if not result:
                    raise ValueError('The plan requested an unsupported launch')
                answer = result[0]
                state = 'started'
                routing['executor'] = executor
        if task is not None:
            state = task.get('state', 'unknown')
    response = {'answer': answer, 'notes': [], 'routing': routing, 'state': state,
                'job_ids': [job['id'] for job in (task, image_job) if job is not None and job.get('id')],
                'approval_required': state == 'awaiting_approval'}
    if task is not None:
        response['task'] = task
    if image_job is not None:
        response['image_job'] = image_job
    return response
