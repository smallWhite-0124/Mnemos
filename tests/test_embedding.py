from __future__ import annotations

import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from mnemos.config import load_config
from mnemos.factory import create_runtime


@unittest.skipUnless(os.getenv("MNEMOS_TEST_EMBEDDING") == "1", "embedding integration test disabled")
class EmbeddingTests(unittest.TestCase):
    def test_semantic_vector_recall(self):
        tmp = tempfile.TemporaryDirectory()
        bundle = None
        try:
            config = replace(
                load_config(),
                data_dir=Path(tmp.name),
                llm_mode="mock",
                embedding_enabled=True,
            )
            bundle = create_runtime(config)
            agent = bundle.agent
            self.assertIsNotNone(agent.embedder._ensure_model())
            agent.store.add_memory(
                subject="user",
                kind="preference",
                content="用户喜欢在安静的咖啡馆里写论文。",
                summary="喜欢安静环境写作",
                confidence=0.9,
                accessibility=0.9,
                cue_sensitivity=0.9,
                perspective="user_reported",
                emotional_owner="user",
                durability_floor=0.5,
            )
            agent.store.add_memory(
                subject="user",
                kind="preference",
                content="用户讨厌别人连续追问。",
                summary="讨厌连续追问",
                confidence=0.9,
                accessibility=0.9,
                cue_sensitivity=0.9,
                perspective="user_reported",
                emotional_owner="user",
                durability_floor=0.5,
            )
            results = agent.store.search_memories("适合专注创作的地方", limit=2)
            self.assertTrue(results)
            self.assertIn("咖啡馆", results[0]["content"])
        finally:
            if bundle:
                bundle.close()
            tmp.cleanup()


if __name__ == "__main__":
    unittest.main()