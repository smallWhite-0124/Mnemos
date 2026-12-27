from __future__ import annotations

import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from mnemos.config import load_config, save_api_key
from mnemos.factory import create_runtime


class MemoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = replace(load_config(), data_dir=Path(self.tmp.name), embedding_enabled=False, llm_mode="mock")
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

    def test_user_reported_memory_is_not_character_memory(self):
        list(self.agent.stream_chat("我小时候去过一个特别开心的地方，到现在还会想起"))
        memories = self.agent.list_memories()
        episodes = [item for item in memories if item["kind"] == "user_reported_episode"]
        anchors = [item for item in memories if item["kind"] == "character_anchor_episode"]
        self.assertEqual(1, len(episodes))
        self.assertEqual(0, len(anchors))
        self.assertEqual("user_reported", episodes[0]["perspective"])
        self.assertEqual("user", episodes[0]["emotional_owner"])
        self.assertEqual("cue_only", episodes[0]["mention_policy"])

    def test_cued_recall_returns_user_story_without_claiming_it(self):
        first = list(self.agent.stream_chat("我小时候去过一个特别开心的地方，到现在还会想起"))
        self.assertFalse(any(event["type"] == "error" for event in first))
        second = list(self.agent.stream_chat("你还记得我小时候那个地方吗？"))
        answer = "".join(event.get("text", "") for event in second if event["type"] == "chunk")
        self.assertIn("以前", answer)
        self.assertNotIn("我也记得我小时候", answer)
        episodes = [item for item in self.agent.list_memories() if item["kind"] == "user_reported_episode"]
        self.assertEqual(1, len(episodes), "recall question must not create a new episode")

    def test_profile_context_hides_memory_system_failures(self):
        self.agent.store.add_memory(
            subject="user",
            kind="preference",
            content="用户以为以前提过，但实际没有记录。",
            summary="以前提过但没有记录",
            confidence=0.9,
            source="consolidation",
            mention_policy="contextual",
        )
        summaries = [
            item["summary"]
            for item in self.agent.store.profile_context(50)
        ]
        self.assertFalse(any("没有记录" in summary for summary in summaries))

    def test_memory_accusation_is_not_saved_as_an_episode(self):
        list(self.agent.stream_chat("我以前肯定跟你提过"))
        episodes = [
            item for item in self.agent.list_memories()
            if item["kind"] == "user_reported_episode"
        ]
        self.assertFalse(any("提过" in item["content"] for item in episodes))

    def test_tts_setting_persists(self):
        result = self.agent.update_settings({"tts_enabled": True})
        self.assertTrue(result["ok"])
        self.assertEqual("1", self.agent.store.get_setting("tts_enabled"))
        self.assertTrue(self.agent.bootstrap()["settings"]["tts_enabled"])

    def test_user_name_setting_persists(self):
        result = self.agent.update_settings({"user_name": "小林"})
        self.assertTrue(result["ok"])
        self.assertEqual("小林", self.agent.store.get_setting("user_name"))
        self.assertEqual("小林", self.agent.bootstrap()["settings"]["user_name"])

    def test_user_name_can_be_cleared(self):
        self.agent.update_settings({"user_name": "小林"})
        result = self.agent.update_settings({"user_name": ""})
        self.assertTrue(result["ok"])
        self.assertEqual("", self.agent.store.get_setting("user_name"))
        self.assertEqual("", self.agent.bootstrap()["settings"]["user_name"])

    def test_desktop_category_is_sent_to_chat_context(self):
        class CaptureLLM:
            name = "mock"
            messages = None

            def stream(self, messages, context):
                self.messages = messages
                yield "[[emotion=neutral;motion=idle;intensity=0.3;gaze=user]]\n好的。"

            def complete(self, messages, **kwargs):
                return "{}"

        self.agent.update_settings({"perception_enabled": True})
        self.agent.presence_tick(
            world={
                "category": "code",
                "idle_seconds": 42,
                "fullscreen": False,
                "sensitive": False,
                "app_name": "code.exe",
                "app_label": "VS Code",
                "title": "secret.py",
            }
        )
        fake = CaptureLLM()
        self.agent.llm = fake
        self.agent.consolidation.llm = fake
        list(self.agent.stream_chat("我现在像在做什么？"))
        system = fake.messages[0]["content"]
        self.assertIn("前台应用：VS Code", system)
        self.assertIn("前台应用类别：开发工具/代码编辑器", system)
        self.assertNotIn("secret.py", system)

    def test_perception_snapshot_is_available_to_ui_and_chat(self):
        self.agent.update_settings({"perception_enabled": True})
        events = self.agent.presence_tick(
            world={
                "category": "short_video",
                "app_label": "抖音",
                "idle_seconds": 12,
                "fullscreen": False,
                "sensitive": False,
                "app_name": "douyin.exe",
            }
        )
        world_events = [event for event in events if event["type"] == "world"]
        self.assertTrue(world_events)
        self.assertEqual("抖音", world_events[-1]["world"]["app_label"])
        self.assertEqual("抖音", self.agent.bootstrap()["world"]["app_label"])

    def test_late_metadata_marker_is_removed_from_stream(self):
        class LateMetaLLM:
            name = "mock"

            def stream(self, messages, context):
                yield "被夸还是有点不好意思。"
                yield "不过这些是你自己讲给我听的，不是我猜的。"
                yield "[[emotion=embarrassed;motion=look_away;"
                yield "intensity=0.8;gaze=away]]"

            def complete(self, messages, **kwargs):
                return "{}"

        fake = LateMetaLLM()
        self.agent.llm = fake
        self.agent.consolidation.llm = fake
        events = list(self.agent.stream_chat("你猜到了吗？"))
        answer = "".join(event.get("text", "") for event in events if event.get("type") == "chunk")
        self.assertNotIn("[[", answer)
        self.assertNotIn("emotion=", answer)
        self.assertIn("不是我猜的", answer)
        meta_events = [event for event in events if event.get("type") == "meta"]
        self.assertTrue(meta_events)
        self.assertEqual("embarrassed", meta_events[-1]["emotion"])
        self.assertEqual("look_away", meta_events[-1]["motion"])

    def test_api_key_can_be_saved_and_reloaded(self):
        env_name = "MNEMOS_TEST_RUNTIME_API_KEY"
        env_path = Path(self.tmp.name) / ".env"
        original_name = self.agent.config.llm_api_key_env
        original_mode = self.agent.config.llm_mode
        try:
            self.agent.config.llm_api_key_env = env_name
            self.agent.config.llm_mode = "auto"
            save_api_key("sk-" + "x" * 36, env_name=env_name, env_path=env_path)
            self.assertIn("sk-", env_path.read_text(encoding="utf-8"))
            self.assertEqual("deepseek", self.agent.reload_llm()["mode"])
            save_api_key("", env_name=env_name, env_path=env_path)
            self.assertNotIn("sk-", env_path.read_text(encoding="utf-8"))
            self.assertEqual("mock", self.agent.reload_llm()["mode"])
        finally:
            os.environ.pop(env_name, None)
            self.agent.config.llm_api_key_env = original_name
            self.agent.config.llm_mode = original_mode
            self.agent.reload_llm()

    def test_open_loop_normalizes_third_person_prefix(self):
        loop_id = self.agent.store.create_open_loop("用户论文的检索部分还没解决")
        loops = self.agent.store.list_open_loops()
        self.assertTrue(any(item["id"] == loop_id for item in loops))
        self.assertEqual("论文的检索部分还没解决", loops[0]["content"])

    def test_memory_correction_and_why(self):
        memory_id = self.agent.store.add_memory(
            subject="user",
            kind="preference",
            content="用户喜欢长篇解释。",
            evidence="用户：我喜欢长篇解释",
            perspective="user_reported",
            emotional_owner="user",
            durability_floor=0.5,
        )
        self.agent.store.record_context_audit(
            "trace-test", [memory_id], ["喜欢长篇解释"], 20, "chat"
        )
        why = self.agent.memory_why(memory_id)
        self.assertEqual("用户喜欢长篇解释。", why["memory"]["content"])
        self.assertTrue(why["usages"])
        result = self.agent.correct_memory(memory_id, "用户喜欢先给结论，再按需展开。")
        self.assertTrue(result["ok"])
        old = self.agent.store.get_memory(memory_id)
        new = self.agent.store.get_memory(result["new_id"])
        self.assertEqual("superseded", old["status"])
        self.assertIn("先给结论", new["content"])

    def test_quiet_request_updates_setting(self):
        list(self.agent.stream_chat("安静点，先别主动说话"))
        self.assertEqual("quiet", self.agent.store.get_setting("proactive_level"))

    def test_character_anchor_remains_first_person(self):
        self.agent.store.add_memory(
            subject="character",
            kind="character_anchor_episode",
            content="那天你第一次认真夸我，我移开了视线。",
            summary="第一次被认真夸奖",
            confidence=0.95,
            source="interaction",
            evidence="用户第一次认真夸奖 Mnemos",
            perspective="character_experienced",
            emotional_owner="character",
            subjective_frame={
                "noticed": "用户突然认真起来",
                "reaction": "我短暂移开视线",
                "meaning": "那是一次关系变化",
            },
            emotional_intensity=0.8,
            identity_relevance=0.8,
            durability_floor=0.88,
            mention_policy="contextual",
        )
        results = self.agent.store.search_memories("第一次认真夸我", explicit=True, include_archived=True)
        self.assertTrue(results)
        self.assertEqual("character_experienced", results[0]["perspective"])
        self.assertEqual("character", results[0]["emotional_owner"])