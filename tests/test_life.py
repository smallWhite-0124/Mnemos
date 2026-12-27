from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from mnemos.config import load_config
from mnemos.experience import ExperienceRecorder, play_2048_experience
from mnemos.factory import create_runtime


class LifeSimulationTests(unittest.TestCase):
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

    @staticmethod
    def _event_time() -> float:
        base = datetime.now().replace(hour=15, minute=0, second=0, microsecond=0).timestamp()
        bucket = int(base // 1800)
        while bucket % 5 not in (0, 2):
            bucket += 1
        return bucket * 1800.0

    def test_idle_time_creates_a_digital_life_event(self):
        now = self._event_time()
        state = self.agent.states.get_character()
        state.last_user_contact = now - 3600
        event = self.agent.life.tick(
            now=now,
            state=state,
            world={"category": "code", "app_label": "VS Code"},
        )
        self.assertIsNotNone(event)
        self.assertTrue(event["content"])
        pending = self.agent.life.pending_event(now=now)
        self.assertEqual(event["id"], pending["id"])
        inner = self.agent.inner_state.get()
        self.assertEqual(pending["content"][:120], inner.preoccupation)
        self.assertIn("自己待着", inner.emotional_residue)

    def test_life_event_can_drive_proactive_share_and_is_marked_seen(self):
        now = self._event_time()
        state = self.agent.states.get_character()
        state.last_user_contact = now - 3600
        self.agent.states.save_character(state)
        event = self.agent.life.tick(
            now=now,
            state=state,
            world={"category": "code", "app_label": "VS Code"},
        )
        self.assertIsNotNone(event)
        events = self.agent.presence_tick(now, world={"category": "code", "app_label": "VS Code"})
        proactive = [item for item in events if item["type"] == "proactive"]
        self.assertTrue(proactive)
        self.assertEqual("life", proactive[0]["reason"])
        self.assertTrue(proactive[0]["text"])
        self.assertIsNone(self.agent.life.pending_event(now=now + 1))

    def test_2048_experience_contains_causal_moments(self):
        recorder = ExperienceRecorder(self.agent.db)
        result = play_2048_experience(recorder, now=self._event_time())
        self.assertGreater(len(result["moments"]), 1)
        self.assertTrue(result["narrative"])
        self.assertTrue(result["event_content"])
        kinds = {item["kind"] for item in result["moments"]}
        self.assertIn("milestone", kinds)
        self.assertIn("outcome", result["subjective_frame"])

    def test_2048_has_multiple_concrete_share_variants(self):
        recorder = ExperienceRecorder(self.agent.db)
        result = play_2048_experience(recorder, now=self._event_time())
        self.assertGreaterEqual(len(result["share_candidates"]), 3)
        self.assertGreater(len(set(result["share_candidates"])), 1)

    def test_repeated_share_template_is_replaced(self):
        with self.agent.db.lock:
            self.agent.db.connection.execute(
                """INSERT INTO life_events(id, ts, activity, content, salience, shared)
                   VALUES ('old', ?, '2048', '完全相同的分享句', 0.5, 1)""",
                (datetime.now().timestamp(),),
            )
            self.agent.db.connection.commit()
        selected = self.agent.life._pick_unseen_share(
            {
                "share_hint": "完全相同的分享句",
                "event_content": "完全相同的分享句",
                "share_candidates": ["完全相同的分享句", "另一个真实细节"],
            }
        )
        self.assertEqual("另一个真实细节", selected)

    def test_life_tick_can_turn_a_game_session_into_a_rich_event(self):
        base = datetime.now().replace(hour=15, minute=0, second=0, microsecond=0).timestamp()
        bucket = int(base // 1800)
        while bucket % 23 != 5:
            bucket += 1
        now = bucket * 1800.0
        state = self.agent.states.get_character()
        state.last_user_contact = now - 3600
        self.agent.states.save_character(state)
        event = self.agent.life.tick(
            now=now,
            state=state,
            world={"category": "code", "app_label": "VS Code"},
        )
        self.assertIsNotNone(event)
        metadata = event.get("metadata")
        self.assertTrue(metadata)
        import json

        parsed = json.loads(metadata)
        self.assertEqual("2048", parsed.get("game"))
        self.assertTrue(parsed.get("experience_id"))
        self.assertIn("我", event["content"])
        experience = self.agent.life.experience.get(parsed["experience_id"])
        self.assertIsNotNone(experience)
        self.assertTrue(experience["narrative"])
        self.assertTrue(experience["subjective_frame"].get("reaction"))
        self.assertTrue(any(item["kind"] == "self_memory" and "2048" in item["summary"] for item in self.agent.list_memories()))

    def test_urgent_browsing_result_is_shared_even_when_user_is_active(self):
        now = self._event_time()
        with self.agent.db.lock:
            self.agent.db.connection.execute(
                """INSERT INTO life_events(id, ts, activity, content, salience, shared, metadata)
                   VALUES ('urgent', ?, '浏览 Nature News', '我刚看到一条关于记忆研究的新消息。', 0.7, 0, ?)""",
                (now, '{"source":"web_browse","urgent":true,"activity":"浏览 Nature News"}'),
            )
            self.agent.db.connection.commit()
        state = self.agent.states.get_character()
        state.last_user_contact = now
        state.attention = "user"
        state.activity = "attending"
        self.agent.states.save_character(state)
        events = self.agent.presence_tick(now)
        proactive = [item for item in events if item["type"] == "proactive"]
        self.assertTrue(proactive)
        self.assertTrue(proactive[0]["text"])
        self.assertTrue(proactive[0]["meta"])

    def test_recent_interaction_does_not_grow_life_events(self):
        now = self._event_time()
        state = self.agent.states.get_character()
        state.last_user_contact = now - 60
        event = self.agent.life.tick(
            now=now,
            state=state,
            world={"category": "code", "app_label": "VS Code"},
        )
        self.assertIsNone(event)
        self.assertIsNone(self.agent.life.pending_event(now=now))


if __name__ == "__main__":
    unittest.main()
