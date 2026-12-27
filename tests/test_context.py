from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from mnemos.context import ContextCompiler
from mnemos.memory import sanitize_memory_text


class ContextTimeTests(unittest.TestCase):
    def test_time_context_contains_date_weekday_clock_and_idle_time(self):
        now = datetime(2026, 10, 25, 14, 47, tzinfo=timezone(timedelta(hours=8)))
        text = ContextCompiler.format_time_context(now, idle_seconds=7200)
        self.assertIn("2026年10月25日 星期日 14:47", text)
        self.assertIn("UTC+08:00", text)
        self.assertIn("约 2.0 小时", text)

    def test_world_context_reports_only_categories_and_idle_time(self):
        text = ContextCompiler.format_world_context(
            {
                "category": "code",
                "idle_seconds": 125,
                "fullscreen": False,
                "sensitive": False,
                "app_name": "private.exe",
                "title": "secret.txt",
            }
        )
        self.assertIn("前台应用：开发工具/代码编辑器", text)
        self.assertIn("约 2 分钟", text)
        self.assertNotIn("private.exe", text)
        self.assertNotIn("secret.txt", text)

    def test_world_context_uses_readable_app_label(self):
        text = ContextCompiler.format_world_context(
            {
                "category": "short_video",
                "app_label": "抖音",
                "idle_seconds": 10,
                "fullscreen": False,
                "sensitive": False,
            }
        )
        self.assertIn("前台应用：抖音", text)
        self.assertIn("短视频/视频应用", text)

    def test_sensitive_world_context_does_not_guess(self):
        text = ContextCompiler.format_world_context(
            {"category": "sensitive", "sensitive": True, "idle_seconds": 3}
        )
        self.assertIn("隐私过滤", text)
        self.assertNotIn("浏览器", text)

    def test_retrieval_failure_is_removed_from_profile_snapshot(self):
        text = sanitize_memory_text(
            "称呼：阿岚。当前项目：星图建模。"
            "最近共同经历：阿岚 提到林夏，以为之前讲过，角色确认没有这段记录。"
        )
        self.assertIn("称呼：阿岚", text)
        self.assertIn("星图建模", text)
        self.assertNotIn("没有记录", text)
        self.assertNotIn("林夏", text)

    def test_assistant_metadata_is_removed_from_old_context(self):
        text = ContextCompiler.sanitize_assistant_text(
            "我在这里。[[emotion=happy;motion=nod;intensity=0.5;gaze=user]]"
        )
        self.assertEqual("我在这里。", text)


if __name__ == "__main__":
    unittest.main()