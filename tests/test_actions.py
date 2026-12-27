from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from mnemos.actions import ActionRouter, TOOLS
from mnemos.config import load_config
from mnemos.factory import create_runtime


class ActionRouterTests(unittest.TestCase):
    def setUp(self):
        self.router = ActionRouter()

    def test_explicit_play_request_routes_to_2048(self):
        action = self.router.route("去玩一局 2048")
        self.assertIsNotNone(action)
        self.assertEqual("play_2048", action.kind)

    def test_capability_question_does_not_execute(self):
        self.assertIsNone(self.router.route("你会玩 2048 吗？"))
        self.assertIsNone(self.router.route("你能不能上网看新闻？"))

    def test_browse_focus_is_inferred_from_user_words(self):
        self.assertEqual("新闻", self.router.infer_browse_focus("去上网看看新闻"))
        self.assertEqual("论文 研究", self.router.infer_browse_focus("读篇论文"))
        self.assertEqual("游戏 棋", self.router.infer_browse_focus("玩棋类游戏"))

    def test_capability_text_reflects_current_tools(self):
        text = self.router.capability_text()
        self.assertIn("白名单", text)
        self.assertIn("API/RSS", text)
        self.assertIn("MuMu/手机", text)

    def test_native_tool_registry_is_exposed(self):
        names = {item["function"]["name"] for item in TOOLS}
        self.assertIn("play_2048", names)
        self.assertIn("browse_web", names)
        self.assertIn("play_browser_game", names)
        self.assertIn("play_phone", names)

    def test_action_gate_skips_capability_questions(self):
        self.assertTrue(self.router.should_plan("去玩一局 2048"))
        self.assertFalse(self.router.should_plan("你会玩 2048 吗？"))

    def test_browse_and_unsupported_actions_are_distinct(self):
        self.assertEqual("browse_web", self.router.route("去上网逛逛").kind)
        self.assertEqual("unsupported_game", self.router.route("去玩 4399").kind)
        self.assertEqual("unsupported_social", self.router.route("帮我发微信消息").kind)


class ActionExecutionTests(unittest.TestCase):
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

    def test_play_request_actually_creates_experience_and_life_event(self):
        events = list(self.agent.stream_chat("去玩一局 2048"))
        done = [event for event in events if event.get("type") == "done"][0]
        self.assertIn("已实际完成一局", done["action_context"])
        self.assertIsNotNone(self.agent.life.pending_event())
        self.assertTrue(any("2048" in item["summary"] for item in self.agent.list_memories()))

    def test_native_tool_call_executes_real_tool(self):
        class FakeToolLLM:
            name = "deepseek"

            def plan_tools(self, messages, tools):
                return [{"id": "call_1", "name": "play_2048", "arguments": {}}]

        self.agent.llm = FakeToolLLM()
        context, events = self.agent._execute_user_actions("去玩一局 2048")
        self.assertIn("已实际完成一局", context)
        self.assertEqual("play_2048", events[0]["name"])
        self.assertTrue(events[0]["ok"])
        self.assertIsNotNone(self.agent.life.pending_event())

    def test_completed_action_gets_result_intent(self):
        action_context = self.agent._execute_user_action("去玩一局 2048")
        retrieval = self.agent.retrieval.retrieve("去玩一局 2048")
        plan = self.agent.planner.plan(
            "去玩一局 2048",
            retrieval,
            self.agent.states.get_character(),
            self.agent.states.get_relationship(),
            action_context=action_context,
        )
        self.assertEqual("action_result", plan.intent)
        self.assertIn("已经发生", plan.instruction)

    def test_unsupported_request_cannot_pretend_success(self):
        events = list(self.agent.stream_chat("去玩 4399"))
        done = [event for event in events if event.get("type") == "done"][0]
        self.assertIn("尚未接入", done["action_context"])
        self.assertIsNone(self.agent.life.pending_event())


if __name__ == "__main__":
    unittest.main()
