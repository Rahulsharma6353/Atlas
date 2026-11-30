"""Unit tests for Atlas's native Supermemory Living Knowledge Graph & User Profile engine."""
import tempfile
import unittest
from pathlib import Path

from memory_orchestrator import MemoryOrchestrator


class SupermemoryEngineTests(unittest.TestCase):
    def test_atomic_extraction_version_chains_forget_and_graph(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            orch = MemoryOrchestrator(root / "data", vault_dir=root / "memory-vault")

            # 1. Ingest initial preference + secret scrubbing
            fake_tok = "sk-" + ("supersec" * 3) + "1234"
            r1 = orch.add_supermemory(
                content=f"My favorite video tool is Remotion and api_key={fake_tok}.",
                title="Video Tool Preference",
                bot_id="atlas",
            )
            self.assertTrue(r1["ok"])
            self.assertTrue(r1["extracted_facts"])
            self.assertNotIn(fake_tok, r1["extracted_facts"][0]["fact"])

            # 2. Ingest updated contradictory preference -> triggers Supermemory `updates` chain!
            r2 = orch.add_supermemory(
                content="My favorite video tool is HyperFrames.",
                title="Updated Video Tool Preference",
                bot_id="atlas",
            )
            self.assertTrue(r2["ok"])
            prof = orch.get_profile(bot_id="atlas")
            static_texts = [x["memory"] for x in prof["profile"]["static"]]
            self.assertTrue(any("HyperFrames" in t for t in static_texts))
            self.assertFalse(any("Remotion" in t for t in static_texts))
            self.assertEqual(len(prof["version_history"]), 1)
            self.assertIn("HyperFrames", prof["version_history"][0]["current"])
            self.assertIn("Remotion", prof["version_history"][0]["previous"])

            # 3. Supermemory Graph contains both Document cards and Memory hexagons + `updates` edge
            graph = orch.supermemory_graph(bot_id="atlas")
            node_types = {n["type"] for n in graph["nodes"]}
            edge_types = {e["edgeType"] for e in graph["edges"]}
            self.assertIn("document", node_types)
            self.assertIn("memory", node_types)
            self.assertIn("document", edge_types)
            self.assertIn("updates", edge_types)

            # 4. Soft forget hides fact from profile & search while keeping source document intact
            fg = orch.forget_fact(query="HyperFrames", bot_id="atlas")
            self.assertTrue(fg["ok"])
            prof_after = orch.get_profile(bot_id="atlas")
            self.assertFalse(any("HyperFrames" in x["memory"] for x in prof_after["profile"]["static"]))
            self.assertIsNotNone(orch.get_note(memory_id=r2["id"], bot_id="atlas"))

            # Restore brings it back
            rs = orch.forget_fact(fact_id=fg["id"], bot_id="atlas", restore=True)
            self.assertTrue(rs["ok"])
            prof_restored = orch.get_profile(bot_id="atlas")
            self.assertTrue(any("HyperFrames" in x["memory"] for x in prof_restored["profile"]["static"]))

            # 5. Per-bot containerTag isolation
            orch.add_supermemory(
                content="I prefer Rust for low-latency trading engines.",
                title="Private AXL Fact",
                bot_id="axl",
            )
            atlas_prof = orch.get_profile(bot_id="atlas")
            axl_prof = orch.get_profile(bot_id="axl")
            self.assertFalse(any("Rust" in x["memory"] for x in atlas_prof["profile"]["static"]))
            self.assertTrue(any("Rust" in x["memory"] for x in axl_prof["profile"]["static"]))


if __name__ == "__main__":
    unittest.main()
