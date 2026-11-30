"""Private bot API service; the serving runtime constructs it lazily.

HTTP local access/content checks live in server.Handler. Browser payloads never
supply message authors or executor provenance. Approval is a dedicated human
control bound to the immutable coordination origin and exact retained job.
"""

import json
import re
import threading
import time

from bot_registry import load_registry, BotDefinition
from agent_catalog import AgentCatalog, CatalogConflict
from bot_store import BotStore
from bot_planner import configure_bots, plan_for_bot, parse_bot_plan
from bot_execution import execute_plan
from bot_coordinator import BotCoordinator
from agent_memory import AgentMemory
from agent_teaching import AgentTeaching, parse_teaching
from core_runtime import CoreRuntime
from skill_api import SkillApi
from skill_catalog import SkillCatalog
from skill_learning import SkillLearning, import_legacy, skill_summaries
from bot_knowledge import KnowledgeStore
from copy import deepcopy


class BotApiError(RuntimeError):
    def __init__(self, message, status):
        super().__init__(message)
        self.status = status


def fields(payload, required, optional=()):
    if not isinstance(payload, dict) or set(payload) - set(required) - set(optional) or not set(required) <= set(payload):
        raise ValueError('Unsupported or missing bot request fields')
    if any(not isinstance(payload[key], str) or not payload[key].strip() for key in required):
        raise ValueError('Bot request fields must be nonempty strings')


