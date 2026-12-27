from __future__ import annotations

import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from mnemos.content import ContentBrowser, SourceSpec, _clean_html, _first_sentence, _rss_child_text
from mnemos.config import load_config
from mnemos.factory import create_runtime


class ContentBrowserTests(unittest.TestCase):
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

    def tearDown(self):
        self.bundle.close()
        self.tmp.cleanup()

    def test_source_registry_contains_curated_sources(self):
        status = self.agent.life.content_browser.source_status()
        ids = {item["id"] for item in status}
        self.assertIn("wikimedia", ids)
        self.assertIn("arxiv", ids)
        self.assertIn("lichess", ids)
        self.assertGreaterEqual(len(ids), 15)

    def test_clean_html_and_sentence_extraction(self):
        self.assertEqual("hello world", _clean_html("<p>hello <b>world</b></p>"))
        self.assertEqual("这是第一句。", _first_sentence("这是第一句。后面还有内容。"))

    def test_namespaced_rss_child_text(self):
        import xml.etree.ElementTree as ET

        node = ET.fromstring(
            '<item xmlns="http://purl.org/rss/1.0/"><title>News</title><link>https://example.test/a</link></item>'
        )
        self.assertEqual("News", _rss_child_text(node, "title"))
        self.assertEqual("https://example.test/a", _rss_child_text(node, "link"))

    def test_focus_preferences_prevent_chess_from_stealing_news(self):
        news = self.agent.life.content_browser._source_preferences("看看新闻")
        games = self.agent.life.content_browser._source_preferences("玩棋类游戏")
        self.assertGreater(news.get("nature", 0), news.get("lichess", 0))
        self.assertGreater(games.get("lichess", 0), games.get("nature", 0))

    def test_browse_creates_experience_memory_and_life_event(self):
        source = SourceSpec(
            "fixture",
            "Fixture Science",
            "science",
            "api",
            "https://example.test/",
            lambda limit: [{
                "title": "深海里的发光生物",
                "url": "https://example.test/deep-sea",
                "summary": "研究者发现一种生活在完全无光区域的发光生物。",
                "body": "研究者发现一种生活在完全无光区域的发光生物。",
                "published_at": None,
            }],
        )
        browser = ContentBrowser(self.agent.db, self.agent.store, self.agent.life.experience)
        with patch("mnemos.content.SOURCES", [source]):
            result = browser.browse_once("深海 生物 记忆")
        self.assertIsNotNone(result)
        self.assertIn("深海里的发光生物", result["share_hint"])
        self.assertTrue(result["experience"]["moments"])
        self.assertTrue(any("深海里的发光生物" in item["summary"] for item in self.agent.list_memories()))

        self.agent.life._store_browse_result(result, now=time.time())
        pending = self.agent.life.pending_event()
        self.assertIsNotNone(pending)
        self.assertEqual("浏览 Fixture Science", pending["activity"])

    def test_content_life_is_opt_in(self):
        self.assertFalse(self.agent.bootstrap()["settings"]["content_life_enabled"])
        result = self.agent.update_settings({"content_life_enabled": True})
        self.assertTrue(result["ok"])
        self.assertTrue(self.agent.bootstrap()["settings"]["content_life_enabled"])


if __name__ == "__main__":
    unittest.main()
