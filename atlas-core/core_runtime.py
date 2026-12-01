"""Local first preparation. Proposals are applied by the checked human/task paths."""
from copy import deepcopy
from dataclasses import asdict
import json
import re

from agent_teaching import validate_proposal
from bot_planner import get_bot, configured_bots, plan_for_bot, parse_bot_plan
from core_router import TurnDecision, reply, literal_launch, SCREEN_QUESTIONS
from model_contract import ProviderSnapshot, InferenceUnavailable
from request_policy import clarification, is_action_request, unsupported_action_reply

HELP = ('Core online. Try help, status, list agents, list skills, remember: <text>, '
        'learn: <text>, train: <text>, feed: <data>, search memory: <query>, set instructions: <text>, '
        'teach skill: <request>, or open notepad / open youtube. '
        'Connect a model for requests that need interpretation or reasoning.')


def lesson_alias(text):
    """learn: and train: save a lesson for this agent, the same way remember: does."""
    if not isinstance(text, str):
        return text
    stripped = text.strip()
    if stripped.casefold().startswith(('learn:', 'train:')):
        return 'remember:' + stripped.split(':', 1)[1]
    return text


class CoreRuntime:
    def __init__(self, *, provider_snapshot=None, planner=plan_for_bot, resolve_skill=None,
                 memory_search=None, screen_question=None, settings=None, skill_summaries=None):
        self.provider_snapshot = provider_snapshot
        self.planner, self.resolve_skill = planner, resolve_skill
        self.memory_search, self.screen_question = memory_search, screen_question
        self.settings = settings
        self.skill_summaries = skill_summaries

    def prepare(self, bot_id, message, history, task_context):
        if not isinstance(message, str) or not message.strip() or len(message) > 6000:
            raise ValueError('Enter a message of at most 6000 characters')
        if not isinstance(history, list) or any(not isinstance(turn, (tuple, list)) or len(turn) != 2 or turn[0] not in ('user', 'assistant') or not isinstance(turn[1], str) for turn in history):
            raise ValueError('Invalid selected bot history')
        if task_context is not None and not isinstance(task_context, dict):
            raise ValueError('Invalid task context')
        # Cancellation objects are shared; captured dictionaries are not.
        context = dict(task_context or {})
        if 'catalog_bots' in context:
            bots = deepcopy(context['catalog_bots'])
            if not isinstance(bots, dict) or bot_id not in bots or not isinstance(bots[bot_id], dict) or bots[bot_id].get('id') != bot_id:
                raise ValueError('Invalid selected captured identity')
            context['catalog_bots'] = bots
        else:
            get_bot(bot_id)
            bots = {key: asdict(value) for key, value in configured_bots().items()}
            context['catalog_bots'] = bots
        bot = bots[bot_id]
        if bot_id == 'atlas' and (bot.get('manager') is not None or bot.get('role') != 'main_manager'):
            raise ValueError('Atlas root governance is immutable')
        if bot_id != 'atlas' and (bot.get('manager') != 'atlas' or bot.get('role') == 'main_manager'):
            raise ValueError('Agents must remain managed by Atlas')
        snapshot = context.get('provider_snapshot')
        if snapshot is None:
            source = self.provider_snapshot
            if source is None:
                import server
                source = server.provider_snapshot
            snapshot = source() if callable(source) else source
        if not isinstance(snapshot, ProviderSnapshot): raise ValueError('Invalid captured provider snapshot')
        skills = deepcopy(context.get('skill_snapshot'))
        if self.skill_summaries is not None:
            context['skill_summaries'] = deepcopy(self.skill_summaries(bot_id))
        settings = self.settings
        if settings is None:
            import server
            settings = server.read_json_file(server.SETTINGS_FILE, {})
        settings = dict(settings)
        text = message.strip()
        lower = text.casefold().rstrip('.!?')
        def decision(plan=None, teaching=None, skill_snapshot=skills, origin='core', skill_proposal=None):
            return TurnDecision(plan, teaching, origin, snapshot, skill_snapshot, skill_proposal)
        def respond(answer): return decision(reply(answer))
        if text[0] in ('"', "'", '`'):
            return respond('Quoted text is treated as content. ' + HELP)
        if lower == 'help': return respond(HELP)
        if lower == 'status':
            return respond('Core online. ' + ('Local only; reasoning disabled.' if snapshot.mode == 'local_only'
                           else 'Selected model: ' + snapshot.provider + ' / ' + snapshot.model + '. Connection is not tested by this command.'))
        if text.casefold().startswith(('draft skill:', 'teach skill:')):
            request = text[12:].strip()
            if not request: return respond('Provide a skill request after draft skill: or teach skill:.')
            if snapshot.mode == 'local_only':
                return respond('Skill drafting needs a connected model. Create a draft manually with the skill editor.')
            draft = context.pop('human_skill_draft', None)
            if draft is None:
                return respond('Skill drafting requires the current checked human chat request.')
            if not callable(draft): raise ValueError('Invalid human skill drafting boundary')
            try:
                from skill_learning import validate_draft
                proposal = validate_draft(draft(request, snapshot))
            except InferenceUnavailable:
                return respond('The selected model is unavailable. Create a draft manually with the skill editor.')
            return decision(origin='provider', skill_proposal=proposal)
        if lower == 'list agents':
            return respond('\n'.join(item['id'] + ': ' + item['name'] for item in bots.values()))
        if lower == 'list skills':
            summaries = context.get('skill_summaries', [])
            owned = [s for s in summaries if s.get('owner') == bot_id and s.get('enabled', False)]
            return respond('\n'.join(s['id'] + ': ' + s.get('name', s['id']) for s in owned) or 'No enabled skills available for this agent.')
        if lower.startswith('feed:'):
            value = text.split(':', 1)[1].strip()
            if not value or len(value) > 20000:
                return respond('Write the data after feed:. Up to 20000 characters.')
            from bot_knowledge import KnowledgeStore
            import server
            try:
                KnowledgeStore(server.DATA).add(bot_id, {'kind': 'text', 'title': ' '.join(value.split())[:80] or 'Fed data', 'text': value})
            except ValueError as exc:
                return respond(str(exc))
            return respond('Saved in this bot\'s own knowledge. Later answers from this bot can use it. Other bots cannot.')
        text = lesson_alias(text)
        for prefix, field, limit in (('remember:', 'text', 6000), ('set instructions:', 'instructions', 12000), ('search memory:', 'query', 1000)):
            if text.casefold().startswith(prefix):
                value = text[len(prefix):].strip()
                if not value or len(value) > limit:
                    return respond('Provide nonempty text after ' + prefix)
                if field == 'query':
                    search = self.memory_search
                    if search is None:
                        import server
                        search = lambda owner, query: server.memories(query, owner)
                    notes = search(bot_id, value)
                    return respond('\n'.join(str(note.get('excerpt', note.get('text', '')))[:1800] if isinstance(note, dict) else str(note)[:1800] for note in notes[:5]) or 'No matching memory found for this agent.')
                teaching = {'kind': 'lesson', 'text': value} if field == 'text' else {'kind': 'role_update', 'changes': {'instructions': value}}
                return decision(teaching=validate_proposal(teaching))
        launch = literal_launch(text)
        if launch:
            category, command = launch
            if not settings.get('system_control_enabled', True) or category == 'browser' and not settings.get('browser_launch_enabled', True):
                return respond('Computer launching is off in Atlas Settings.')
            return decision({'kind': 'task', 'answer': 'Ready to ' + command + '.', 'steps': [], 'command': command, 'memory': ''})
        if re.match(r'^(?:open|launch|start|visit|go to|browse to)\s+(?:https?://|(?:[a-z0-9-]+\.)+[a-z]{2,}:)', text, re.I):
            return respond('Provide a supported HTTP or HTTPS URL without credentials or command separators.')
        if re.fullmatch(r"(?:ocr(?:\s+my)?\s+screen|read\s+(?:all\s+)?text\s+on\s+(?:my\s+)?screen|show\s+screen\s+marks|scan\s+screen\s+(?:marks|controls|elements)|list\s+open\s+windows)", lower):
            if not settings.get('screen_access_enabled', True):
                return respond('Screen access is off in Atlas Settings.')
            try:
                import computer_use, server
                cu_ans = computer_use.handle_chat_command(server.DATA, text, settings=settings)
                if cu_ans:
                    return respond(cu_ans[0])
            except Exception:
                pass
        from screen_context import is_screen_query
        if lower in SCREEN_QUESTIONS or is_screen_query(text):
            if not settings.get('screen_access_enabled', True): return respond('Screen access is off in Atlas Settings.')
            observe = self.screen_question or _screen_question
            try:
                answer = observe(text)
            except Exception:
                answer = None
            return respond(answer or 'The requested screen observation is unavailable. Try again when the desktop is accessible.')
        try:
            import grok_features, server
            gf_reply = grok_features.handle_chat_command(server.DATA, text, bot_id=bot_id)
            if gf_reply:
                return respond(gf_reply)
        except Exception:
            pass
        if self.resolve_skill:
            try:
                invocation = self.resolve_skill(bot_id, message)
            except ValueError as exc:
                return respond(str(exc))
            if invocation is not None:
                if not isinstance(invocation, dict) or invocation.get('owner') != bot_id:
                    raise ValueError('Skill invocation must belong to selected agent')
                plan = parse_bot_plan(json.dumps(invocation['plan']), set(bots))
                if plan['kind'] != 'task': raise ValueError('A skill invocation requires a task plan')
                if not settings.get('system_control_enabled', True):
                    return respond('System control is off in Atlas Settings.')
                browser = any(not step['action'].startswith('desktop_') and step['action'] != 'launch_app' for step in plan['steps'])
                if plan['command']:
                    skill_launch = literal_launch(plan['command'])
                    if skill_launch is None: raise ValueError('Unsupported local skill command')
                    browser = skill_launch[0] == 'browser'
                if browser and not settings.get('browser_launch_enabled', True):
                    return respond('Browser launching is off in Atlas Settings.')
                if plan['steps'] and not settings.get('screen_access_enabled', True):
                    return respond('Screen access is off in Atlas Settings.')
                return decision(plan, skill_snapshot=invocation['snapshot'])
        clarify = clarification(message)
        if clarify: return respond(clarify)
        if snapshot.mode == 'local_only':
            if is_action_request(text):
                return respond(unsupported_action_reply(text))
            local_ans = _local_memory_answer(bot_id, text)
            return respond(local_ans if local_ans else HELP)
        # The checked human entry point alone supplies this proposal callback.
        # Handoffs never carry it, and callbacks never become provider data.
        context.pop('human_skill_draft', None)
        human_teaching = context.pop('human_teaching', None)
        if human_teaching is not None:
            if not callable(human_teaching):
                raise ValueError('Invalid human teaching boundary')
            try:
                proposal = human_teaching()
            except InferenceUnavailable:
                if is_action_request(text):
                    return respond(unsupported_action_reply(text))
                local_ans = _local_memory_answer(bot_id, text)
                return respond(local_ans if local_ans else ('The selected model is unavailable. ' + HELP))
            if proposal is not None:
                return decision(teaching=validate_proposal(proposal), origin='provider')
        try:
            plan = self.planner(bot_id, message, deepcopy(history), context, provider_snapshot=snapshot,
                                cancel=context.get('cancel'), deadline=context.get('deadline'),
                                skill_summaries=deepcopy(context.get('skill_summaries')))
        except InferenceUnavailable:
            if is_action_request(text):
                return respond(unsupported_action_reply(text))
            local_ans = _local_memory_answer(bot_id, text)
            return respond(local_ans if local_ans else ('The selected model is unavailable. ' + HELP))
        except Exception:
            if is_action_request(text):
                return respond(unsupported_action_reply(text))
            local_ans = _local_memory_answer(bot_id, text)
            if local_ans:
                return respond(local_ans)
            raise
        return decision(plan=parse_bot_plan(json.dumps(plan), set(bots)), origin='provider')


def _local_memory_answer(bot_id, text):
    try:
        import server
        from task_memory import extract_personal_fact, save_to_profile, answer_from_local_memory
        fact = extract_personal_fact(text)
        if fact:
            save_to_profile(server.VAULT, fact)
            return f'Remembered in your local profile: {fact}'
        return answer_from_local_memory(server.DATA, server.VAULT, text, bot_id=bot_id)
    except Exception:
        return None


def _screen_question(message):
    from screen_context import describe_live_screen, active_window_context
    low = message.casefold()
    if re.fullmatch(r"(?:what(?:'s| is) (?:in|the) (?:the )?active window|describe (?:the )?active window|list controls in (?:the )?active window)[.!?]?", low):
        context = active_window_context()
        controls = '; '.join(item['type'] + ': ' + item['name'] for item in context['controls'])
        return 'Active window: ' + context['title'] + ('. Controls: ' + controls if controls else '.')
    return describe_live_screen(message, True)