class BotApi:
    def __init__(self, runtime):
        self.runtime = runtime
        # Installer payloads live under an ``atlas`` staging directory while
        # an existing checkout keeps the registry at the Atlas root.  Prefer
        # the root location, then accept the staged location so an installed
        # package can boot its bots before a later repair normalizes files.
        registry_candidates = (
            runtime.ATLAS / 'agents' / 'registry.json',
            runtime.ATLAS / 'atlas' / 'agents' / 'registry.json',
        )
        registry = next((path for path in registry_candidates if path.is_file()), None)
        if registry is None:
            raise FileNotFoundError(registry_candidates[0])
        self.bots = load_registry(registry)
        configure_bots(self.bots)
        self.store = BotStore(runtime.DATA / 'bots.sqlite3', self.bots)
        self.catalog = AgentCatalog(registry, runtime.DATA, runtime.VAULT)
        memory = AgentMemory(runtime.VAULT, runtime.DATA)
        shipped = registry.parent.parent / 'skills' / 'definitions'
        self.skills = SkillCatalog(runtime.DATA, shipped, memory, self.catalog)
        self.legacy_skill_report = import_legacy(runtime.DATA, self.skills)
        self.skill_learning = SkillLearning(self.skills, runtime.provider_registry())
        self.core = CoreRuntime(provider_snapshot=runtime.provider_snapshot,
                                memory_search=lambda bot, query: memory.search(bot, query),
                                resolve_skill=self.skills.resolve,
                                skill_summaries=lambda bot: skill_summaries(self.skills, bot))
        self.coordinator = BotCoordinator(self.store, browser=runtime.BROWSER_ACTIONS, images=runtime.IMAGES,
                                          core_runtime=self.core, skill_catalog=self.skills)
        self.skill_api = SkillApi(self)
        self.teaching = AgentTeaching(self.catalog, memory)
        self.knowledge = KnowledgeStore(runtime.DATA)
        self._publish_catalog()
        self.lock = threading.Lock()
        self.thread_locks = {}

    def _publish_catalog(self):
        snapshot = self.catalog.snapshot()
        bots = {b['id']: BotDefinition(b['id'], b['name'], b['manager'], b['role'],
                                      tuple(b['responsibilities']), b['instructions'], b['revision'])
                for b in snapshot['bots']}
        self.bots = bots
        configure_bots(bots)
        self.store.publish_catalog(bots, snapshot)

    def _catalog_write(self, operation):
        with self.coordinator.lock:
            try:
                result = operation()
            except CatalogConflict as exc:
                raise BotApiError(str(exc), 409) from exc
            except OSError as exc:
                raise BotApiError('Agent settings could not be saved: ' + str(exc), 500) from exc
            self._publish_catalog()
            return result

    def delete_agent(self, agent_id, payload):
        """Archive the agent and its chats, then remove it. Atlas cannot be deleted."""
        fields(payload, ())
        if agent_id == 'atlas':
            raise BotApiError('Atlas root manager cannot be deleted', 403)

        def operation():
            if agent_id not in self.bots:
                raise ValueError('Unknown agent')
            record = self.store.export_bot(agent_id)
            active = {'queued', 'planning', 'working', 'awaiting_approval'}
            if any(task.get('state') in active for task in record['coordination_tasks']):
                raise BotApiError('Agent has an active task; stop it before deleting', 409)
            stamp = time.strftime('%Y%m%d-%H%M%S')
            archive_path = self.runtime.DATA / 'deleted-bots' / f'{agent_id}-{stamp}.json'
            agent = next(bot for bot in self.catalog.snapshot()['bots'] if bot['id'] == agent_id)
            identity = self.catalog.vault / 'Agents' / agent_id / 'Identity.md'
            archive = dict(record, bot_id=agent_id, deleted_at=stamp, agent=agent,
                           identity=identity.read_text(encoding='utf-8') if identity.is_file() else '')
            self.catalog._atomic(archive_path, archive)
            try:
                result = self.catalog.delete(agent_id)
                self.store.remove_bot(agent_id)
            except BaseException:
                archive_path.unlink(missing_ok=True)
                raise
            return dict(result, archive=str(archive_path))

        result = self._catalog_write(operation)
        from bot_knowledge import KnowledgeStore
        KnowledgeStore(self.runtime.DATA).archive(agent_id)
        try:
            skills_dir = self.runtime.DATA / 'skills'
            deleted_skills = self.runtime.DATA / 'deleted-bots' / f'{agent_id}-skills'
            if skills_dir.is_dir():
                for sp in list(skills_dir.glob('*.json')):
                    if sp.name == '.journal.json':
                        continue
                    try:
                        sdata = json.loads(sp.read_text(encoding='utf-8'))
                        if isinstance(sdata, dict) and sdata.get('owner') == agent_id:
                            deleted_skills.mkdir(parents=True, exist_ok=True)
                            sp.replace(deleted_skills / sp.name)
                    except Exception:
                        pass
            idx_file = self.runtime.DATA / 'agent-indexes' / f'{agent_id}.sqlite3'
            idx_file.unlink(missing_ok=True)
        except Exception:
            pass
        self.runtime.record_activity('bot-deleted', 'Delete bot ' + agent_id, 'archived to ' + result['archive'])
        return result

    def _knowledge(self, operation):
        try:
            return operation()
        except (OSError, RuntimeError) as exc:
            raise BotApiError('Knowledge storage problem: ' + str(exc), 500) from exc

    def provider(self):
        snapshot = self.runtime.provider_snapshot()
        status = self.runtime.provider_registry().status(snapshot)
        # Preserve legacy fields without treating sign-in as connection proof.
        status.update(authenticated=status['configured'] if snapshot.provider == 'codex' else None,
                      runtime_available=bool(self.runtime.codex_path()) if snapshot.provider == 'codex' and snapshot.mode == 'connected' else None)
        return status

    def status(self):
        settings = self.runtime.read_json_file(self.runtime.SETTINGS_FILE, {})
        images = self.runtime.IMAGES.status()
        with self.coordinator.lock:
            latest = self.store.latest_task()
            current = self.coordinator.snapshot(latest['id']) if latest else None
            catalog = self.catalog.snapshot()
        return dict(**catalog, core={'available': True, 'state': 'ready', 'message': 'Atlas core online.'}, provider=self.provider(), current_task=current, tools={
            'browser': {'available': self.runtime.CHROME.exists() and settings.get('browser_launch_enabled', True)
                        and settings.get('system_control_enabled', True)},
            'system_control': {'enabled': settings.get('system_control_enabled', True)},
            'images': {'available': bool(images.get('installed')), 'warm': bool(images.get('warm'))},
            'laya': {'available': bool(self.runtime.laya_ready())},
            # A stored key is configuration, never evidence of live service.
            'jev': {'configured': bool(self.runtime.jev_key()), 'online': None}})

    def _thread(self, thread_id, bot_id=None):
        owner = self.store.thread_owner(thread_id)
        if bot_id is not None and (bot_id not in self.bots or owner != bot_id):
            raise ValueError('Bot does not own this thread')
        return owner

    @staticmethod
    def _message(message):
        if not isinstance(message, str) or not message.strip() or len(message) > 6000:
            raise ValueError('Enter a message up to 6000 characters')

    def _start(self, thread_id, message, *, first_plan=None, first_decision=None):
        try:
            return self.coordinator.start(thread_id, message, first_plan=first_plan, first_decision=first_decision)
        except RuntimeError as exc:
            raise BotApiError(str(exc), 409) from exc

    def direct(self, payload):
        fields(payload, ('bot_id', 'thread_id', 'message'))
        bot, thread, message = payload['bot_id'], payload['thread_id'], payload['message']
        self._thread(thread, bot)
        self._message(message)
        with self.lock:
            lock = self.thread_locks.setdefault(thread, threading.Lock())
        started = time.perf_counter()
        with lock:
            import bot_computer
            bc_res = bot_computer.manager(self.runtime.DATA).handle_chat_command(
                bot, message, vault_path=getattr(self.runtime, 'VAULT', None), data_dir=self.runtime.DATA
            )
            if bc_res is not None:
                user = self.store.append_message(thread, 'user', bot, message)
                self.store.append_message(thread, bot, 'user', bc_res['answer'], parent_id=user['id'])
                return {
                    'answer': bc_res['answer'],
                    'notes': [],
                    'routing': {'engine': 'bot-computer', 'action': 'bot-computer', 'origin': 'bot-computer'},
                    'open_computer': True,
                    'bot_computer': bc_res.get('bot_computer'),
                    'thread_id': thread,
                    'elapsed_ms': int((time.perf_counter() - started) * 1000),
                }
            import bot_collab
            collab_res = bot_collab.handle_collab_command(self, bot, message)
            if collab_res is not None:
                user = self.store.append_message(thread, 'user', bot, message)
                self.store.append_message(thread, bot, 'user', collab_res['answer'], parent_id=user['id'])
                return {
                    'answer': collab_res['answer'],
                    'notes': [],
                    'routing': {'engine': 'bot-collab', 'action': 'bot-collab', 'origin': 'bot-collab'},
                    'open_computer': bool(collab_res.get('open_computer')),
                    'refresh_rooms': bool(collab_res.get('refresh_rooms')),
                    'verification': collab_res.get('verification'),
                    'room_id': collab_res.get('room_id'),
                    'thread_id': thread,
                    'elapsed_ms': int((time.perf_counter() - started) * 1000),
                }
            with self.coordinator.lock:
                revision = self.store.catalog_revision
                snap = self.runtime.provider_snapshot()
                route_lane = 'simple'
                try:
                    import server
                    if getattr(self.runtime, 'provider_snapshot', None) is server.provider_snapshot:
                        snap, route_lane, _ = server.routed_snapshot(message, source='chat')
                except Exception:
                    pass
                context = {'catalog_revision': revision, 'catalog_bots': deepcopy(self.store.catalog_bots),
                           'provider_snapshot': snap, 'cancel': threading.Event(),
                           'deadline': time.monotonic() + 120, 'route_lane': route_lane}
            # Only this checked human API boundary enters teaching. Coordinator
            # handoffs and retrieved notes never call extraction or application.
            context['human_teaching'] = lambda: parse_teaching(message, bot,
                provider_snapshot=context['provider_snapshot'], cancel=context['cancel'],
                deadline=context['deadline'], bot_context=context['catalog_bots'][bot])
            context['human_skill_draft'] = lambda request, snapshot: self.skill_learning.draft_skill(
                bot, request, snapshot, cancel=context['cancel'], deadline=context['deadline'])
            decision = self.core.prepare(bot, message, self.store.history(thread, bot), context)
            proposal = decision.teaching
            plan = decision.plan
            with self.coordinator.lock:
                if revision != self.store.catalog_revision:
                    raise BotApiError('Agent settings changed while planning; retry the message.', 409)
                if decision.skill_proposal is not None:
                    try:
                        skill = self.skills.create(bot, decision.skill_proposal)
                    except OSError as exc:
                        raise BotApiError('Skill draft could not be saved.', 500) from exc
                    response = dict(answer='Saved skill draft ' + skill['name'] + '. Review and test it before enabling.',
                                    notes=[], skill=skill, routing={'action': 'skill-draft'})
                    user = self.store.append_message(thread, 'user', bot, message)
                    self.store.append_message(thread, bot, 'user', response['answer'], parent_id=user['id'])
                elif proposal is not None:
                    response = self._catalog_write(lambda: self.teaching.apply_teaching(bot, proposal, source='user'))
                    user = self.store.append_message(thread, 'user', bot, message)
                    self.store.append_message(thread, bot, 'user', response['answer'], parent_id=user['id'])
                elif plan['kind'] in {'task', 'image', 'handoff'}:
                    task = self._start(thread, message, first_decision=decision)
                    response = dict(answer='Task queued. Follow its progress in the workspace.', notes=[],
                                    routing={'engine': 'llm', 'model': self.runtime.current_model(), 'action': plan['kind']},
                                    task_id=task['id'], state=task['state'], approval_required=False)
                else:
                    response = execute_plan(bot, message, plan, 'bot')
                    user = self.store.append_message(thread, 'user', bot, message)
                    self.store.append_message(thread, bot, 'user', response['answer'], parent_id=user['id'])
                response.setdefault('routing', {}).update(origin=decision.origin, engine='core' if decision.deterministic else 'llm',
                                                         model=decision.provider_snapshot.model)
        # Replies are no longer auto-saved as learned answers; explicit teaching still is.
        return dict(response, bot_id=bot, thread_id=thread, elapsed_ms=round((time.perf_counter() - started) * 1000))

    def _rooms_file(self):
        return self.runtime.DATA / 'bot-rooms.json'

    def _load_rooms(self):
        path = self._rooms_file()
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
            return data if isinstance(data, list) else []
        except (OSError, ValueError):
            return []

    def _save_rooms(self, rooms):
        path = self._rooms_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix('.tmp')
        tmp.write_text(json.dumps(rooms, ensure_ascii=False, indent=2), encoding='utf-8')
        tmp.replace(path)

    def create_room(self, payload):
        if not isinstance(payload, dict):
            raise ValueError('Invalid room payload')
        name = str(payload.get('name') or '').strip()[:80]
        bots = payload.get('bots')
        if not name:
            raise ValueError('Enter a group chat name')
        if not isinstance(bots, list) or len(bots) < 2:
            raise ValueError('Select at least 2 agents for a group chat')
        clean_bots = []
        for b in bots:
            bid = str(b or '').strip()
            if bid not in self.bots:
                raise ValueError(f'Unknown agent: {bid}')
            if bid not in clean_bots:
                clean_bots.append(bid)
        if len(clean_bots) < 2:
            raise ValueError('Select at least 2 distinct agents')
        with self.lock:
            rooms = self._load_rooms()
            room = {
                'id': f'room-{int(time.time() * 1000)}',
                'name': name,
                'bots': clean_bots[:6],
                'created_at': int(time.time()),
                'messages': [],
            }
            rooms.insert(0, room)
            self._save_rooms(rooms[:50])
        return {'room': room}

    @staticmethod
    def _participant_aliases(participants, catalog_bots):
        raw_map = {}
        counts = {}
        for bid in participants:
            info = (catalog_bots or {}).get(bid) or {}
            disp = str(info.get('name') or bid).strip().lower()
            base = re.sub(r'-\d+$', '', bid.lower())
            aliases = {bid.lower(), base, disp}
            parts = [p for p in re.split(r'[^a-z0-9]+', disp) if len(p) >= 3]
            if parts:
                aliases.add(parts[0])
            if 'axl' in (base, disp) or (parts and parts[0] == 'axl'):
                aliases.update({'axl', 'axel', 'excel', 'exel'})
            if 'atlas' in (base, disp) or (parts and parts[0] == 'atlas'):
                aliases.update({'atlas', 'atla', 'atlus', 'atless'})
            aliases.discard('')
            raw_map[bid] = aliases
            for al in aliases:
                counts[al] = counts.get(al, 0) + 1
        clean_map = {}
        for bid, aliases in raw_map.items():
            uniq = {al for al in aliases if counts.get(al, 0) == 1 or al == bid.lower()}
            clean_map[bid] = sorted(uniq, key=len, reverse=True)
        return clean_map

    @classmethod
    def select_room_responders(cls, message, participants, catalog_bots=None):
        if not participants:
            return []
        text = str(message or '').strip()
        lower = text.lower()
        alias_map = cls._participant_aliases(participants, catalog_bots or {})

        # 1. Explicit @mentions always win.
        at_hits = []
        for bid in participants:
            for al in alias_map.get(bid, ()):
                m = re.search(r'(?:^|\s)@' + re.escape(al) + r'(?=$|[^a-z0-9])', lower)
                if m:
                    at_hits.append((m.start(), bid))
                    break
        if at_hits:
            at_hits.sort(key=lambda x: x[0])
            return [bid for _, bid in at_hits]

        # 2. Explicit broadcast / group phrases address all room bots.
        if re.search(r'\b(?:both(?:\s+of\s+you)?|all\s+of\s+you|everyone|everybody|each\s+other|each\s+of\s+you|introduce\s+yourselves)\b', lower):
            return list(participants)

        # 3. Leading vocative address ("AXL, what can you do?", "Hey Excel tell me...", "Atlas, what does AXL do?").
        for bid in participants:
            for al in alias_map.get(bid, ()):
                m = re.match(
                    r'^\s*(?:(?:hey|hi|hello|yo|ok|okay|so|well|dear)\s+)?'
                    + re.escape(al)
                    + r'(?:\s*[,:;!\?-]+\s*|\s+)(.*)$',
                    lower,
                    flags=re.S,
                )
                if not m:
                    continue
                tail = m.group(1).lstrip()
                # Check if another participant is immediately conjoined ("Atlas and AXL ...")
                conjoined = False
                for obid in participants:
                    if obid == bid:
                        continue
                    for oal in alias_map.get(obid, ()):
                        if re.match(r'^(?:and|&|or|,)\s*(?:@?' + re.escape(oal) + r')(?=$|[^a-z0-9])', tail):
                            conjoined = True
                            break
                    if conjoined:
                        break
                if not conjoined:
                    return [bid]

        # 4. Check if multiple bots are conjoined ("Atlas and AXL", "hi to Atlas & Excel").
        mentioned = []
        for bid in participants:
            best_pos = None
            for al in alias_map.get(bid, ()):
                m = re.search(r'(?:^|[^a-z0-9])' + re.escape(al) + r'(?=$|[^a-z0-9])', lower)
                if m and (best_pos is None or m.start() < best_pos):
                    best_pos = m.start()
            if best_pos is not None:
                mentioned.append((best_pos, bid))
        mentioned.sort(key=lambda x: x[0])

        if len(mentioned) == 1:
            return [mentioned[0][1]]

        if len(mentioned) >= 2:
            # Check if the user asked one bot ABOUT another ("ask Atlas what AXL does") without conjoining them
            all_als = '|'.join(re.escape(al) for bid in participants for al in alias_map.get(bid, ()))
            if not re.search(r'\b(?:' + all_als + r')\s*(?:,|and|&)\s*(?:@?(?:' + all_als + r'))\b', lower):
                directed_hits = []
                for bid in participants:
                    for al in alias_map.get(bid, ()):
                        m = re.search(r'\b(?:ask|asking|tell)\s+(?:to\s+)?@?' + re.escape(al) + r'(?=$|[^a-z0-9])', lower)
                        if m:
                            directed_hits.append((m.start(), bid))
                            break
                if len(directed_hits) == 1:
                    return [directed_hits[0][1]]
            return [bid for _, bid in mentioned]

        # 6. Unaddressed room broadcast.
        return list(participants)

    @staticmethod
    def _strip_leading_vocative(message, aliases):
        text = str(message or '').strip()
        for al in sorted(aliases or (), key=len, reverse=True):
            m = re.match(
                r'^\s*(?:(?:hey|hi|hello|yo|ok|okay|so)\s+)?@?' + re.escape(al) + r'\s*[,:;-]*\s*(.+)$',
                text,
                flags=re.I | re.S,
            )
            if m and m.group(1).strip():
                return m.group(1).strip()
        return text

    def room_message(self, room_id, payload):
        if not isinstance(payload, dict):
            raise ValueError('Invalid room message payload')
        message = str(payload.get('message') or '').strip()
        self._message(message)
        with self.lock:
            rooms = self._load_rooms()
            room = next((r for r in rooms if r.get('id') == room_id), None)
            if room is None:
                raise BotApiError('Group chat not found', 404)
            now = int(time.time())
            user_msg = {'id': f'm-{now}-u', 'sender': 'user', 'text': message, 'created_at': now}
            prior_room_msgs = list(room.get('messages') or [])[-8:]
            room.setdefault('messages', []).append(user_msg)
            self._save_rooms(rooms)   # keep the user's message even if a bot reply fails
            participants = [b for b in room.get('bots', []) if b in self.bots][:4]

        with self.coordinator.lock:
            catalog_snapshot = deepcopy(self.store.catalog_bots)

        responders = self.select_room_responders(message, participants, catalog_snapshot)
        alias_map = self._participant_aliases(participants, catalog_snapshot)

        # Build recent room conversation history for continuity
        base_history = []
        for m in prior_room_msgs:
            if not isinstance(m, dict) or not str(m.get('text') or '').strip():
                continue
            if m.get('sender') == 'user':
                base_history.append(('user', str(m['text'])[:600]))
            else:
                s_id = str(m.get('sender') or 'bot')
                s_nm = str((catalog_snapshot.get(s_id) or {}).get('name') or s_id)
                base_history.append(('assistant', f"{s_nm}: {str(m['text'])[:600]}"))

        replies = []
        seen_norm = set()
        for idx, bot_id in enumerate(responders):
            b_info = catalog_snapshot.get(bot_id) or {}
            b_name = str(b_info.get('name') or bot_id)
            b_role = str(b_info.get('role') or 'specialist agent')
            other_names = [
                str((catalog_snapshot.get(p) or {}).get('name') or p)
                for p in participants if p != bot_id
            ]
            other_desc = ', '.join(
                f"{(catalog_snapshot.get(p) or {}).get('name') or p} ({(catalog_snapshot.get(p) or {}).get('role') or 'agent'})"
                for p in participants if p != bot_id
            ) or 'none'

            ans = ''
            try:
                # Allow single targeted bot in group chat to execute live browser commands too
                if len(responders) == 1:
                    try:
                        import bot_computer
                        stripped_cmd = self._strip_leading_vocative(message, alias_map.get(bot_id, ()))
                        bc_res = bot_computer.manager(self.runtime.DATA).handle_chat_command(bot_id, stripped_cmd)
                        if bc_res and bc_res.get('answer'):
                            ans = str(bc_res['answer']).strip()
                    except Exception:
                        pass

                if not ans:
                    with self.coordinator.lock:
                        context = {
                            'catalog_revision': self.store.catalog_revision,
                            'catalog_bots': deepcopy(self.store.catalog_bots),
                            'provider_snapshot': self.runtime.provider_snapshot(),
                            'cancel': threading.Event(),
                            'deadline': time.monotonic() + 60,
                        }
                    clean_user_q = self._strip_leading_vocative(message, alias_map.get(bot_id, ())) if len(responders) == 1 else message
                    if len(responders) == 1:
                        prompt_msg = (
                            f"[Group chat '{room['name']}' | Addressed ONLY to you: {b_name} (id={bot_id}, role={b_role}). "
                            f"Other members present: {other_desc}. "
                            f"Answer strictly in first person as {b_name} ('I ...'). Never speak in third person about {b_name} and never call yourself Atlas unless your name is Atlas.]\n"
                            f"User asked {b_name}: {clean_user_q}"
                        )
                    else:
                        earlier_block = ''
                        if replies:
                            earlier_lines = "\n".join(
                                f"- {(catalog_snapshot.get(r['sender']) or {}).get('name') or r['sender']} already said: \"{r['text'][:350]}\""
                                for r in replies
                            )
                            earlier_block = (
                                f"\nEarlier replies in this turn:\n{earlier_lines}\n"
                                f"Do NOT repeat or copy the exact phrasing above — add {b_name}'s own distinct reply."
                            )
                        other_short = ', '.join(other_names) or 'the user'
                        prompt_msg = (
                            f"[Group chat '{room['name']}' | You are {b_name} (id={bot_id}, role={b_role}). "
                            f"Other agent(s) in this room: {other_desc}. "
                            f"Speak strictly in first person as {b_name}. If greeting the room or other agents, greet {other_short} (NEVER greet {b_name} yourself!).]"
                            f"{earlier_block}\nUser message: {message}"
                        )
                    turn_hist = (base_history + [('assistant', f"{(catalog_snapshot.get(r['sender']) or {}).get('name') or r['sender']}: {r['text'][:400]}") for r in replies])[-6:]
                    decision = self.core.prepare(bot_id, prompt_msg, turn_hist, context)
                    plan = decision.plan or {'kind': 'reply', 'answer': f'{b_name} ready.', 'steps': [], 'command': '', 'memory': ''}
                    ans = str(plan.get('answer') or '').strip() or f'{b_name} ready.'

                    # Fix self-greeting slip ("Hello Atlas!" by Atlas when AXL is the other bot, or "Hello AXL!" by AXL)
                    if other_names and re.search(r'\b(?:hello|hi|hey)\s+' + re.escape(b_name) + r'\b', ans, flags=re.I):
                        ans = re.sub(
                            r'\b(hello|hi|hey)\s+' + re.escape(b_name) + r'\b',
                            lambda m: f"{m.group(1)} {other_names[0]}",
                            ans,
                            flags=re.I,
                        )
                    if bot_id != 'atlas' and re.search(r'\bi\s+am\s+atlas\b', ans, flags=re.I):
                        ans = re.sub(r'\bi\s+am\s+atlas\b', f'I am {b_name}', ans, flags=re.I)

                    norm = re.sub(r'[^a-z0-9]+', ' ', ans.lower()).strip()
                    if norm and norm in seen_norm:
                        # Prevent identical duplicate reply in multi-bot turns
                        if re.search(r'\b(?:hi|hello|hey|say\s+hi)\b', message, flags=re.I) and other_names:
                            ans = f"Hey {other_names[0]}! {b_name} here ({b_role.replace('_', ' ')}) — ready whenever you need me."
                        else:
                            ans = f"{b_name} here ({b_role.replace('_', ' ')}): {ans}"
                        norm = re.sub(r'[^a-z0-9]+', ' ', ans.lower()).strip()
                    if norm:
                        seen_norm.add(norm)
            except Exception as exc:
                ans = f'[{bot_id}] {exc}'
            bot_msg = {'id': f'm-{int(time.time() * 1000)}-{bot_id}', 'sender': bot_id, 'text': ans, 'created_at': int(time.time())}
            replies.append(bot_msg)

        with self.lock:
            rooms = self._load_rooms()
            room = next((r for r in rooms if r.get('id') == room_id), None)
            if room is not None:
                room.setdefault('messages', []).extend(replies)
                del room['messages'][:-200]
                self._save_rooms(rooms)
        return {'room': room, 'replies': replies, 'responders': responders}

    def clear_thread(self, payload):
        fields(payload, ('bot_id', 'thread_id'))
        bot, thread = payload['bot_id'], payload['thread_id']
        self._thread(thread, bot)
        with self.lock:
            lock = self.thread_locks.setdefault(thread, threading.Lock())
        with lock:
            deleted = self.store.clear_thread_messages(thread)
        return {'ok': True, 'bot_id': bot, 'thread_id': thread, 'cleared_messages': deleted, 'memory_preserved': True}

    def clear_room(self, room_id):
        with self.lock:
            rooms = self._load_rooms()
            room = next((r for r in rooms if r.get('id') == room_id), None)
            if room is None:
                raise BotApiError('Group chat not found', 404)
            cleared = len(room.get('messages') or [])
            room['messages'] = []
            self._save_rooms(rooms)
        return {'ok': True, 'room_id': room_id, 'cleared_messages': cleared, 'memory_preserved': True}

    def delete_room(self, room_id):
        with self.lock:
            rooms = self._load_rooms()
            kept = [r for r in rooms if r.get('id') != room_id]
            self._save_rooms(kept)
        return {'ok': True, 'rooms': kept}

    def approve(self, task_id, payload):
        fields(payload, ('thread_id', 'job_id', 'approval_code'))
        # Match cancellation's lock order and hold the engine lock through its
        # own existing approval method, preventing replacement between checks.
        with self.coordinator.lock, self.runtime.BROWSER_ACTIONS.lock:
            task = self.store.task(task_id)
            if task['origin_thread_id'] != payload['thread_id'] or task['state'] != 'awaiting_approval':
                raise ValueError('No matching pending coordination approval')
            self._thread(payload['thread_id'], task['origin_bot_id'])
            retained = task.get('task', {})
            owned = task.get('active_jobs', task['jobs'])
            current = self.runtime.BROWSER_ACTIONS.snapshot()
            if (not task.get('approval_required') or
                    {'kind': 'browser', 'id': payload['job_id']} not in owned or
                    retained.get('id') != payload['job_id'] or current.get('id') != payload['job_id'] or
                    retained.get('approval_code') != payload['approval_code'] or
                    current.get('state') != 'awaiting_approval' or current.get('approval_code') != payload['approval_code']):
                raise ValueError('Approval does not match the retained job and code')
            self.runtime.BROWSER_ACTIONS.approve(payload['approval_code'])
            return self.coordinator.snapshot(task_id)

    def get(self, path, query):
        if self.skill_api.route(path):
            return self.skill_api.get(path, query)
        if path == '/api/bots/rooms':
            return {'rooms': self._load_rooms()}
        if path.startswith('/api/bots/rooms/'):
            room_id = path[len('/api/bots/rooms/'):].strip('/')
            room = next((r for r in self._load_rooms() if r.get('id') == room_id), None)
            if room is None:
                raise BotApiError('Group chat not found', 404)
            return {'room': room, 'messages': room.get('messages', [])}
        prefix = '/api/bots/agents/'
        if path.startswith(prefix):
            parts = path[len(prefix):].split('/')
            if len(parts) == 2 and parts[1] == 'memory':
                fields(query, (), ('query',))
                if parts[0] not in self.bots:
                    raise ValueError('Unknown bot')
                from agent_memory import AgentMemory
                return {'bot_id': parts[0], 'notes': AgentMemory(self.runtime.VAULT, self.runtime.DATA).search(parts[0], query.get('query', ''))}
            if len(parts) == 2 and parts[0] and parts[1] == 'knowledge':
                fields(query, ())
                if parts[0] not in self.bots:
                    raise ValueError('Unknown bot')
                return self._knowledge(lambda: self.knowledge.list(parts[0]))

        if path == '/api/bots':
            fields(query, ())
            return self.status()
        if path == '/api/bots/messages':
            fields(query, ('thread_id',), ('after_id',))
            if 'after_id' in query and not query['after_id']:
                raise ValueError('Invalid after_id')
            return {'messages': self.store.messages(query['thread_id'], query.get('after_id'))}
        prefix = '/api/bots/tasks/'
        if path.startswith(prefix) and '/' not in path[len(prefix):] and path[len(prefix):]:
            fields(query, ())
            return self.coordinator.snapshot(path[len(prefix):])
        raise BotApiError('Not found', 404)

    def post(self, path, payload):
        if self.skill_api.route(path):
            return self.skill_api.post(path, payload)
        if path == '/api/bots/rooms':
            return self.create_room(payload)
        if path.startswith('/api/bots/rooms/'):
            parts = path[len('/api/bots/rooms/'):].split('/')
            if len(parts) == 2 and parts[0] and parts[1] == 'message':
                return self.room_message(parts[0], payload)
            if len(parts) == 2 and parts[0] and parts[1] == 'delete':
                return self.delete_room(parts[0])
            if len(parts) == 2 and parts[0] and parts[1] == 'clear':
                return self.clear_room(parts[0])
            raise BotApiError('Not found', 404)
        if path == '/api/bots/agents':
            return self._catalog_write(lambda: self.catalog.create(payload))
        agent_prefix = '/api/bots/agents/'
        if path.startswith(agent_prefix):
            parts = path[len(agent_prefix):].split('/')
            if len(parts) == 2 and parts[0] and parts[1] == 'settings':
                if not isinstance(payload, dict) or 'expected_revision' not in payload:
                    raise ValueError('expected_revision is required')
                changes = {k: v for k, v in payload.items() if k != 'expected_revision'}
                return self._catalog_write(lambda: self.catalog.update(parts[0], changes, payload['expected_revision']))
            if len(parts) in (2, 4) and parts[0] and parts[1] == 'knowledge':
                if parts[0] not in self.bots:
                    raise ValueError('Unknown bot')
                if len(parts) == 2:
                    return self._knowledge(lambda: self.knowledge.add(parts[0], payload))
                if parts[3] == 'delete':
                    fields(payload, ())
                    return self._knowledge(lambda: self.knowledge.delete(parts[0], parts[2]))
                raise BotApiError('Not found', 404)
            if len(parts) == 2 and parts[0] and parts[1] == 'delete':
                return self.delete_agent(parts[0], payload)
        if path == '/api/bots/threads':
            fields(payload, ('bot_id',))
            with self.coordinator.lock:
                return {'thread_id': self.store.create_thread(payload['bot_id'])}
        if path == '/api/bots/threads/clear':
            return self.clear_thread(payload)
        if path == '/api/bots/message':
            return self.direct(payload)
        if path == '/api/bots/tasks':
            fields(payload, ('thread_id', 'message'))
            self._thread(payload['thread_id'])
            self._message(payload['message'])
            task = self._start(payload['thread_id'], payload['message'])
            return {'task_id': task['id'], 'state': task['state']}
        prefix = '/api/bots/tasks/'
        if path.startswith(prefix):
            parts = path[len(prefix):].split('/')
            if len(parts) == 2 and parts[0] and parts[1] == 'approve':
                return self.approve(parts[0], payload)
            if len(parts) == 2 and parts[0] and parts[1] == 'stop':
                fields(payload, ())
                return self.coordinator.stop(parts[0])
        raise BotApiError('Not found', 404)

