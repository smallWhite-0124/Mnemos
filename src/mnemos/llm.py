from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any, Iterator

from .canon import CharacterCanon
from .config import Config
from .retrieval import RetrievalResult


DEFAULT_META = "[[emotion=neutral;motion=idle;intensity=0.35;gaze=user]]"


@dataclass(slots=True)
class LLMContext:
    user_text: str
    retrieval: RetrievalResult
    user_name: str
    canon: CharacterCanon


class LLMClient:
    name = "base"

    def stream(self, messages: list[dict[str, str]], context: LLMContext) -> Iterator[str]:
        raise NotImplementedError

    def complete(
        self,
        messages: list[dict[str, str]],
        *,
        max_tokens: int = 1200,
        temperature: float = 0.2,
        json_mode: bool = False,
    ) -> str:
        raise NotImplementedError

    def plan_tools(
        self,
        messages: list[dict[str, str]],
        tools: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        return []


class MockLLM(LLMClient):
    name = "mock"

    def _meta(self, emotion: str, motion: str, intensity: float = 0.45) -> str:
        return f"[[emotion={emotion};motion={motion};intensity={intensity};gaze=user]]\n"

    @staticmethod
    def _reported_display(content: str) -> str:
        return re.sub(r"^用户告诉过 Mnemos[：:]\s*", "", content).strip()

    def _reply(self, context: LLMContext) -> tuple[str, str, str, float]:
        text = context.user_text.strip()
        retrieved = context.retrieval.memories
        lowered = text.lower()

        if context.retrieval.explicit:
            if retrieved:
                item = retrieved[0]
                perspective = item.get("perspective")
                content = str(item.get("content", "")).strip()
                if perspective == "user_reported":
                    content = self._reported_display(content)
                    return "curious", "nod", f"你这么一说我想起来了。你以前跟我说过：{content}", 0.55
                if perspective == "character_experienced":
                    return "happy", "nod", f"嗯，我记得。{content}", 0.55
                return "curious", "nod", f"记得。{content}", 0.55
            if context.retrieval.cold_evidence:
                snippet = str(context.retrieval.cold_evidence[0].get("content", "")).strip()
                if len(snippet) > 120:
                    snippet = snippet[:119] + "…"
                return "curious", "tilt", f"我找到一点片段。你之前说过：“{snippet}”。是这件事吗？", 0.5
            return "concerned", "look_away", "这段我这边确实没检索到，不是故意装傻。你再给我一点线索？", 0.35

        if any(word in text for word in ("你是真人吗", "是不是真人", "你有意识吗", "你是AI吗", "你是ai吗")):
            return "neutral", "look_away", "不是。我没有人类的身体。不过我记得我们聊过什么，也会在意今天是不是把你惹烦了。", 0.35
        if "你是谁" in text or "介绍一下你" in text:
            return "curious", "tilt", "我是 Mnemos。住在这里，顺便记住一些你不想每次都重讲的事。", 0.45
        if any(word in text for word in ("好累", "累死", "困了", "撑不住", "烦死了")):
            return "concerned", "shrink", "那先别管效率了。想聊两句，还是我安静待着？", 0.45
        if any(word in text for word in ("你好", "在吗", "早上好", "晚上好")):
            name = context.user_name or "你"
            return "happy", "wave", f"在。{name}，今天想随便聊两句，还是安静待着？", 0.5
        if "记住" in text:
            return "curious", "nod", "好，我记下了。下次你提起来，我会认真找。", 0.45
        if any(word in text for word in ("谢谢", "喜欢你", "可爱", "真棒")):
            return "embarrassed", "look_away", "……我听见了。别一直盯着我看。", 0.5
        if any(word in text for word in ("安静", "别说话", "闭嘴")):
            return "neutral", "shrink", "好。我安静一点。你需要我时再叫我。", 0.3
        if "你记得" in text or "记得吗" in text:
            return "curious", "tilt", "我有点印象，但还不敢乱认。你再多提示我一点？", 0.4

        pool = [
            ("neutral", "tilt", "我在听。你想让我陪你把它理清，还是只是想说出来？"),
            ("curious", "nod", "嗯，我记下了。你想从哪一段说起？"),
            ("neutral", "idle", "好。那我们慢一点，不用一下说完。"),
            ("curious", "tilt", "这句话我得多想一下。你最在意的是哪一部分？"),
        ]
        digest = hashlib.sha1((context.user_text + context.user_name).encode("utf-8")).digest()
        emotion, motion, reply = pool[digest[0] % len(pool)]
        return emotion, motion, reply, 0.42

    def stream(self, messages: list[dict[str, str]], context: LLMContext) -> Iterator[str]:
        emotion, motion, reply, intensity = self._reply(context)
        yield self._meta(emotion, motion, intensity)
        # Small chunks make the real streaming path and the mock path behave alike.
        for index in range(0, len(reply), 4):
            yield reply[index : index + 4]

    def complete(self, messages, *, max_tokens=1200, temperature=0.2, json_mode=False) -> str:
        return "{}"


class DeepSeekLLM(LLMClient):
    name = "deepseek"

    def __init__(self, config: Config):
        if not config.api_key:
            raise RuntimeError("DeepSeek API key is not configured")
        from openai import OpenAI

        self.config = config
        self.client = OpenAI(
            api_key=config.api_key,
            base_url=config.llm_base_url,
            timeout=config.llm_timeout,
        )

    def stream(self, messages: list[dict[str, str]], context: LLMContext) -> Iterator[str]:
        response = self.client.chat.completions.create(
            model=self.config.llm_model,
            messages=messages,
            temperature=self.config.llm_temperature,
            max_tokens=self.config.llm_max_tokens,
            stream=True,
        )
        for chunk in response:
            if not chunk.choices:
                continue
            delta = chunk.choices[0].delta
            content = getattr(delta, "content", None)
            if content:
                yield content

    def plan_tools(self, messages, tools):
        try:
            response = self.client.chat.completions.create(
                model=self.config.llm_model,
                messages=messages,
                tools=tools,
                tool_choice="auto",
                temperature=0.0,
                max_tokens=320,
                stream=False,
            )
        except Exception:
            return []
        message = response.choices[0].message if response.choices else None
        if not message:
            return []
        calls: list[dict[str, Any]] = []
        for call in getattr(message, "tool_calls", None) or []:
            function = getattr(call, "function", None)
            if not function:
                continue
            raw_arguments = getattr(function, "arguments", "{}") or "{}"
            try:
                arguments = json.loads(raw_arguments)
            except (TypeError, json.JSONDecodeError):
                arguments = {}
            calls.append(
                {
                    "id": str(getattr(call, "id", "")),
                    "name": str(getattr(function, "name", "")),
                    "arguments": arguments if isinstance(arguments, dict) else {},
                }
            )
        return calls

    def complete(self, messages, *, max_tokens=1200, temperature=0.2, json_mode=False) -> str:
        kwargs = {
            "model": self.config.llm_model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}
        try:
            response = self.client.chat.completions.create(**kwargs)
        except Exception:
            if "response_format" not in kwargs:
                raise
            kwargs.pop("response_format", None)
            response = self.client.chat.completions.create(**kwargs)
        content = response.choices[0].message.content if response.choices else None
        return str(content or "")


def make_llm(config: Config) -> LLMClient:
    if config.effective_llm_mode == "deepseek":
        try:
            return DeepSeekLLM(config)
        except Exception:
            return MockLLM()
    return MockLLM()


def meta_event_from_line(line: str) -> dict[str, Any]:
    match = re.search(r"\[\[(.*?)\]\]", line)
    if not match:
        return {
            "emotion": "neutral",
            "motion": "idle",
            "intensity": 0.4,
            "gaze": "user",
        }
    data: dict[str, Any] = {}
    for part in match.group(1).split(";"):
        if "=" not in part:
            continue
        key, value = part.split("=", 1)
        data[key.strip()] = value.strip()
    try:
        intensity = max(0.0, min(1.0, float(data.get("intensity", 0.4))))
    except (TypeError, ValueError):
        intensity = 0.4
    allowed_emotions = {"neutral", "happy", "curious", "concerned", "embarrassed", "bored", "sleepy"}
    allowed_motions = {"idle", "tilt", "nod", "wave", "shrink", "look_away"}
    allowed_gazes = {"user", "away", "down"}
    emotion = str(data.get("emotion", "neutral"))
    motion = str(data.get("motion", "idle"))
    gaze = str(data.get("gaze", "user"))
    return {
        "emotion": emotion if emotion in allowed_emotions else "neutral",
        "motion": motion if motion in allowed_motions else "idle",
        "intensity": intensity,
        "gaze": gaze if gaze in allowed_gazes else "user",
    }