from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from mnemos.config import load_config
from mnemos.factory import create_runtime


class CognitionTests(unittest.TestCase):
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

    def _add_memory(self) -> str:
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

    def test_clear_recall_uses_recognize_intent_and_persistent_afterimage(self):
        self._add_memory()
        query = "林夏你忘了吗"
        retrieval = self.agent.retrieval.retrieve(query)
        self.assertEqual("clear", retrieval.recall_state)
        state = self.agent.states.get_character()
        relationship = self.agent.states.get_relationship()
        plan = self.agent.planner.plan(query, retrieval, state, relationship)
        self.assertEqual("recognize", plan.intent)
        inner = self.agent.inner_state.observe_exchange(
            user_text=query,
            answer="没忘。她是你以前说过的那个人。",
            retrieval=retrieval,
            plan=plan,
            state=state,
        )
        self.assertIn("林夏", inner.preoccupation)
        self.assertIn("旧事", inner.emotional_residue)

        self.bundle.close()
        self.bundle = create_runtime(self.config)
        self.agent = self.bundle.agent
        restored = self.agent.inner_state.get()
        self.assertEqual(inner.afterimage, restored.afterimage)
        self.assertEqual("recognize", restored.last_intent)

    def test_context_includes_intent_and_unspoken_thought(self):
        self._add_memory()
        query = "林夏你忘了吗"
        retrieval = self.agent.retrieval.retrieve(query)
        state = self.agent.states.get_character()
        relationship = self.agent.states.get_relationship()
        plan = self.agent.planner.plan(query, retrieval, state, relationship)
        inner = self.agent.inner_state.observe_exchange(
            user_text=query,
            answer="没忘。",
            retrieval=retrieval,
            plan=plan,
            state=state,
        )
        messages, audit = self.agent.compiler.build(
            query,
            retrieval,
            state,
            relationship,
            inner_state=inner,
            plan=plan,
        )
        system = messages[0]["content"]
        self.assertIn("持续在心里的事", system)
        self.assertIn("本轮意图：recognize", system)
        self.assertIn("activation=", system)
        self.assertIn("结束规则", system)
        self.assertIn("不要求他继续回答", system)
        self.assertIn("不要硬把上一轮", system)

    def test_live_capability_context_overrides_old_web_denial(self):
        self.agent.store.add_turn("old", "user", "你可以上网了现在")
        self.agent.store.add_turn("old", "assistant", "我没法自己上网，也碰不到网页正文。")
        query = "你现在可以上网吗"
        retrieval = self.agent.retrieval.retrieve(query)
        messages, audit = self.agent.compiler.build(
            query,
            retrieval,
            self.agent.states.get_character(),
            self.agent.states.get_relationship(),
            capability_context=self.agent.actions.capability_text(),
        )
        self.assertIn("白名单", messages[0]["content"])
        self.assertIn("API/RSS", messages[0]["content"])
        self.assertFalse(any("我没法自己上网" in message["content"] for message in messages[1:]))

    def test_unresolved_recall_never_plans_absolute_denial(self):
        retrieval = self.agent.retrieval.retrieve("一个完全没出现过的名字是谁")
        state = self.agent.states.get_character()
        relationship = self.agent.states.get_relationship()
        plan = self.agent.planner.plan("一个完全没出现过的名字是谁", retrieval, state, relationship)
        self.assertEqual("unresolved", plan.certainty)
        self.assertIn("不要断言", plan.instruction)


if __name__ == "__main__":
    unittest.main()
