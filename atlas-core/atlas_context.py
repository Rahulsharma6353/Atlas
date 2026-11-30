"""Atlas-owned, selected-agent context; model transports only receive data."""
import copy
import json
import re


def bounded_history(history):
    if not isinstance(history, list) or any(not isinstance(turn, (tuple, list)) or len(turn) != 2
            or turn[0] not in ('user', 'assistant', 'User', 'Atlas') or not isinstance(turn[1], str) for turn in history):
        raise ValueError('Invalid selected bot history')
    result, remaining = [], 12000
    for role, text in reversed(history[-10:]):
        if not remaining:
            break
        excerpt = text[-min(6000, remaining):]
        remaining -= len(excerpt)
        result.append(['User' if role in ('user', 'User') else 'Atlas', excerpt])
    return list(reversed(result))


def build_context(bot_id, message, history, task_context, skill_summaries, *, bot_context=None, fast_mode=False):
    # Reuse the existing scoped memory/permission boundary, without another store.
    import server
    if not isinstance(bot_id, str) or not re.fullmatch(r'[a-z][a-z0-9-]*', bot_id):
        raise ValueError('Invalid bot ID')
    if not isinstance(message, str) or not message.strip():
        raise ValueError('Enter a message')
    if task_context is not None and not isinstance(task_context, dict):
        raise ValueError('Invalid task context')
    identity = bot_context
    if identity is None and task_context is not None and 'catalog_bots' in task_context:
        identity = task_context['catalog_bots'].get(bot_id)
        if identity is None:
            raise ValueError('Bot is not in captured task catalog')
    if identity is None:
        from bot_planner import get_bot
        from dataclasses import asdict
        try:
            identity = asdict(get_bot(bot_id))
        except ValueError:
            # Legacy Atlas callers can precede governance runtime initialization.
            if bot_id != 'atlas':
                raise
    if identity is not None and (not isinstance(identity, dict) or identity.get('id') != bot_id):
        raise ValueError('Invalid selected context identity')
    selected_history = bounded_history(history[-4:] if fast_mode else history)
    settings = server.read_json_file(server.SETTINGS_FILE, {})
    notes = server.memories(message, bot_id)
    observations = {}
    screen_ask = bool(re.search(r'\b(?:screen|active window|visible|cursor|open|window|app|monitor|display|watching)\b', message, re.I))
    if settings.get('screen_access_enabled', True):
        observed = server.local_screen_question(server.clean_command(message))
        if observed:
            observations['desktop_status'] = str(observed)[:6000]
        if (not fast_mode) or screen_ask:
            watched = None
            try:
                import screen_watch
                watched = screen_watch.prompt_view() if screen_watch.current(False)['running'] else None
            except Exception:
                watched = None
            if watched and 'app' in watched:
                observations['live_screen'] = watched          # kept fresh in the background: no wait
            else:
                try:
                    from screen_context import live_screen_snapshot
                    observations['live_screen'] = live_screen_snapshot(max_controls=15)
                except Exception:
                    pass
            if not (watched and 'app' in watched) and screen_ask:
                try:
                    # Accessibility trees can be large; retain bounded controls only.
                    window = copy.deepcopy(server.active_window_context())
                    if isinstance(window, dict) and isinstance(window.get('controls'), list):
                        window['controls'] = window['controls'][:40]
                    encoded = json.dumps(window, ensure_ascii=False)
                    observations['active_window'] = window if len(encoded) <= 12000 else encoded[:12000]
                except Exception:
                    observations['active_window_error'] = 'Active window observation unavailable.'
    else:
        observations['screen_access'] = 'disabled'
    browser_ask = bool(re.search(r'\b(?:browser|website|webpage|page|url|link|tab|site|save\s+this|search)\b', message, re.I))
    if (not fast_mode) or browser_ask:
        try:
            import bot_computer
            bc_ctx = bot_computer.manager(server.DATA).prompt_context(bot_id)
            if bc_ctx:
                observations['live_browser'] = bc_ctx[:2400]
        except Exception:
            pass
    note_cap = 2 if fast_mode else 5
    note_len = 500 if fast_mode else 1800
    state = {'request': message, 'history': selected_history, 'observations': observations,
             'notes': [{'path': n['path'], 'excerpt': n['excerpt'][:note_len]} for n in notes[:note_cap]],
             'skills': [] if fast_mode else copy.deepcopy([s for s in (skill_summaries or []) if isinstance(s, dict) and s.get('owner') == bot_id][:80]),
             'voice_input': ('Atlas hears the user through the microphone voice listener (wake word "Atlas"). '
                             'Spoken requests arrive here as transcribed text, so if this request was spoken, Atlas heard it. '
                             'Reply directly with ONLY what was asked in 1 to 2 short sentences — no extra info, no filler, and match the user\'s language.'),
             'settings': {'system_control': settings.get('system_control_enabled', True),
                          'browser_control': settings.get('browser_launch_enabled', True)}}
    
    if bot_id == 'atlas':
        from task_memory import read_profile, preferences
        profile = read_profile(server.VAULT)
        prefs = preferences(server.DATA)
        if profile or prefs:
            state['profile'] = {'text': profile[:600 if fast_mode else 2000], 'preferences': prefs}
        try:
            import reminders
            pending = reminders.list_reminders(server.DATA, status='pending')
            if pending:
                state['reminders'] = [f"{r['due_iso']}: {r['text']}" for r in pending[:5 if fast_mode else 10]]
        except Exception:
            pass
    try:
        import memory_orchestrator
        sm_prof = memory_orchestrator.orchestrator(server.DATA).profile_prompt(bot_id)
        if sm_prof:
            state['supermemory_profile'] = sm_prof[:450 if fast_mode else 900]
    except Exception:
        pass

    if task_context is not None:
        # Cancellation/deadline and typed captures control transport locally;
        # only public task metadata belongs in inference state.
        public_context = {key: value for key, value in task_context.items()
                          if key not in {'cancel', 'deadline', 'provider_snapshot', 'human_teaching', 'human_skill_draft', 'skill_summaries'}}
        state['task_context'] = copy.deepcopy(public_context)
    if identity is not None:
        state['bot'] = copy.deepcopy(identity)
    # Lessons and reference notes stay on this agent. A missing store must not break the turn.
    if not fast_mode:
        try:
            from agent_memory import AgentMemory
            lessons = AgentMemory(server.VAULT, server.DATA).recent_lessons(bot_id)
            if lessons:
                state['owned_lessons'] = lessons
        except Exception:
            pass
    try:
        from bot_knowledge import KnowledgeStore
        reference = KnowledgeStore(server.DATA).relevant(bot_id, message)
        if reference:
            state['reference_knowledge'] = reference[:2] if (fast_mode and isinstance(reference, list)) else reference
    except Exception:
        pass
    try:
        from task_memory import relevant_learned_qa
        learned_qa = relevant_learned_qa(server.DATA, message, bot_id=bot_id, limit=2 if fast_mode else 4)
        if learned_qa:
            state['learned_qa'] = learned_qa
    except Exception:
        pass
    return state
