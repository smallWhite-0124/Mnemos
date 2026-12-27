from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .config import Config
from .memory import MemoryStore


EXPLICIT_RECALL_PATTERN = re.compile(
    r"(你还记得|还记得|你记得|记不记得|记得吗|记得什么|记得哪些|"
    r"忘了|忘记|不记得|有印象|上次|那次|我说过|我跟你说过|提过|说过|聊过|"
    r"告诉过我|提醒我一下|想起来|之前跟你|以前跟你|我跟你讲|"
    r"是谁|是什么人|有谁|哪些人|关于我的事|了解我|你(?:还)?知道.{0,12}[吗么])"
)


INVENTORY_PATTERN = re.compile(
    r"(记得什么|记得哪些|记得关于我|关于我的事|你了解我|你记得我|"
    r"你印象里的我|我是什么样的人|和我有关系的人|我身边.*谁|我是谁)"
)

RELATIONSHIP_PATTERN = re.compile(r"(关系|初恋|感情|朋友|家人|亲人|身边|认识|有谁|哪些人)")


def is_explicit_recall(text: str) -> bool:
    return bool(EXPLICIT_RECALL_PATTERN.search(text or ""))


def is_memory_inventory_question(text: str) -> bool:
    return bool(INVENTORY_PATTERN.search(text or ""))


def strip_recall_phrases(text: str) -> str:
    result = text.strip()
    for phrase in (
        "你还记得",
        "还记得",
        "你记得",
        "记不记得",
        "记得吗",
        "记得什么",
        "记得哪些",
        "忘了",
        "忘记",
        "不记得",
        "有印象",
        "上次",
        "之前",
        "那次",
        "我说过",
        "我跟你说过",
        "提过",
        "说过",
        "聊过",
        "告诉过我",
        "提醒我一下",
        "我跟你讲",
        "是谁",
        "是什么人",
        "有谁",
        "哪些人",
        "关于我的事",
        "了解我",
    ):
        result = result.replace(phrase, " ")
    result = re.sub(r"[？?！!。.\s]+", " ", result).strip()
    return result or text.strip()


@dataclass(slots=True)
class RetrievalResult:
    query: str
    explicit: bool
    memories: list[dict[str, Any]] = field(default_factory=list)
    cold_evidence: list[dict[str, Any]] = field(default_factory=list)
    open_loops: list[dict[str, Any]] = field(default_factory=list)
    recall_state: str = "none"

    @property
    def memory_ids(self) -> list[str]:
        return [str(item["id"]) for item in self.memories]

    def to_audit(self) -> dict[str, Any]:
        return {
            "query": self.query,
            "explicit": self.explicit,
            "recall_state": self.recall_state,
            "memory_ids": self.memory_ids,
            "memory_summaries": [str(item.get("summary", "")) for item in self.memories],
            "cold_turn_ids": [str(item.get("id", "")) for item in self.cold_evidence],
            "open_loop_ids": [str(item.get("id", "")) for item in self.open_loops],
        }


class RetrievalService:
    def __init__(self, config: Config, store: MemoryStore):
        self.config = config
        self.store = store

    def retrieve(self, text: str, explicit: bool | None = None) -> RetrievalResult:
        explicit = is_explicit_recall(text) if explicit is None else explicit
        limit = self.config.explicit_top_k if explicit else self.config.ambient_top_k
        query = strip_recall_phrases(text) if explicit else text
        memories = self.store.search_memories(
            query or text,
            limit=limit,
            explicit=explicit,
            include_archived=explicit,
        )

        inventory = explicit and is_memory_inventory_question(text)
        if inventory:
            # The user explicitly asked what she remembers about them, so this
            # is a direct cue for the full private inventory. The character can
            # still decide which sensitive detail is appropriate to mention.
            highlights = self.store.highlight_memories(
                limit=limit,
                include_sensitive=True,
            )
            merged: list[dict[str, Any]] = []
            seen: set[str] = set()
            for item in [*highlights, *memories]:
                memory_id = str(item.get("id", ""))
                if memory_id and memory_id not in seen:
                    seen.add(memory_id)
                    merged.append(item)
            memories = merged
        elif memories:
            related = self.store.related_memories(
                [str(item.get("id")) for item in memories[:6]],
                limit=min(4, max(0, limit - len(memories))),
                explicit=explicit,
            )
            seen_ids = {str(item.get("id")) for item in memories}
            memories.extend(item for item in related if str(item.get("id")) not in seen_ids)

        if not explicit:
            memories = [
                item
                for item in memories
                if item.get("mention_policy") in ("free", "contextual")
            ]
        memories = memories[:limit]
        direct_support = self._has_direct_support(query or text, memories)
        if inventory:
            recall_state = "inventory"
        elif explicit and memories and direct_support:
            recall_state = "clear"
        elif explicit and memories:
            recall_state = "fuzzy"
        elif explicit:
            recall_state = "unresolved"
        elif memories:
            recall_state = "ambient"
        else:
            recall_state = "none"
        for item in memories:
            if item.get("activated_by") == "association":
                continue
            score = float(item.get("_score", 0.0) or 0.0)
            item["activation"] = round(min(1.0, max(0.15, score / 1.6)), 2)
            item["activated_by"] = recall_state

        open_loops: list[dict] = []
        if explicit:
            open_loops = self.store.list_open_loops()[:5]
        else:
            terms = self.store.search_terms(query or text, min_len=2, max_terms=12)
            for loop in self.store.list_open_loops()[:8]:
                if any(term in loop["content"] for term in terms):
                    open_loops.append(loop)

        cold = self.store.search_cold_evidence(query or text, limit=self.config.cold_top_k) if explicit else []
        return RetrievalResult(
            query=query or text,
            explicit=explicit,
            memories=memories,
            cold_evidence=cold,
            open_loops=open_loops,
            recall_state=recall_state,
        )

    def _has_direct_support(self, query: str, memories: list[dict[str, Any]]) -> bool:
        if not memories:
            return False
        terms = self.store.search_terms(query, min_len=2, max_terms=24)
        specific = [
            term
            for term in terms
            if len(term) >= 2 and term not in {"什么", "怎么", "以前", "之前"}
        ]
        if not specific:
            return False
        for item in memories[:5]:
            haystack = " ".join(
                [
                    str(item.get("summary", "")),
                    str(item.get("content", "")),
                    " ".join(str(entity) for entity in item.get("entities") or []),
                ]
            )
            if any(term in haystack for term in specific):
                return True
        return False
