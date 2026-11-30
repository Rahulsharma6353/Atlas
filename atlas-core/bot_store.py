"""Private SQLite conversations. Callers supply a private path and trusted bots.

This module opens no database on import. Runtime wiring must use the private
atlas-core/data/bots.sqlite3 location, never the agent governance repository.
Identity validation here is for trusted service calls; browser identity binding
is the API's responsibility and must happen before append_message is called.
"""

from contextlib import contextmanager
from pathlib import Path
import sqlite3
import json
from typing import Mapping
from uuid import uuid4
from dataclasses import asdict
from copy import deepcopy

from bot_registry import BotDefinition


class BotStore:
    def __init__(self, path: Path, bots: Mapping[str, BotDefinition]):
        self.path = Path(path)
        self.bots = dict(bots)
        self.catalog_revision = 0
        self.catalog_bots = {key: asdict(bot) for key, bot in bots.items()}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS threads (
                    id TEXT PRIMARY KEY, bot_id TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS messages (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                    id TEXT NOT NULL UNIQUE,
                    thread_id TEXT NOT NULL REFERENCES threads(id),
                    sender TEXT NOT NULL, recipient TEXT NOT NULL,
                    text TEXT NOT NULL, task_id TEXT, parent_id TEXT REFERENCES messages(id)
                );
                CREATE INDEX IF NOT EXISTS messages_thread_sequence
                    ON messages(thread_id, sequence);
                CREATE TABLE IF NOT EXISTS coordination_tasks (
                    id TEXT PRIMARY KEY,
                    origin_thread_id TEXT NOT NULL REFERENCES threads(id),
                    origin_bot_id TEXT NOT NULL, state TEXT NOT NULL,
                    details TEXT NOT NULL
                );
            ''')

    def publish_catalog(self, bots, snapshot):
        self.bots = dict(bots)
        self.catalog_revision = snapshot['revision']
        self.catalog_bots = {b['id']: deepcopy(b) for b in snapshot['bots']}

    @contextmanager
    def _connection(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys = ON')
        try:
            with db:
                yield db
        finally:
            db.close()

    def _bot(self, bot_id):
        if bot_id not in self.bots:
            raise ValueError('Unknown bot')

    @staticmethod
    def _thread(db, thread_id):
        row = db.execute('SELECT bot_id FROM threads WHERE id = ?', (thread_id,)).fetchone()
        if row is None:
            raise ValueError('Unknown thread')
        return row['bot_id']

    @staticmethod
    def _message_sequence(db, thread_id, message_id):
        row = db.execute('SELECT sequence FROM messages WHERE thread_id = ? AND id = ?', (thread_id, message_id)).fetchone()
        if row is None:
            raise ValueError('Message does not belong to this thread')
        return row['sequence']

    def create_thread(self, bot_id: str) -> str:
        self._bot(bot_id)
        thread_id = uuid4().hex
        with self._connection() as db:
            db.execute('INSERT INTO threads (id, bot_id) VALUES (?, ?)', (thread_id, bot_id))
        return thread_id

    def thread_owner(self, thread_id: str) -> str:
        with self._connection() as db:
            return self._thread(db, thread_id)

    def clear_thread_messages(self, thread_id: str) -> int:
        """Clear chat messages in a thread while preserving all private bot memory & knowledge."""
        with self._connection() as db:
            self._thread(db, thread_id)
            cur = db.execute('DELETE FROM messages WHERE thread_id = ?', (thread_id,))
            return int(cur.rowcount or 0)

    def create_task(self, thread_id: str, bot_id: str) -> dict:
        self._bot(bot_id)
        task = dict(id=uuid4().hex, origin_thread_id=thread_id, origin_bot_id=bot_id,
                    state='queued', handoffs=0, jobs=[], approval_required=False,
                    parent_id=None, error='', answer='', cancellation_requested=False,
                    supervisor_id='atlas', events=[])
        task.update(catalog_revision=self.catalog_revision, catalog_bots=deepcopy(self.catalog_bots))
        with self._connection() as db:
            if self._thread(db, thread_id) != bot_id:
                raise ValueError('Task must originate from the thread owner')
            db.execute('INSERT INTO coordination_tasks VALUES (?, ?, ?, ?, ?)',
                       (task['id'], thread_id, bot_id, task['state'], json.dumps(task)))
        return task

    @staticmethod
    def _task(db, task_id):
        row = db.execute('SELECT details FROM coordination_tasks WHERE id = ?', (task_id,)).fetchone()
        if row is None:
            raise ValueError('Unknown coordination task')
        task = json.loads(row['details'])
        if BotStore._thread(db, task['origin_thread_id']) != task['origin_bot_id']:
            raise ValueError('Task origin ownership mismatch')
        return task

    def task(self, task_id: str) -> dict:
        with self._connection() as db:
            return self._task(db, task_id)

    def latest_task(self) -> dict | None:
        """Discover only a persisted service-created task, with origin validation."""
        with self._connection() as db:
            row = db.execute('SELECT id FROM coordination_tasks ORDER BY rowid DESC LIMIT 1').fetchone()
            return self._task(db, row['id']) if row else None

    def update_task(self, task_id: str, **changes) -> dict:
        if set(changes) & {'id', 'origin_thread_id', 'origin_bot_id', 'catalog_revision', 'catalog_bots', 'supervisor_id', 'events'}:
            raise ValueError('Task origin is immutable')
        if 'state' in changes and changes['state'] not in {
                'queued', 'planning', 'working', 'awaiting_approval', 'completed', 'failed', 'stopped'}:
            raise ValueError('Invalid coordination state')
        with self._connection() as db:
            db.execute('BEGIN IMMEDIATE')
            task = self._task(db, task_id)
            previous_state = task['state']
            task.update(changes)
            if task['state'] != previous_state:
                terminal = task['state'] in {'completed', 'failed', 'stopped'}
                task.setdefault('events', []).append(dict(
                    kind='outcome' if terminal else 'progress', task_id=task_id,
                    sender=task.get('current_bot', task['origin_bot_id']), recipient='atlas',
                    parent_id=task['parent_id'], state=task['state'],
                    text=task.get('answer') or task.get('error') or task['state']))
            db.execute('UPDATE coordination_tasks SET state = ?, details = ? WHERE id = ?',
                       (task['state'], json.dumps(task, ensure_ascii=False), task_id))
        return task

    def recover_tasks(self) -> None:
        with self._connection() as db:
            db.execute('BEGIN IMMEDIATE')
            rows = db.execute("SELECT id FROM coordination_tasks WHERE state IN ('queued','planning','working','awaiting_approval')").fetchall()
            for row in rows:
                task = self._task(db, row['id'])
                task.update(state='failed', approval_required=False,
                            error='Coordination interrupted by restart. Review the retained job status before starting again; actions were not replayed.')
                task.setdefault('events', []).append(dict(
                    kind='outcome', task_id=task['id'],
                    sender=task.get('current_bot', task['origin_bot_id']), recipient='atlas',
                    parent_id=task['parent_id'], state='failed', text=task['error']))
                db.execute('UPDATE coordination_tasks SET state = ?, details = ? WHERE id = ?',
                           ('failed', json.dumps(task, ensure_ascii=False), task['id']))

    def append_task_message(self, task_id: str, thread_id: str, sender: str, recipient: str,
                            text: str, parent_id: str | None = None) -> dict:
        """Trusted task traces/results, validated against their immutable origin.

        This separate seam can deliver a real delegated result to the origin's
        user. append_message and history retain strict direct chat ownership.
        """
        if sender == recipient or not isinstance(text, str):
            raise ValueError('Invalid task message')
        message = dict(id=uuid4().hex, thread_id=thread_id, sender=sender,
                       recipient=recipient, text=text, task_id=task_id, parent_id=parent_id)
        with self._connection() as db:
            db.execute('BEGIN IMMEDIATE')
            task = self._task(db, task_id)
            identities = set(task.get('catalog_bots', self.bots)) | {'user'}
            if sender not in identities or recipient not in identities:
                raise ValueError('Invalid task message identity')
            if task['origin_thread_id'] != thread_id:
                raise ValueError('Task message does not belong to this origin thread')
            if sender == 'user' and recipient != task['origin_bot_id']:
                raise ValueError('User task input must use the thread owner')
            if parent_id is not None:
                parent = db.execute('SELECT task_id FROM messages WHERE id = ? AND thread_id = ?', (parent_id, thread_id)).fetchone()
                if parent is None or parent['task_id'] != task_id:
                    raise ValueError('Parent must belong to this coordination task')
            db.execute('''INSERT INTO messages
                (id, thread_id, sender, recipient, text, task_id, parent_id)
                VALUES (:id, :thread_id, :sender, :recipient, :text, :task_id, :parent_id)''', message)
            task.setdefault('events', []).append(dict(
                kind='handoff' if 'user' not in (sender, recipient) else 'message',
                supervisor_id='atlas', message_id=message['id'], **{key: message[key]
                    for key in ('task_id', 'sender', 'recipient', 'parent_id', 'text')}))
            db.execute('UPDATE coordination_tasks SET details = ? WHERE id = ?',
                       (json.dumps(task, ensure_ascii=False), task_id))
        return message

    def task_messages(self, task_id: str) -> list[dict]:
        with self._connection() as db:
            task = self._task(db, task_id)
            rows = db.execute('''SELECT id, thread_id, sender, recipient, text, task_id, parent_id
                FROM messages WHERE task_id = ? AND thread_id = ? ORDER BY sequence''',
                              (task_id, task['origin_thread_id'])).fetchall()
        return [dict(row) for row in rows]

    def append_message(self, thread_id: str, sender: str, recipient: str, text: str,
                       task_id: str | None = None, parent_id: str | None = None) -> dict:
        identities = set(self.bots) | {'user'}
        if sender not in identities or recipient not in identities or sender == recipient:
            raise ValueError('Invalid message identities')
        if not isinstance(text, str):
            raise ValueError('Message text must be a string')
        if any(value is not None and (not isinstance(value, str) or not value) for value in (task_id, parent_id)):
            raise ValueError('Task and parent IDs must be nonempty strings')
        message = dict(id=uuid4().hex, thread_id=thread_id, sender=sender,
                       recipient=recipient, text=text, task_id=task_id, parent_id=parent_id)
        with self._connection() as db:
            db.execute('BEGIN IMMEDIATE')
            owner = self._thread(db, thread_id)
            if 'user' in (sender, recipient) and owner not in (sender, recipient):
                raise ValueError('Direct messages must use the thread owner')
            if parent_id is not None:
                self._message_sequence(db, thread_id, parent_id)
            db.execute('''INSERT INTO messages
                (id, thread_id, sender, recipient, text, task_id, parent_id)
                VALUES (:id, :thread_id, :sender, :recipient, :text, :task_id, :parent_id)''', message)
        return message

    def history(self, thread_id: str, bot_id: str, limit: int = 10) -> list[tuple[str, str]]:
        self._bot(bot_id)
        if type(limit) is not int or limit < 0:
            raise ValueError('History limit must be a nonnegative integer')
        with self._connection() as db:
            if self._thread(db, thread_id) != bot_id or limit == 0:
                return []
            rows = db.execute('''SELECT sender, text FROM messages
                WHERE thread_id = ? AND (sender = ? OR recipient = ?)
                ORDER BY sequence DESC LIMIT ?''', (thread_id, bot_id, bot_id, limit)).fetchall()
        return [('assistant' if row['sender'] == bot_id else 'user', row['text']) for row in reversed(rows)]

    def export_bot(self, bot_id: str) -> dict:
        with self._connection() as db:
            threads = [dict(row) for row in db.execute('SELECT id, bot_id FROM threads WHERE bot_id = ?', (bot_id,))]
            ids = [thread['id'] for thread in threads]
            if ids:
                marks = ','.join('?' * len(ids))
                messages = [dict(row) for row in db.execute(
                    f'SELECT id, thread_id, sender, recipient, text, task_id, parent_id FROM messages WHERE thread_id IN ({marks}) ORDER BY sequence', ids)]
                tasks = [dict(row) for row in db.execute(
                    f'SELECT id, origin_thread_id, origin_bot_id, state, details FROM coordination_tasks WHERE origin_bot_id = ? OR origin_thread_id IN ({marks})',
                    [bot_id, *ids])]
            else:
                messages = []
                tasks = [dict(row) for row in db.execute(
                    'SELECT id, origin_thread_id, origin_bot_id, state, details FROM coordination_tasks WHERE origin_bot_id = ?', (bot_id,))]
        return {'threads': threads, 'messages': messages, 'coordination_tasks': tasks}

    def remove_bot(self, bot_id: str) -> None:
        with self._connection() as db:
            db.execute('BEGIN IMMEDIATE')
            ids = [row['id'] for row in db.execute('SELECT id FROM threads WHERE bot_id = ?', (bot_id,))]
            if ids:
                marks = ','.join('?' * len(ids))
                db.execute(f'UPDATE messages SET parent_id = NULL WHERE thread_id IN ({marks})', ids)
                db.execute(f'DELETE FROM messages WHERE thread_id IN ({marks})', ids)
                db.execute(
                    f'DELETE FROM coordination_tasks WHERE origin_bot_id = ? OR origin_thread_id IN ({marks})',
                    [bot_id, *ids])
                db.execute('DELETE FROM threads WHERE bot_id = ?', (bot_id,))
            else:
                db.execute('DELETE FROM coordination_tasks WHERE origin_bot_id = ?', (bot_id,))

    def messages(self, thread_id: str, after_id: str | None = None) -> list[dict]:
        with self._connection() as db:
            self._thread(db, thread_id)
            sequence = 0 if after_id is None else self._message_sequence(db, thread_id, after_id)
            rows = db.execute('''SELECT id, thread_id, sender, recipient, text, task_id, parent_id
                FROM messages WHERE thread_id = ? AND sequence > ? ORDER BY sequence''', (thread_id, sequence)).fetchall()
        return [dict(row) for row in rows]
