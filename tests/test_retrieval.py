from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from mnemos.config import load_config
from mnemos.factory import create_runtime
from mnemos.retrieval import is_explicit_recall, is_memory_inventory_question


class RetrievalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = replace(
            load_config(),
            data_dir=Path(self.tmp.name),
            embedding_enabled=False,
            llm_mode="mock",
        )
        self.bundle = create_runtime(self.config)
        self.agent = self.bundle.agent
        self.agent.complete_onboarding(
            {
                "name": "林",
                "tone": "balanced",
                "proactive_level": "balanced",
                "perception_enabled": False,
            }
        )

    def tearDown(self):
        self.bundle.close()
        self.tmp.cleanup()

    def _add_relationship_memory(self) -> str:
        return self.agent.store.add_memory(
            subject="user",
            kind="user_reported_episode",
            content="用户的初恋是林夏，两人已经分手。",
            summary="初恋林夏",
            confidence=0.95,
            sensitivity="sensitive",
            source="dialogue",
            evidence="我的初恋是林夏",
            accessibility=0.92,
            cue_sensitivity=0.95,
            perspective="user_reported",
            emotional_owner="user",
            durability_floor=0.8,
            mention_policy="cue_only",
        )

    def test_forgetting_phrases_are_explicit_recall(self):
        for query in (
            "林夏你忘了吗",
            "我以前肯定跟你提过",
            "林夏是谁",
            "你说说你记得什么关于我的事",
            "和我有关系的人有谁",
        ):
            with self.subTest(query=query):
                self.assertTrue(is_explicit_recall(query))

    def test_direct_cue_recalls_sensitive_cue_only_memory(self):
        memory_id = self._add_relationship_memory()
        result = self.agent.retrieval.retrieve("林夏你忘了吗")
        self.assertTrue(result.explicit)
        self.assertIn(memory_id, result.memory_ids)

    def test_successful_recall_overrides_old_denial_replies(self):
        self._add_relationship_memory()
        session = "old-session"
        self.agent.store.add_turn(session, "user", "林夏你忘了吗")
        self.agent.store.add_turn(session, "assistant", "我翻了一遍，真没有。你以前没跟我提过林夏这个人。")
        self.agent.store.add_turn(session, "user", "我以前肯定跟你提过")
        query = "林夏你忘了吗"
        result = self.agent.retrieval.retrieve(query)
        messages, audit = self.agent.compiler.build(
            query,
            result,
            self.agent.states.get_character(),
            self.agent.states.get_relationship(),
        )
        self.assertIn("林夏", messages[0]["content"])
        self.assertFalse(any("真没有" in message["content"] for message in messages[1:]))
        self.assertIn("覆盖此前", messages[0]["content"])

    def test_memory_meta_conversation_is_not_retrieved_as_fact(self):
        self.agent.store.add_memory(
            subject="user",
            kind="user_reported_episode",
            content="用户以为以前提过，但实际没有记录。",
            summary="以前提过但没有记录",
            confidence=0.9,
            source="consolidation",
            evidence="我以前肯定跟你提过",
            mention_policy="contextual",
        )
        result = self.agent.retrieval.retrieve("我以前肯定跟你提过")
        self.assertFalse(any("没有记录" in item["summary"] for item in result.memories))

    def test_broad_recall_returns_diverse_highlights(self):
        self.agent.store.add_memory(
            subject="user",
            kind="profile",
            content="用户是示例大学人工智能专业本科生。",
            summary="示例大学人工智能专业",
            confidence=0.95,
            source="user_explicit",
            pinned=True,
            accessibility=0.98,
            durability_floor=0.95,
        )
        self.assertTrue(is_memory_inventory_question("你说说你记得什么关于我的事"))
        result = self.agent.retrieval.retrieve("你说说你记得什么关于我的事")
        self.assertTrue(result.memories)
        self.assertTrue(any("示例大学" in item["summary"] for item in result.memories))

    def test_relationship_inventory_can_surface_sensitive_memory(self):
        memory_id = self._add_relationship_memory()
        result = self.agent.retrieval.retrieve("和我有关系的人有谁")
        self.assertIn(memory_id, result.memory_ids)


if __name__ == "__main__":
    unittest.main()
