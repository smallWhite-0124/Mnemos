from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from mnemos.config import load_config
from mnemos.factory import create_runtime


class PresenceTests(unittest.TestCase):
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

    def _prepare_idle_open_loop(self, base: float) -> str:
        loop_id = self.agent.store.create_open_loop("继续整理论文第 3 节")
        self.assertIsNotNone(loop_id)
        with self.agent.db.lock:
            self.agent.db.connection.execute(
                "UPDATE open_loops SET created_at=? WHERE id=?", (base - 700, loop_id)
            )
            self.agent.db.connection.execute(
                "UPDATE agent_state SET last_user_contact=?, attention='self', activity='idle' WHERE id=1",
                (base - 700,),
            )
            self.agent.db.connection.commit()
        return str(loop_id)

    def test_open_loop_can_proactively_trigger_once(self):
        base = datetime.now().replace(hour=15, minute=0, second=0, microsecond=0).timestamp()
        self._prepare_idle_open_loop(base)
        events = self.agent.presence_tick(base)
        proactive = [event for event in events if event["type"] == "proactive"]
        self.assertEqual(1, len(proactive))
        self.assertEqual("open_loop", proactive[0]["reason"])
        self.assertIn("论文第 3 节", proactive[0]["text"])
        self.assertNotIn("你上次说", proactive[0]["text"])
        self.assertNotIn("还没聊完", proactive[0]["text"])
        self.assertNotIn("要接着聊吗", proactive[0]["text"])

        again = self.agent.presence_tick(base + 120)
        self.assertFalse(any(event["type"] == "proactive" for event in again))

    def test_open_loop_is_followed_by_contextual_opener(self):
        base = datetime.now().replace(hour=15, minute=0, second=0, microsecond=0).timestamp()
        self._prepare_idle_open_loop(base)
        first = self.agent.presence_tick(base)
        first_proactive = [event for event in first if event["type"] == "proactive"][0]
        self.assertEqual("open_loop", first_proactive["reason"])
        with self.agent.db.lock:
            self.agent.db.connection.execute(
                "UPDATE proactive_events SET ts=? WHERE id=?",
                (base, first_proactive["event_id"]),
            )
            self.agent.db.connection.commit()

        second = self.agent.presence_tick(base + 3601)
        second_proactive = [event for event in second if event["type"] == "proactive"]
        self.assertEqual(1, len(second_proactive))
        self.assertIn(second_proactive[0]["reason"], {"contextual", "life"})

    def test_fullscreen_game_does_not_suppress_proactive(self):
        base = datetime.now().replace(hour=15, minute=0, second=0, microsecond=0).timestamp()
        self._prepare_idle_open_loop(base)
        self.agent.update_settings({"perception_enabled": True})
        events = self.agent.presence_tick(
            base,
            world={"fullscreen": True, "category": "gaming", "sensitive": False},
        )
        self.assertTrue(any(event["type"] == "proactive" for event in events))

    def test_short_video_does_not_suppress_proactive(self):
        base = datetime.now().replace(hour=15, minute=0, second=0, microsecond=0).timestamp()
        self._prepare_idle_open_loop(base)
        self.agent.update_settings({"perception_enabled": True})
        events = self.agent.presence_tick(
            base,
            world={"fullscreen": False, "category": "short_video", "sensitive": False},
        )
        self.assertTrue(any(event["type"] == "proactive" for event in events))

    def test_meeting_does_not_suppress_proactive(self):
        base = datetime.now().replace(hour=15, minute=0, second=0, microsecond=0).timestamp()
        self._prepare_idle_open_loop(base)
        self.agent.update_settings({"perception_enabled": True})
        events = self.agent.presence_tick(
            base,
            world={"fullscreen": False, "category": "meeting", "sensitive": False},
        )
        self.assertTrue(any(event["type"] == "proactive" for event in events))

    def test_media_does_not_suppress_proactive(self):
        base = datetime.now().replace(hour=15, minute=0, second=0, microsecond=0).timestamp()
        self._prepare_idle_open_loop(base)
        self.agent.update_settings({"perception_enabled": True})
        events = self.agent.presence_tick(
            base,
            world={"fullscreen": False, "category": "media", "sensitive": False},
        )
        self.assertTrue(any(event["type"] == "proactive" for event in events))

    def test_generated_proactive_text_bypasses_template(self):
        base = datetime.now().replace(hour=15, minute=0, second=0, microsecond=0).timestamp()
        self._prepare_idle_open_loop(base)

        class ProactiveLLM:
            name = "deepseek"

            def complete(self, messages, **kwargs):
                return "论文那儿我还在想，不过你先忙。"

        self.agent.proactive.llm = ProactiveLLM()
        events = self.agent.presence_tick(base)
        proactive = [event for event in events if event["type"] == "proactive"]
        self.assertEqual(1, len(proactive))
        self.assertEqual("论文那儿我还在想，不过你先忙。", proactive[0]["text"])

    def test_failed_deepseek_generation_stays_silent_without_retry_spam(self):
        base = datetime.now().replace(hour=15, minute=0, second=0, microsecond=0).timestamp()
        self._prepare_idle_open_loop(base)

        class FailingLLM:
            name = "deepseek"
            calls = 0

            def complete(self, messages, **kwargs):
                self.calls += 1
                raise RuntimeError("offline")

        fake = FailingLLM()
        self.agent.proactive.llm = fake
        first = self.agent.presence_tick(base)
        second = self.agent.presence_tick(base + 120)
        self.assertFalse(any(event["type"] == "proactive" for event in first))
        self.assertFalse(any(event["type"] == "proactive" for event in second))
        self.assertEqual(1, fake.calls)

    def test_proactive_can_end_without_a_question(self):
        from mnemos.cognition import InnerState

        base = datetime.now().replace(hour=15, minute=0, second=0, microsecond=0).timestamp()
        inner = InnerState(
            preoccupation="刚才那句话还没完全放下",
            unspoken_thought="我还想再想一下",
            emotional_residue="有点在意",
        )
        text, meta, kind = self.agent.proactive.compose(
            state=self.agent.states.get_character(),
            relationship=self.agent.states.get_relationship(),
            world={"category": "code", "app_label": "VS Code"},
            now=base,
            loop=None,
            inner=inner,
            allow_llm=False,
        )
        self.assertNotIn("？", text)
        self.assertNotIn("?", text)
        self.assertEqual("contextual", kind)

    def test_sensitive_context_suppresses_proactive(self):
        base = datetime.now().replace(hour=15, minute=0, second=0, microsecond=0).timestamp()
        self._prepare_idle_open_loop(base)
        self.agent.update_settings({"perception_enabled": True})
        events = self.agent.presence_tick(
            base,
            world={"fullscreen": False, "category": "sensitive", "sensitive": True},
        )
        self.assertFalse(any(event["type"] == "proactive" for event in events))

    def test_quiet_mode_suppresses_proactive(self):
        base = datetime.now().replace(hour=15, minute=0, second=0, microsecond=0).timestamp()
        self._prepare_idle_open_loop(base)
        self.agent.store.set_setting("proactive_level", "quiet")
        events = self.agent.presence_tick(base)
        self.assertFalse(any(event["type"] == "proactive" for event in events))

    def test_quiet_hours_cross_midnight(self):
        at_2345 = datetime.now().replace(hour=23, minute=45, second=0, microsecond=0).timestamp()
        at_noon = datetime.now().replace(hour=12, minute=0, second=0, microsecond=0).timestamp()
        self.assertTrue(self.agent._in_quiet_hours(at_2345))
        self.assertFalse(self.agent._in_quiet_hours(at_noon))