"""Single bounded collaboration worker. Import creates no runtime or store.

Runtime must supply an explicit private BotStore and the serving engines.
Only read-only planning/selection calls run in disposable daemon threads;
responses arriving after cancellation or timeout are discarded. Side effects
run on the coordination worker with a synchronized check before dispatch.
"""

import queue
import threading
import time
import json

from bot_planner import plan_for_bot, parse_bot_plan
from bot_execution import execute_plan, select_execution
from core_router import TurnDecision
from dataclasses import asdict


class BotCoordinator:
    ACTIVE = {'queued', 'planning', 'working', 'awaiting_approval'}
    BROWSER_ACTIVE = {'queued', 'running', 'awaiting_approval'}
    IMAGE_ACTIVE = {'queued', 'loading', 'generating', 'installing'}

    def __init__(self, store, *, browser, images, planner=plan_for_bot,
                 executor=execute_plan, selector=select_execution, clock=time.monotonic, poll_interval=.05,
                 core_runtime=None, skill_catalog=None):
        self.store, self.browser, self.images = store, browser, images
        self.planner, self.executor, self.clock = planner, executor, clock
        self.selector = selector
        self.core_runtime = core_runtime
        self.skill_catalog = skill_catalog
        self.skill_submissions = {}
        self.provider_captures = {}
        self.poll_interval = poll_interval
        self.lock = threading.RLock()
        self.pending = queue.Queue()
        self.cancel = {}
        self.active_id = None
        self.model_calls = 0
        self.store.recover_tasks()
        self.worker = threading.Thread(target=self._worker, daemon=True, name='atlas-bot-coordination')
        self.worker.start()

    def _engine_busy(self):
        return (self.browser.snapshot().get('state') in self.BROWSER_ACTIVE or
                self.browser.demo_snapshot().get('state') in {'starting', 'recording'} or
                self.images.status().get('state') in self.IMAGE_ACTIVE)

    def start(self, thread_id: str, message: str, *, first_plan=None, first_decision=None, provider_snapshot=None) -> dict:
        if not isinstance(message, str) or not message.strip():
            raise ValueError('Enter a message')
        with self.lock:
            if self.active_id or self.model_calls or self._engine_busy():
                raise RuntimeError('Finish or stop the current task first')
            if first_plan is not None:
                first_plan = parse_bot_plan(json.dumps(first_plan), set(self.store.catalog_bots))
            bot = self.store.thread_owner(thread_id)
            history = self.store.history(thread_id, bot)
            capture = None
            if self.core_runtime is not None:
                if first_decision is not None and not isinstance(first_decision, TurnDecision):
                    raise ValueError('Invalid trusted turn decision')
                capture = first_decision.provider_snapshot if first_decision is not None else provider_snapshot
                if capture is None:
                    source = self.core_runtime.provider_snapshot
                    if source is None:
                        import server
                        source = server.provider_snapshot
                    capture = source() if callable(source) else source
                from model_contract import ProviderSnapshot
                if not isinstance(capture, ProviderSnapshot):
                    raise ValueError('Invalid captured provider snapshot')
            task = self.store.create_task(thread_id, bot)
            if capture is not None:
                self.provider_captures[task['id']] = capture
                task = self.store.update_task(task['id'], provider_snapshot=asdict(capture))
            parent = self.store.append_task_message(task['id'], thread_id, 'user', bot, message)
            task = self.store.update_task(task['id'], parent_id=parent['id'])
            event = threading.Event()
            self.cancel[task['id']] = event
            self.active_id = task['id']
            self.pending.put((task['id'], bot, message, history, event, self.clock(), first_decision or first_plan))
            return task

    @staticmethod
    def _public_task(task):
        from copy import deepcopy
        result = deepcopy(task)
        capture = result.pop('skill_snapshot', None)
        if capture is not None:
            result['skill'] = {k: capture[k] for k in ('id', 'owner', 'revision', 'name')}
        return result

    def _finish_skill(self, task_id):
        task = self.store.task(task_id)
        capture = task.get('skill_snapshot')
        if self.skill_catalog is None or capture is None or task['state'] not in {'completed', 'failed', 'stopped'}:
            return task
        if isinstance(task.get('skill_result'), dict):
            self.skill_submissions.pop(task_id, None)
            return task
        # Restart recovery has no retained trusted submission and cannot promote.
        submission = self.skill_submissions.get(task_id)
        evidence = {}
        if submission:
            try:
                evidence = self.browser.execution_evidence(submission['job_id'])
            except RuntimeError:
                pass
        trusted_task = dict(task, skill_submission=submission or {}, skill_evidence=evidence)
        result = self.skill_catalog.record_run(capture, trusted_task)
        finalized = self.store.update_task(task_id, skill_result=result)
        self.skill_submissions.pop(task_id, None)
        return finalized

    def snapshot(self, task_id: str) -> dict:
        return self._public_task(self._snapshot(task_id))

    def _snapshot(self, task_id: str) -> dict:
        with self.lock:
            task = self.store.task(task_id)
            if task['state'] == 'stopped' and task['jobs']:
                try:
                    return self._record_jobs(task_id, self._owned_snapshots(task))
                except RuntimeError:
                    return task  # a replaced job never belongs to this task
            # User approval may continue the existing engine only. Reconcile its
            # actual result, without restarting any model/handoff loop.
            if task['state'] == 'awaiting_approval' or (task.get('approval_paused') and task['state'] == 'working'):
                try:
                    snapshots = self._owned_snapshots(task)
                except RuntimeError as exc:
                    return self.store.update_task(task_id, state='failed', error=str(exc), approval_required=False)
                task = self._record_jobs(task_id, snapshots)
                if any(job['state'] == 'awaiting_approval' for job in snapshots):
                    return self.store.update_task(task_id, state='awaiting_approval', approval_required=True)
                if all(job['state'] == 'completed' for job in snapshots):
                    answer = self._result(snapshots)
                    self._append(task_id, task['current_bot'], 'user', answer)
                    task = self.store.update_task(task_id, state='completed', answer=answer, approval_required=False, approval_paused=False)
                elif any(job['state'] in {'failed', 'stopped', 'cancelled'} for job in snapshots):
                    task = self.store.update_task(task_id, state='failed', error=self._result(snapshots), approval_required=False)
                else:
                    task = self.store.update_task(task_id, state='working', approval_required=False)
            return self._finish_skill(task_id) if task['state'] in {'completed', 'failed', 'stopped'} and task.get('skill_snapshot') else task

    def stop(self, task_id: str) -> dict:
        with self.lock:
            task = self.store.task(task_id)
            if task['state'] not in self.ACTIVE:
                return self._public_task(task)
            event = self.cancel.get(task_id)
            if event:
                event.set()
            # Each engine compares and cancels under its own RLock, never by a
            # separate read followed by global Stop against a newer task.
            snapshots = self._cancel_jobs(task)
            self._record_jobs(task_id, snapshots)
            self.store.update_task(task_id, state='stopped', approval_required=False,
                                   cancellation_requested=bool(task.get('active_jobs', task['jobs'])))
            return self._public_task(self._finish_skill(task_id))

    def _cancel_jobs(self, task):
        snapshots = []
        for job in task.get('active_jobs', task['jobs']):
            engine = self.browser if job['kind'] == 'browser' else self.images
            cancel = engine.stop if job['kind'] == 'browser' else engine.unload
            current = cancel(expected_job_id=job['id'])
            if current.get('id') == job['id']:
                snapshots.append(dict(current, kind=job['kind']))
        return snapshots

    def _owned_snapshots(self, task):
        snapshots = []
        for job in task.get('active_jobs', task['jobs']):
            current = self.browser.snapshot() if job['kind'] == 'browser' else self.images.status()
            if current.get('id') != job['id']:
                raise RuntimeError('Owned engine job is no longer observable')
            snapshots.append(dict(current, kind=job['kind']))
        return snapshots

    def _record_jobs(self, task_id, snapshots):
        changes = {}
        for job in snapshots:
            changes['task' if job['kind'] == 'browser' else 'image_job'] = {k: v for k, v in job.items() if k != 'kind'}
        task = self.store.task(task_id)
        if task.get('skill_snapshot') and changes.get('task'):
            changes['skill_progress'] = [dict(index=i, action=step.get('action'), state=step.get('state', 'pending'),
                verification=step.get('verification', ''), result=step.get('result', ''))
                for i, step in enumerate(changes['task'].get('steps', []))]
        return self.store.update_task(task_id, **changes)

    @staticmethod
    def _result(snapshots):
        return '\n'.join(str(job.get('result') or job.get('message') or job['state']) for job in snapshots)

    def _check(self, event, started):
        if event.is_set():
            raise InterruptedError('Coordination stopped')
        if self.clock() - started >= 300:
            raise TimeoutError('300-second coordination budget exhausted')

    def _wait_readonly(self, call, event, started, label):
        result = queue.Queue(maxsize=1)
        invocation_start = self.clock()
        with self.lock:
            self.model_calls += 1
        def invoke():
            try:
                result.put((True, call()))
            except Exception as exc:
                result.put((False, exc))
            finally:
                with self.lock:
                    self.model_calls -= 1
        threading.Thread(target=invoke, daemon=True, name='atlas-bot-' + label).start()
        while True:
            self._check(event, started)
            if self.clock() - invocation_start >= 120:
                raise TimeoutError('120-second ' + label + ' invocation ceiling exhausted')
            try:
                ok, value = result.get(timeout=self.poll_interval)
            except queue.Empty:
                continue
            self._check(event, started)
            if self.clock() - invocation_start >= 120:
                raise TimeoutError('120-second ' + label + ' invocation ceiling exhausted')
            if not ok:
                raise value
            return value

    def _plan(self, bot, message, history, context, event, started):
        if self.core_runtime is not None:
            context.update(provider_snapshot=self.provider_captures[context['task_id']], cancel=event,
                           deadline=min(started + 300, self.clock() + 120))
            return self._wait_readonly(lambda: self.core_runtime.prepare(bot, message, history, context),
                                       event, started, 'planner')
        value = self._wait_readonly(lambda: self.planner(bot, message, history, context),
                                    event, started, 'planner')
        return parse_bot_plan(json.dumps(value), set(context.get('catalog_bots', self.store.bots)))

    def _append(self, task_id, sender, recipient, text):
        task = self.store.task(task_id)
        message = self.store.append_task_message(task_id, task['origin_thread_id'], sender, recipient,
                                                 text, task['parent_id'])
        self.store.update_task(task_id, parent_id=message['id'])

    def _transfer(self, task_id, sender, recipient, message, reason=None):
        task = self.store.task(task_id)
        if task['handoffs'] >= 8:
            raise RuntimeError('Eight-handoff coordination limit exhausted')
        if recipient == sender or recipient not in task.get('catalog_bots', self.store.bots):
            raise ValueError('Invalid handoff recipient')
        self._append(task_id, sender, recipient, message)
        changes = dict(handoffs=task['handoffs'] + 1)
        if reason is not None:
            actual = self.store.task(task_id)
            changes['handoff_reasons'] = task.get('handoff_reasons', []) + [
                {'message_id': actual['parent_id'], 'reason': reason}]
        self.store.update_task(task_id, **changes)

    def _observe(self, task_id, event, started):
        while True:
            with self.lock:
                self._check(event, started)
                task = self.store.task(task_id)
                snapshots = self._owned_snapshots(task)
                self._record_jobs(task_id, snapshots)
                if any(job['state'] == 'awaiting_approval' for job in snapshots):
                    self.store.update_task(task_id, state='awaiting_approval', approval_required=True, approval_paused=True)
                    return None
                if all(job['state'] == 'completed' for job in snapshots):
                    return self._result(snapshots)
                if any(job['state'] in {'failed', 'stopped', 'cancelled'} for job in snapshots):
                    raise RuntimeError(self._result(snapshots))
            event.wait(self.poll_interval)

    def _run(self, task_id, bot, message, history, event, started, first_plan=None):
        stack = []
        first = True
        while True:
            with self.lock:
                self._check(event, started)
                task = self.store.update_task(task_id, state='planning', current_bot=bot)
                messages = self.store.task_messages(task_id)
                if not first:
                    history = [('assistant' if m['sender'] == bot else 'user', m['text'])
                               for m in messages if bot in (m['sender'], m['recipient'])][-10:]
                context = dict(task_id=task_id, origin_thread_id=task['origin_thread_id'],
                               origin_bot_id=task['origin_bot_id'], parent_id=task['parent_id'],
                               supervisor_id='atlas', memory_bot_id=bot,
                               messages=[m for m in messages if bot in (m['sender'], m['recipient'])],
                               catalog_revision=task.get('catalog_revision', 0),
                               catalog_bots=task.get('catalog_bots', self.store.catalog_bots))
            prepared = first_plan if first and first_plan is not None else self._plan(bot, message, history, context, event, started)
            trusted = prepared if isinstance(prepared, TurnDecision) and self.core_runtime is not None else None
            if trusted is not None:
                if trusted.plan is None:
                    from core_router import reply
                    plan = reply('Teaching requires a current human message in the agent chat.')
                else:
                    plan = parse_bot_plan(json.dumps(trusted.plan), set(context['catalog_bots']))
                with self.lock:
                    self._check(event, started)
                    self.store.update_task(task_id, origin=trusted.origin, provider_snapshot=asdict(trusted.provider_snapshot),
                                           skill_snapshot=trusted.skill_snapshot)
            else:
                plan = prepared
            if self.core_runtime is not None and plan['kind'] == 'memory':
                from core_router import reply
                plan = reply('Teaching requires a current human message in the agent chat.')
            first = False
            with self.lock:
                self._check(event, started)
                if plan['kind'] == 'handoff':
                    self._transfer(task_id, bot, plan['recipient'], plan['message'], plan['reason'])
                    stack.append(bot)
                    bot, message = plan['recipient'], plan['message']
                    continue
                self.store.update_task(task_id, state='working')
            decision = 'core' if trusted is not None and trusted.deterministic else self._wait_readonly(
                lambda: self.selector(bot, message, plan, 'bot'), event, started, 'execution decision')
            with self.lock:
                self._check(event, started)
                task = self.store.task(task_id)
                if task.get('skill_snapshot'):
                    import server
                    from skill_api import skill_permissions
                    skill_permissions(server, plan['steps'])
                response = self.executor(bot, message, plan, 'bot', executor_decision=decision,
                                         before_dispatch=lambda: self._check(event, started))
                if trusted is not None:
                    response.setdefault('routing', {}).update(origin=trusted.origin, engine='core' if trusted.deterministic else 'llm',
                                                             model=trusted.provider_snapshot.model)
                jobs = []
                for kind, field in [('browser', 'task'), ('image', 'image_job')]:
                    job = response.get(field)
                    if job is not None:
                        if not job.get('id') or job['id'] not in response.get('job_ids', []):
                            raise ValueError('Execution returned no verifiable job ID')
                        jobs.append({'kind': kind, 'id': job['id']})
                if not jobs and response.get('state') not in {'replied', 'completed', 'started', 'needs-clarification'}:
                    raise ValueError('Asynchronous execution requires an owned job ID')
                if task.get('skill_snapshot') and jobs:
                    from action_engine import steps_digest
                    if len(jobs) != 1 or jobs[0]['kind'] != 'browser':
                        raise ValueError('A skill requires one owned action-engine job')
                    self.skill_submissions[task_id] = dict(job_id=jobs[0]['id'], steps_digest=steps_digest(plan['steps']))
                all_jobs = self.store.task(task_id)['jobs'] + jobs
                self.store.update_task(task_id, jobs=all_jobs, active_jobs=jobs, job_ids=[job['id'] for job in all_jobs], routing=response.get('routing', {}),
                                       notes=response.get('notes', []))
                self._record_jobs(task_id, [dict(response['task' if job['kind'] == 'browser' else 'image_job'], kind=job['kind']) for job in jobs])
                self._check(event, started)
            answer = self._observe(task_id, event, started) if jobs else response['answer']
            if answer is None:
                return
            with self.lock:
                self._check(event, started)
                if stack:
                    recipient = stack.pop()
                    self._transfer(task_id, bot, recipient, answer)
                    bot, message = recipient, answer
                else:
                    self._append(task_id, bot, 'user', answer)
                    # A synchronous launch is dispatched, never verified by us.
                    self.store.update_task(task_id, state='completed', answer=answer,
                                           execution_state=response['state'] if not jobs else 'completed')
                    return

    def _worker(self):
        while True:
            args = self.pending.get()
            task_id, _, _, _, event, _, _ = args
            try:
                self._run(*args)
            except Exception as exc:
                with self.lock:
                    task = self.store.task(task_id)
                    if task['state'] != 'stopped':
                        if isinstance(exc, TimeoutError):
                            event.set()
                            self._record_jobs(task_id, self._cancel_jobs(task))
                            self.store.update_task(task_id, cancellation_requested=bool(task.get('active_jobs', task['jobs'])))
                        self.store.update_task(task_id, state='stopped' if isinstance(exc, InterruptedError) else 'failed',
                                               error=str(exc), approval_required=False)
            finally:
                with self.lock:
                    try:
                        self._finish_skill(task_id)
                    except Exception as exc:
                        self.store.update_task(task_id, skill_record_error=str(exc))
                    if self.active_id == task_id:
                        self.active_id = None
                    self.cancel.pop(task_id, None)
                    self.provider_captures.pop(task_id, None)
                self.pending.task_done()
