from __future__ import annotations

import asyncio
import json
import logging
import mimetypes
import queue
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from .config import Config, load_config, save_api_key
from .factory import RuntimeBundle, create_runtime
from .perception import PerceptionService
from .presence import PresenceLoop


LOGGER = logging.getLogger("mnemos.server")
WEB_ROOT = Path(__file__).resolve().parent / "web"


class MnemosHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address: tuple[str, int], bundle: RuntimeBundle):
        # TCPServer.__init__ invokes server_activate(), so these must exist first.
        self.bundle = bundle
        self.perception = PerceptionService(bundle.config)
        self.presence = PresenceLoop(bundle.agent, perception=self.perception)
        super().__init__(address, MnemosRequestHandler)

    def server_activate(self) -> None:
        super().server_activate()
        self.presence.start()

    def server_close(self) -> None:
        try:
            self.presence.stop()
            super().server_close()
        finally:
            self.bundle.close()


class MnemosRequestHandler(BaseHTTPRequestHandler):
    server: MnemosHTTPServer
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: Any) -> None:
        LOGGER.info("%s - %s", self.address_string(), fmt % args)

    @property
    def agent(self):
        return self.server.bundle.agent

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        if path == "/api/health":
            self._send_json(self.agent.health())
            return
        if path == "/api/bootstrap":
            self._send_json(self.agent.bootstrap())
            return
        if path == "/api/memories":
            self._send_json({
                "ok": True,
                "memories": self.agent.list_memories(),
                "profile_snapshot": self.agent.profile_snapshot(),
            })
            return
        if path == "/api/profile":
            self._send_json({"ok": True, "profile_snapshot": self.agent.profile_snapshot()})
            return
        if path == "/api/memories/why":
            memory_id = str((query.get("id") or [""])[0])
            why = self.agent.memory_why(memory_id)
            if why:
                self._send_json({"ok": True, **why})
            else:
                self._send_json({"ok": False, "error": "memory not found"}, HTTPStatus.NOT_FOUND)
            return
        if path == "/api/open-loops":
            self._send_json({"ok": True, "open_loops": self.agent.list_open_loops()})
            return
        if path == "/api/settings/llm":
            self._send_json(self.agent.llm_status())
            return
        if path == "/api/content/sources":
            self._send_json({"ok": True, "sources": self.agent.life.content_browser.source_status()})
            return
        if path == "/api/events":
            self._stream_events()
            return
        self._serve_static(path)

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        payload = self._read_json()
        try:
            if path == "/api/onboarding":
                self._send_json(self.agent.complete_onboarding(payload))
                return
            if path == "/api/chat":
                self._stream_chat(str(payload.get("text", "")))
                return
            if path == "/api/memories/delete":
                ok = self.agent.delete_memory(str(payload.get("id", "")))
                self._send_json({"ok": ok}, HTTPStatus.OK if ok else HTTPStatus.NOT_FOUND)
                return
            if path == "/api/memories/correct":
                result = self.agent.correct_memory(
                    str(payload.get("id", "")),
                    str(payload.get("content", "")),
                )
                self._send_json(result, HTTPStatus.OK if result.get("ok") else HTTPStatus.NOT_FOUND)
                return
            if path == "/api/consolidate":
                self._send_json({"ok": True, "result": self.agent.force_consolidate()})
                return
            if path == "/api/maintenance":
                self._send_json({"ok": True, "result": self.agent.force_maintenance()})
                return
            if path == "/api/open-loops/resolve":
                ok = self.agent.resolve_open_loop(str(payload.get("id", "")))
                self._send_json({"ok": ok}, HTTPStatus.OK if ok else HTTPStatus.NOT_FOUND)
                return
            if path == "/api/settings":
                self._send_json(self.agent.update_settings(payload))
                return
            if path == "/api/settings/api-key":
                api_key = str(payload.get("api_key", "")).strip()
                if api_key and not 20 <= len(api_key) <= 512:
                    self._send_json(
                        {"ok": False, "error": "API Key 长度不正确"},
                        HTTPStatus.BAD_REQUEST,
                    )
                    return
                save_api_key(api_key, env_name=self.agent.config.llm_api_key_env)
                status = self.agent.reload_llm()
                self._send_json({**status, "saved": True})
                return
            if path == "/api/tts":
                self._send_tts(payload)
                return
        except Exception as exc:
            LOGGER.exception("API error on %s", path)
            self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)
            return
        self._send_json({"ok": False, "error": "not found"}, HTTPStatus.NOT_FOUND)

    def _read_json(self) -> dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        try:
            value = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return {}
        return value if isinstance(value, dict) else {}

    def _send_json(self, payload: dict[str, Any], status: HTTPStatus = HTTPStatus.OK) -> None:
        encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status.value)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(encoded)

    def _send_tts(self, payload: dict[str, Any]) -> None:
        text = str(payload.get("text", "")).strip()[:800]
        if not text:
            self._send_json({"ok": False, "error": "empty text"}, HTTPStatus.BAD_REQUEST)
            return
        voice = str(payload.get("voice", "zh-CN-XiaoyiNeural"))
        if voice not in {
            "zh-CN-XiaoxiaoNeural",
            "zh-CN-XiaoyiNeural",
            "zh-CN-YunxiNeural",
            "zh-CN-YunyangNeural",
        }:
            voice = "zh-CN-XiaoyiNeural"
        rate = str(payload.get("rate", "-5%"))
        try:
            audio = asyncio.run(self._synthesize_edge_tts(text, voice, rate))
        except Exception as exc:
            LOGGER.warning("Neural TTS unavailable: %s", exc)
            self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_GATEWAY)
            return
        self.send_response(HTTPStatus.OK.value)
        self.send_header("Content-Type", "audio/mpeg")
        self.send_header("Content-Length", str(len(audio)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(audio)

    @staticmethod
    async def _synthesize_edge_tts(text: str, voice: str, rate: str) -> bytes:
        from edge_tts import Communicate

        parts: list[bytes] = []
        communicate = Communicate(text, voice=voice, rate=rate)
        async for chunk in communicate.stream():
            if chunk.get("type") == "audio" and chunk.get("data"):
                parts.append(chunk["data"])
        if not parts:
            raise RuntimeError("TTS returned no audio")
        return b"".join(parts)

    def _stream_chat(self, text: str) -> None:
        self.send_response(HTTPStatus.OK.value)
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        for event in self.agent.stream_chat(text):
            line = json.dumps(event, ensure_ascii=False).encode("utf-8") + b"\n"
            try:
                self.wfile.write(line)
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                break

    def _stream_events(self) -> None:
        subscriber = self.server.presence.subscribe()
        self.send_response(HTTPStatus.OK.value)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-store")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        try:
            while True:
                try:
                    event = subscriber.get(timeout=15)
                except queue.Empty:
                    self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
                    continue
                if event is None:
                    break
                payload = json.dumps(event, ensure_ascii=False).encode("utf-8")
                self.wfile.write(b"data: " + payload + b"\n\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        finally:
            self.server.presence.unsubscribe(subscriber)

    def _serve_static(self, path: str) -> None:
        relative = unquote(path).lstrip("/") or "index.html"
        candidate = (WEB_ROOT / relative).resolve()
        try:
            candidate.relative_to(WEB_ROOT.resolve())
        except ValueError:
            self._send_json({"ok": False, "error": "forbidden"}, HTTPStatus.FORBIDDEN)
            return
        if candidate.is_dir():
            candidate = candidate / "index.html"
        if not candidate.exists() or not candidate.is_file():
            self._send_json({"ok": False, "error": "not found"}, HTTPStatus.NOT_FOUND)
            return
        content = candidate.read_bytes()
        content_type, _ = mimetypes.guess_type(candidate.name)
        self.send_response(HTTPStatus.OK.value)
        self.send_header("Content-Type", f"{content_type or 'application/octet-stream'}; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(content)


def create_server(config: Config, bundle: RuntimeBundle | None = None, port: int | None = None) -> MnemosHTTPServer:
    bundle = bundle or create_runtime(config)
    requested_port = config.server_port if port is None else port
    try:
        return MnemosHTTPServer((config.server_host, requested_port), bundle)
    except OSError:
        return MnemosHTTPServer((config.server_host, 0), bundle)


def run_server(config: Config, open_browser: bool = False) -> None:
    logging.basicConfig(
        level=getattr(logging, config.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    server = create_server(config)
    host, port = server.server_address[:2]
    url = f"http://{host}:{port}/"
    print(f"Mnemos server: {url}")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Run the Mnemos local web server")
    parser.add_argument("--config", default=None)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    config = load_config(args.config)
    run_server(config, open_browser=not args.no_browser)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())