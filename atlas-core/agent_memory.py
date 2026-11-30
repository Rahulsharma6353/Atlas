"""Agent-owned Obsidian lessons and scope-before-ranking retrieval."""
from pathlib import Path
import re
import os
from uuid import uuid4
from agent_catalog import AgentCatalog
from vault_index import search

class AgentMemory:
    def __init__(self, vault: Path, data_dir: Path):
        self.vault, self.data_dir = Path(vault), Path(data_dir)

    @staticmethod
    def _id(bot_id):
        if not isinstance(bot_id, str) or not re.fullmatch(r'[a-z][a-z0-9-]*', bot_id):
            raise ValueError('Invalid agent ID')
        return bot_id

    def provision(self, agent: dict) -> Path:
        folder = self.vault / 'Agents' / self._id(agent['id'])
        AgentCatalog._safe(folder)
        folder.mkdir(parents=True, exist_ok=True)
        identity = folder / 'Identity.md'
        AgentCatalog._safe(identity)
        if not identity.exists():
            identity.write_text(f"# {agent['name']}\n\nID: {agent['id']}\nManager: {agent.get('manager')}\nRole: {agent['role']}\n\n{agent.get('instructions', '')}\n", encoding='utf-8')
        return folder

    def _allowed(self, bot_id, path):
        try:
            relative = path.relative_to(self.vault)
            resolved = path.resolve().relative_to(self.vault.resolve())
            # Reject every alias; lexical shared paths cannot import private notes.
            if relative != resolved:
                return False
            AgentCatalog._safe(path)
            # Every bot (including Atlas) has strictly separate private memory under Agents/<bot_id>/.
            # Notes outside Agents/ remain shared user vault context.
            return relative.parts[0].lower() != 'agents' or (len(relative.parts) > 2 and relative.parts[1] == bot_id)
        except (ValueError, OSError):
            return False

    def search(self, bot_id: str, query: str) -> list[dict]:
        self._id(bot_id)
        database = self.data_dir / 'agent-indexes' / (bot_id + '.sqlite3')
        AgentCatalog._safe(database)
        return search(self.vault, database, query,
                      allowed=lambda path: self._allowed(bot_id, path))

    def save_lesson(self, bot_id: str, text: str, *, verified: bool = False, before_write=None) -> Path:
        folder = self.vault / 'Agents' / self._id(bot_id)
        AgentCatalog._safe(folder)
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / ('Lesson-' + uuid4().hex + '.md')
        if before_write:
            before_write()
        AgentCatalog._safe(path)
        temporary = path.with_suffix('.tmp')
        try:
            with temporary.open('x', encoding='utf-8') as stream:
                stream.write('# Lesson\n\nOwner: ' + bot_id + '\nVerified: ' + str(bool(verified)).lower() + '\n\n' + text + '\n')
                stream.flush()
                os.fsync(stream.fileno())
            AgentCatalog._safe(path)
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
        return path

    def recent_lessons(self, bot_id, limit=6):
        """Newest lessons this agent was taught. Other agents' folders are not read."""
        folder = self.vault / 'Agents' / self._id(bot_id)
        AgentCatalog._safe(folder)
        if not folder.is_dir():
            return []
        from bot_knowledge import scrub
        found = []
        for path in folder.glob('Lesson-*.md'):
            if not self._allowed(bot_id, path):
                continue
            try:
                found.append((path.stat().st_mtime, path))
            except OSError:
                continue
        found.sort(key=lambda item: item[0], reverse=True)
        lessons, budget = [], 4000
        for _, path in found[:limit]:
            try:
                text = scrub(path.read_text(encoding='utf-8', errors='replace')).strip()
            except OSError:
                continue
            excerpt = text[:min(1200, budget)]
            if not excerpt:
                continue
            lessons.append({'path': 'Agents/' + bot_id + '/' + path.name, 'excerpt': excerpt})
            budget -= len(excerpt)
            if budget <= 0:
                break
        return lessons
