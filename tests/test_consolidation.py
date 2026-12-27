from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from mnemos.config import load_config
from mnemos.factory import create_runtime


class ConsolidationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = replace(load_config(), data_dir=Path(self.tmp.name), embedding_enabled=False, llm_mode="mock")
        self.bundle = create_runtime(self.config)
        self.agent = self.bundle.agent
        self.agent.complete_onboarding(
            {
                "name": "林",
                "tone": "balanced",
                "proactive_level": "quiet",
                "perception_enabled": False,
            }
        )

    def tearDown(self):
        self.bundle.close()
        self.tmp.cleanup()

    def test_mock_consolidation_builds_profile_and_marks_turns(self):
        messages = [
            "我喜欢你说话直接一点",
            "我最近在准备论文第 3 节",
            "我有点累，但还是想继续写",
        ]
        for message in messages:
            list(self.agent.stream_chat(message))
        self.agent.force_consolidate()
        self.assertEqual([], self.agent.store.unconsolidated_turns(limit=20))
        snapshot = self.agent.store.get_active_profile_snapshot()
        self.assertIsNotNone(snapshot)
        self.assertIn("称呼：林", snapshot["content"])
        self.assertGreaterEqual(snapshot["version"], 1)

    def test_force_consolidation_without_turns_still_provides_profile(self):
        result = self.agent.force_consolidate()
        self.assertTrue(result.get("ok"))
        snapshot = self.agent.profile_snapshot()
        self.assertIn("称呼：林", snapshot["content"])

    def test_cross_session_profile_and_memory_survive_restart(self):
        old_session = self.agent.session_id
        for message in [
            "我喜欢你先给结论",
            "我在准备一个记忆系统项目",
            "我有点累，但还想继续",
        ]:
            list(self.agent.stream_chat(message))
        self.agent.force_consolidate()
        self.bundle.close()
        self.bundle = create_runtime(self.config)
        self.agent = self.bundle.agent
        self.assertNotEqual(old_session, self.agent.session_id)
        boot = self.agent.bootstrap()
        self.assertIn("称呼：林", boot["profile_snapshot"]["content"])
        self.assertGreaterEqual(len(self.agent.list_memories()), 2)

    def test_character_anchor_requires_actual_dialogue_evidence(self):
        dialogue = "用户：这是你第一次认真夸我。\nMnemos：……我记住了。"
        valid = {
            "kind": "character_anchor_episode",
            "content": "她记得第一次被用户认真夸奖，短暂移开了视线。",
            "summary": "第一次被认真夸奖",
            "evidence_excerpt": "这是你第一次认真夸我",
            "subjective_frame": {
                "noticed": "用户突然认真起来",
                "reaction": "短暂移开视线",
                "meaning": "关系发生了变化",
            },
            "confidence": 0.9,
            "mention_policy": "contextual",
        }
        candidate = self.agent.consolidation._validate_candidate(valid, dialogue)
        self.assertIsNotNone(candidate)
        self.assertEqual("character_experienced", candidate["perspective"])
        invalid = dict(valid)
        invalid["evidence_excerpt"] = "对话中不存在的证据"
        self.assertIsNone(self.agent.consolidation._validate_candidate(invalid, dialogue))

    def test_user_reported_story_is_forced_to_user_perspective(self):
        candidate = self.agent.consolidation._validate_candidate(
            {
                "kind": "user_reported_episode",
                "content": "用户小时候最喜欢去海边。",
                "evidence_excerpt": "我小时候最喜欢去海边",
                "perspective": "character_experienced",
                "emotional_owner": "character",
            },
            "用户：我小时候最喜欢去海边",
        )
        self.assertIsNotNone(candidate)
        self.assertEqual("user_reported", candidate["perspective"])
        self.assertEqual("user", candidate["emotional_owner"])

    def test_vague_open_loop_summary_is_rejected(self):
        self.assertFalse(self.agent.consolidation._is_specific_open_loop("论文那边还没说清"))
        self.assertTrue(self.agent.consolidation._is_specific_open_loop("你准备继续跑论文的检索实验"))

    def test_memory_meta_conversation_is_rejected(self):
        candidate = self.agent.consolidation._validate_candidate(
            {
                "kind": "user_reported_episode",
                "content": "用户以为以前提过林夏，但实际没有记录。",
                "summary": "以前提过但没有记录",
                "evidence_excerpt": "我以前肯定跟你提过",
            },
            "用户：我以前肯定跟你提过",
        )
        self.assertIsNone(candidate)
