"""Delete archives a bot and its chats, and refuses to delete Atlas."""
import json
import tempfile
import threading
import unittest
from pathlib import Path

from agent_catalog import AgentCatalog
from bot_api import BotApi, BotApiError
from bot_registry import load_registry
from bot_store import BotStore

REGISTRY = {
    "schema_version": 1,
    "main_manager": "atlas",
    "agents": [{
        "id": "atlas",
        "name": "Atlas",
        "role": "main_manager",
        "manager": None,
        "status": "active",
        "responsibilities": ["register and coordinate all agents"],
    }],
}


class Runtime:
    def __init__(self, data):
        self.DATA = data
        self.events = []

    def record_activity(self, kind, request, outcome):
        self.events.append((kind, request, outcome))


class BotDeleteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.data = root / "data"
        self.vault = root / "vault"
        self.data.mkdir()
        self.vault.mkdir()
        registry = root / "registry.json"
        registry.write_text(json.dumps(REGISTRY), encoding="utf-8")
        self.catalog = AgentCatalog(registry, self.data, self.vault)
        created = self.catalog.create({"name": "Helper", "role": "Notes"})
        self.bot_id = created["id"]
        bots = load_registry(registry)
        self.store = BotStore(self.data / "bots.sqlite3", bots)
        thread = self.store.create_thread(self.bot_id)
        self.store.append_message(thread, "user", self.bot_id, "hello")
        self.api = BotApi.__new__(BotApi)
        self.api.runtime = Runtime(self.data)
        self.api.catalog = self.catalog
        self.api.store = self.store
        self.api.bots = bots
        self.api.coordinator = type("C", (), {"lock": threading.Lock()})()
        self.api.skill_api = type("S", (), {"route": staticmethod(lambda path: None)})()

    def tearDown(self):
        self.tmp.cleanup()

    def test_delete_archives_chats_and_removes_the_agent(self):
        result = self.api.post("/api/bots/agents/" + self.bot_id + "/delete", {})
        self.assertTrue(result["ok"])
        archive = json.loads(Path(result["archive"]).read_text(encoding="utf-8"))
        self.assertEqual(archive["messages"][0]["text"], "hello")
        ids = {bot["id"] for bot in self.catalog.snapshot()["bots"]}
        self.assertNotIn(self.bot_id, ids)
        self.assertIn("atlas", ids)
        self.assertEqual(self.store.export_bot(self.bot_id)["threads"], [])
        self.assertEqual(self.api.runtime.events[0][0], "bot-deleted")

    def test_atlas_cannot_be_deleted(self):
        with self.assertRaises(BotApiError) as raised:
            self.api.post("/api/bots/agents/atlas/delete", {})
        self.assertEqual(raised.exception.status, 403)
        self.assertIn("atlas", {bot["id"] for bot in self.catalog.snapshot()["bots"]})


if __name__ == "__main__":
    unittest.main()
