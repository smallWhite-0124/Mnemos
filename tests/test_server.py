from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.request
from dataclasses import replace
from pathlib import Path

from mnemos.config import load_config
from mnemos.factory import create_runtime
from mnemos.server import create_server


class ServerSmokeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = replace(load_config(), data_dir=Path(self.tmp.name), embedding_enabled=False, llm_mode="mock")
        self.bundle = create_runtime(self.config)
        self.server = create_server(self.config, self.bundle, port=0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        host, port = self.server.server_address[:2]
        self.base = f"http://{host}:{port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        self.tmp.cleanup()

    def _json(self, path: str, payload: dict | None = None):
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            self.base + path,
            data=data,
            headers={"Content-Type": "application/json"},
            method="GET" if payload is None else "POST",
        )
        with urllib.request.urlopen(request, timeout=10) as response:
            return json.loads(response.read().decode("utf-8"))

    def test_bootstrap_and_chat_stream(self):
        boot = self._json("/api/bootstrap")
        self.assertTrue(boot["ok"])
        self.assertTrue(boot["needs_onboarding"])
        self.assertEqual("live2d", boot["avatar"]["mode"])
        self.assertTrue(boot["avatar"]["model_url"].endswith(".model3.json"))

        onboard = self._json(
            "/api/onboarding",
            {
                "name": "林",
                "tone": "balanced",
                "proactive_level": "balanced",
                "perception_enabled": False,
            },
        )
        self.assertTrue(onboard["ok"])

        request = urllib.request.Request(
            self.base + "/api/chat",
            data=json.dumps({"text": "你好"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=10) as response:
            lines = [json.loads(line) for line in response.read().decode("utf-8").splitlines() if line.strip()]
        self.assertTrue(any(item["type"] == "meta" for item in lines))
        self.assertTrue(any(item["type"] == "chunk" for item in lines))
        self.assertTrue(any(item["type"] == "done" for item in lines))