from __future__ import annotations

import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path

from mnemos.config import load_config
from mnemos.factory import create_runtime


class MemoryLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        config = replace(
            load_config(),
            data_dir=Path(self.tmp.name),
            llm_mode="mock",
            embedding_enabled=False,
        )
        self.bundle = create_runtime(config)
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

    def _set_age(self, memory_id: str, now: float, days: int):
        with self.agent.db.lock:
            self.agent.db.connection.execute(
                "UPDATE memories SET last_decayed=?, created_at=? WHERE id=?",
                (now - days * 86400, now - days * 86400, memory_id),
            )
            self.agent.db.connection.commit()

    def test_low_value_memory_archives_and_high_value_keeps_floor(self):
        now = time.time()
        low_id = self.agent.store.add_memory(
            subject="user",
            kind="shared_episode",
            content="用户提到过一家普通的便利店。",
            accessibility=0.3,
            salience=0.2,
            durability_floor=0.05,
            perspective="shared_experienced",
            emotional_owner="shared",
        )
        high_id = self.agent.store.add_memory(
            subject="user",
            kind="user_reported_episode",
            content="用户小时候最喜欢去海边，这件事对他很重要。",
            accessibility=0.9,
            salience=0.9,
            durability_floor=0.85,
            perspective="user_reported",
            emotional_owner="user",
            mention_policy="cue_only",
        )
        self._set_age(low_id, now, 100)
        self._set_age(high_id, now, 365)
        result = self.agent.lifecycle.run(now=now)
        self.assertGreaterEqual(result["archived"], 1)
        low = self.agent.store.get_memory(low_id)
        high = self.agent.store.get_memory(high_id)
        self.assertEqual("archived", low["status"])
        self.assertEqual("active", high["status"])
        self.assertGreaterEqual(high["accessibility"], 0.85)

    def test_expired_cold_evidence_is_removed(self):
        self.agent.store.add_turn("s1", "user", "一段很旧的对话")
        with self.agent.db.lock:
            self.agent.db.connection.execute(
                "UPDATE dialog_turns SET retention_until=?", (time.time() - 10,)
            )
            self.agent.db.connection.commit()
        result = self.agent.lifecycle.run(now=time.time())
        self.assertEqual(1, result["expired_turns"])
        self.assertEqual([], self.agent.store.recent_turns())