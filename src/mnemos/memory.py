from __future__ import annotations

import json
import re
import threading
import time
import uuid
from datetime import datetime
from typing import Any, Iterable

import numpy as np

from .db import Database
from .embedding import EmbeddingService


def now_ts() -> float:
    return time.time()


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:14]}"


def _summary(text: str, limit: int = 72) -> str:
    clean = re.sub(r"\s+", " ", text).strip()
    return clean if len(clean) <= limit else clean[: limit - 1] + "…"


def _json(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False)


def _loads(value: str | None) -> Any:
    if not value:
        return None
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return value


PERSPECTIVE_LABELS = {
    "character_experienced": "她自己的经历",
    "shared_experienced": "共同经历",
    "user_reported": "用户讲述",
}

KIND_LABELS = {
    "profile": "画像",
    "preference": "偏好",
    "boundary": "边界",
    "project": "项目",
    "routine": "习惯",
    "shared_episode": "共同经历",
    "self_memory": "角色自记忆",
    "open_loop": "未完成话题",
    "user_reported_episode": "用户讲述的经历",
    "character_anchor_episode": "她的高冲击画面",
    "relationship_note": "关系",
    "transient": "暂存",
}

POLICY_LABELS = {
    "free": "可主动提起",
    "contextual": "相关时提起",
    "cue_only": "用户提起后再说",
    "never_proactive": "永不主动提",
}

META_MEMORY_PATTERNS = (
    re.compile(r"^(?:我)?(?:以前|之前|肯定|一定|明明|确实).{0,18}(?:提过|说过|聊过|告诉过)"),
    re.compile(r"(?:以为|觉得|认为).{0,24}(?:提过|说过|记得)"),
    re.compile(r"(?:实际|其实|此前|之前).{0,18}(?:没有|没).{0,10}(?:记录|提过|说过)"),
    re.compile(r"(?:没有|没).{0,8}(?:这段|相关)?记录"),
    re.compile(r"(?:确认|发现).{0,12}(?:此前|之前).{0,10}(?:没有|没)"),
    re.compile(r"(?:吗|么|呢|是不是|会不会)[。.!！]?$"),
)


META_SUMMARY_MARKERS = (
    "没有记录",
    "没记录",
    "从未提过",
    "没提过",
    "此前没有",
    "之前没有",
    "以为之前讲过",
    "以为之前说过",
    "确认没有这段",
    "检索失败",
    "记忆系统",
    "忘了这段",
)


def is_meta_memory_content(*values: Any) -> bool:
    """Reject memories about the act of remembering rather than user facts."""
    text = " ".join(str(value or "") for value in values).strip()
    if not text:
        return False
    return any(pattern.search(text) for pattern in META_MEMORY_PATTERNS)


def sanitize_memory_text(text: str) -> str:
    """Remove sentences that describe retrieval failure rather than facts."""
    clauses = re.split(r"(?<=[。！？；\n])", str(text or "").strip())
    kept = [
        clause.strip()
        for clause in clauses
        if clause.strip() and not any(marker in clause for marker in META_SUMMARY_MARKERS)
    ]
    return "".join(kept).strip()


class MemoryStore:
    def __init__(self, db: Database, embedder: EmbeddingService | None = None):
        self.db = db
        self.embedder = embedder
        self._ensure_defaults()

    def _ensure_defaults(self) -> None:
        defaults = {
            "onboarded": "0",
            "user_name": "",
            "tone": "balanced",
            "proactive_level": "balanced",
            "perception_enabled": "0",
            "tts_enabled": "0",
            "content_life_enabled": "0",
            "last_bootstrap_at": "",
        }
        with self.db.lock:
            for key, value in defaults.items():
                self.db.connection.execute(
                    "INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)", (key, value)
                )
            self.db.connection.commit()

    def get_setting(self, key: str, default: str = "") -> str:
        with self.db.lock:
            row = self.db.connection.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return str(row["value"]) if row else default

    def set_setting(self, key: str, value: str) -> None:
        with self.db.lock:
            self.db.connection.execute(
                "INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )
            self.db.connection.commit()

    def get_settings(self) -> dict[str, str]:
        with self.db.lock:
            rows = self.db.connection.execute("SELECT key, value FROM settings").fetchall()
        return {row["key"]: row["value"] for row in rows}

    def unconsolidated_turns(self, limit: int = 40) -> list[dict]:
        with self.db.lock:
            rows = self.db.connection.execute(
                "SELECT * FROM dialog_turns WHERE consolidated=0 ORDER BY created_at ASC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]

    def mark_turns_consolidated(self, turn_ids: Iterable[str]) -> None:
        ids = [str(item) for item in turn_ids]
        if not ids:
            return
        placeholders = ",".join("?" for _ in ids)
        with self.db.lock:
            self.db.connection.execute(
                f"UPDATE dialog_turns SET consolidated=1, cold_archived_at=? WHERE id IN ({placeholders})",
                (now_ts(), *ids),
            )
            self.db.connection.commit()

    def get_active_profile_snapshot(self) -> dict | None:
        with self.db.lock:
            row = self.db.connection.execute(
                "SELECT * FROM profile_snapshots WHERE active=1 ORDER BY version DESC LIMIT 1"
            ).fetchone()
        if not row:
            return None
        item = dict(row)
        item["source_ids"] = _loads(item.get("source_ids")) or []
        return item

    def save_profile_snapshot(self, content: str, source_ids: Iterable[str]) -> str:
        content = content.strip()
        if not content:
            return ""
        snapshot_id = _new_id("profile")
        ids = list(dict.fromkeys(str(item) for item in source_ids if item))
        with self.db.lock:
            row = self.db.connection.execute(
                "SELECT COALESCE(MAX(version), 0) AS version FROM profile_snapshots"
            ).fetchone()
            version = int(row["version"] if row else 0) + 1
            self.db.connection.execute("UPDATE profile_snapshots SET active=0 WHERE active=1")
            self.db.connection.execute(
                "INSERT INTO profile_snapshots(id, version, content, source_ids, created_at, active) VALUES (?, ?, ?, ?, ?, 1)",
                (snapshot_id, version, content, json.dumps(ids, ensure_ascii=False), now_ts()),
            )
            self.db.connection.commit()
        return snapshot_id

    def fallback_profile_snapshot(self) -> str:
        items = self.profile_context(20)
        name = self.get_setting("user_name", "") or "用户"
        lines = [f"称呼：{name}"]
        grouped: dict[str, list[str]] = {}
        for item in items:
            grouped.setdefault(str(item["kind"]), []).append(str(item["content"]))
        labels = [
            ("profile", "长期画像"),
            ("preference", "沟通与偏好"),
            ("boundary", "明确边界"),
            ("project", "当前项目"),
            ("routine", "生活与工作节奏"),
        ]
        for kind, label in labels:
            values = grouped.get(kind, [])
            if values:
                lines.append(f"{label}：" + "；".join(values[:4]))
        with self.db.lock:
            relationship = self.db.connection.execute(
                "SELECT summary FROM relationship_state WHERE id=1"
            ).fetchone()
        if relationship and relationship["summary"]:
            lines.append(f"关系状态：{relationship['summary']}")
        return "\n".join(lines)

    def recent_memory_summaries(self, limit: int = 30) -> list[dict]:
        with self.db.lock:
            rows = self.db.connection.execute(
                """
                SELECT id, kind, subject, content, summary, perspective, confidence, status
                FROM memories
                WHERE status IN ('active', 'archived')
                ORDER BY pinned DESC, salience DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        items = [dict(row) for row in rows]
        return [
            item for item in items
            if not is_meta_memory_content(item.get("summary"), item.get("content"))
        ]

    def find_semantic_duplicate(self, content: str, threshold: float = 0.92) -> dict | None:
        if not self.embedder or not self.embedder.enabled:
            return None
        query = self.embedder.embed_memory_text(_summary(content), content)
        if query is None:
            return None
        with self.db.lock:
            rows = self.db.connection.execute(
                "SELECT id, content, summary, embedding FROM memories WHERE status='active' AND embedding IS NOT NULL AND embedding_model=?",
                (self.embedder.model_name,),
            ).fetchall()
        best = None
        best_score = 0.0
        for row in rows:
            vector = self.embedder.unpack(row["embedding"], self.embedder.config.embedding_dim)
            if vector is None:
                continue
            score = float(np.dot(vector, query))
            if score > best_score:
                best_score = score
                best = dict(row)
        if best and best_score >= threshold:
            return {"memory": best, "score": best_score}
        return None

    def memory_why(self, memory_id: str) -> dict | None:
        memory = self.get_memory(memory_id)
        if not memory:
            return None
        with self.db.lock:
            rows = self.db.connection.execute(
                "SELECT * FROM context_audit ORDER BY ts DESC LIMIT 80"
            ).fetchall()
        usages = []
        for row in rows:
            ids = _loads(row["memory_ids"]) or []
            if memory_id in ids:
                usages.append(
                    {
                        "ts": row["ts"],
                        "purpose": row["purpose"],
                        "summaries": _loads(row["memory_summaries"]) or [],
                    }
                )
                if len(usages) >= 5:
                    break
        return {
            "memory": memory,
            "usages": usages,
            "explanation": (
                "这条内容来自用户明确陈述或巩固后的记忆。"
                if memory.get("source") != "consolidation"
                else "这条内容由对话巩固生成，可查看证据和来源。"
            ),
        }

    def log_consolidation(
        self,
        *,
        input_tokens: int,
        output_tokens: int,
        added: int,
        merged: int = 0,
        superseded: int = 0,
        discarded: int = 0,
        error: str | None = None,
        detail: str | None = None,
    ) -> str:
        log_id = _new_id("cons")
        with self.db.lock:
            self.db.connection.execute(
                """
                INSERT INTO consolidation_log(
                    id, ts, input_tokens, output_tokens, added, merged, superseded, discarded, error, detail
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (log_id, now_ts(), input_tokens, output_tokens, added, merged, superseded, discarded, error, detail),
            )
            self.db.connection.commit()
        return log_id

    def add_memory(
        self,
        *,
        subject: str,
        kind: str,
        content: str,
        summary: str | None = None,
        entities: Iterable[str] | None = None,
        confidence: float = 0.8,
        sensitivity: str = "normal",
        source: str = "dialogue",
        source_ref: str | None = None,
        evidence: str | None = None,
        encoding_strength: float = 0.75,
        salience: float = 0.6,
        accessibility: float = 0.75,
        cue_sensitivity: float = 0.7,
        perspective: str = "user_reported",
        emotional_owner: str = "user",
        subjective_frame: dict[str, Any] | str | None = None,
        emotional_intensity: float = 0.3,
        identity_relevance: float = 0.3,
        durability_floor: float = 0.1,
        pinned: bool = False,
        mention_policy: str = "contextual",
        detail_level: str = "standard",
        metadata: dict[str, Any] | None = None,
    ) -> str:
        memory_id = _new_id("mem")
        timestamp = now_ts()
        with self.db.lock:
            self.db.connection.execute(
                """
                INSERT INTO memories(
                    id, subject, kind, content, summary, entities, confidence, sensitivity,
                    source, source_ref, evidence, encoding_strength, salience, accessibility,
                    cue_sensitivity, perspective, emotional_owner, subjective_frame,
                    emotional_intensity, identity_relevance, durability_floor, pinned, mention_policy,
                    detail_level, created_at, observed_at, updated_at, metadata
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    memory_id,
                    subject,
                    kind,
                    content.strip(),
                    (summary or _summary(content)).strip(),
                    json.dumps(list(entities or []), ensure_ascii=False),
                    max(0.0, min(1.0, confidence)),
                    sensitivity,
                    source,
                    source_ref,
                    evidence,
                    max(0.0, min(1.0, encoding_strength)),
                    max(0.0, min(1.0, salience)),
                    max(0.0, min(1.0, accessibility)),
                    max(0.0, min(1.0, cue_sensitivity)),
                    perspective,
                    emotional_owner,
                    _json(subjective_frame),
                    max(0.0, min(1.0, emotional_intensity)),
                    max(0.0, min(1.0, identity_relevance)),
                    max(0.0, min(1.0, durability_floor)),
                    int(pinned),
                    mention_policy,
                    detail_level,
                    timestamp,
                    timestamp,
                    timestamp,
                    json.dumps(metadata or {}, ensure_ascii=False),
                ),
            )
            self.db.connection.commit()

        entity_values = list(entities or [])
        if self.embedder and self.embedder.enabled:
            if self.embedder.loaded:
                self._embed_memory_async(memory_id, summary or _summary(content), content, entity_values, background=False)
            else:
                self._embed_memory_async(memory_id, summary or _summary(content), content, entity_values, background=True)
        return memory_id

    def _embed_memory_async(
        self,
        memory_id: str,
        summary: str,
        content: str,
        entities: list[str],
        *,
        background: bool,
    ) -> None:
        def work() -> None:
            if not self.embedder:
                return
            vector = self.embedder.embed_memory_text(summary, content, entities)
            blob = self.embedder.pack(vector)
            if not blob or self.db.closed:
                return
            try:
                with self.db.lock:
                    if self.db.closed:
                        return
                    self.db.connection.execute(
                        "UPDATE memories SET embedding=?, embedding_model=?, updated_at=? WHERE id=?",
                        (blob, self.embedder.model_name, now_ts(), memory_id),
                    )
                    self.db.connection.commit()
            except Exception:
                # Shutdown can race with lazy embedding; keep the memory valid.
                return

        if background:
            threading.Thread(target=work, name=f"mnemos-embed-{memory_id}", daemon=True).start()
        else:
            work()

    def has_similar(self, content: str) -> bool:
        with self.db.lock:
            row = self.db.connection.execute(
                "SELECT 1 FROM memories WHERE content=? AND status != 'deleted' LIMIT 1",
                (content.strip(),),
            ).fetchone()
        return row is not None

    def list_memories(self, include_archived: bool = True) -> list[dict]:
        statuses = ("active", "archived") if include_archived else ("active",)
        placeholders = ",".join("?" for _ in statuses)
        with self.db.lock:
            rows = self.db.connection.execute(
                f"""
                SELECT * FROM memories
                WHERE status IN ({placeholders})
                ORDER BY pinned DESC, created_at DESC
                """,
                statuses,
            ).fetchall()
        return [self._serialize(row) for row in rows]

    def get_memory(self, memory_id: str) -> dict | None:
        with self.db.lock:
            row = self.db.connection.execute("SELECT * FROM memories WHERE id=?", (memory_id,)).fetchone()
        return self._serialize(row) if row else None

    def delete_memory(self, memory_id: str) -> bool:
        with self.db.lock:
            cursor = self.db.connection.execute("DELETE FROM memories WHERE id=?", (memory_id,))
            self.db.connection.commit()
        return cursor.rowcount > 0

    def correct_memory(self, memory_id: str, new_content: str, evidence: str | None = None) -> str | None:
        old = self.get_memory(memory_id)
        if not old:
            return None
        new_id = self.add_memory(
            subject=old["subject"],
            kind=old["kind"],
            content=new_content,
            summary=_summary(new_content),
            entities=old.get("entities") or [],
            confidence=max(old["confidence"], 0.9),
            sensitivity=old["sensitivity"],
            source="user_correction",
            source_ref=memory_id,
            evidence=evidence or new_content,
            encoding_strength=old["encoding_strength"],
            salience=max(old["salience"], 0.75),
            accessibility=old["accessibility"],
            cue_sensitivity=old["cue_sensitivity"],
            perspective=old["perspective"],
            emotional_owner=old["emotional_owner"],
            subjective_frame=old.get("subjective_frame"),
            emotional_intensity=old["emotional_intensity"],
            identity_relevance=old["identity_relevance"],
            durability_floor=old["durability_floor"],
            pinned=old["pinned"],
            mention_policy=old["mention_policy"],
            detail_level=old["detail_level"],
        )
        with self.db.lock:
            self.db.connection.execute(
                "UPDATE memories SET status='superseded', superseded_by=?, valid_until=?, updated_at=? WHERE id=?",
                (new_id, now_ts(), now_ts(), memory_id),
            )
            self.db.connection.commit()
        return new_id

    def search_terms(self, query: str, *, min_len: int = 2, max_terms: int = 18) -> list[str]:
        """Create Chinese-friendly search terms without requiring jieba.

        The trigram FTS tokenizer handles substrings well, but a full Chinese
        sentence is one long run. We therefore emit CJK 2-4 grams for lexical
        matching and use longer grams for FTS. This is deliberately simple and
        local; it gives useful recall for short personal memories.
        """
        stop = {
            "我的", "你的", "那个", "这个", "什么", "怎么", "你还", "记得",
            "一下", "告诉", "我跟", "说过", "的吗", "吗？", "是不是",
        }
        terms: list[str] = []
        for word in re.findall(r"[A-Za-z0-9_]{2,}", query):
            if word.lower() not in terms:
                terms.append(word)

        for run in re.findall(r"[\u4e00-\u9fff]+", query):
            for size in range(min_len, min(4, len(run)) + 1):
                for index in range(0, len(run) - size + 1):
                    term = run[index : index + size]
                    if len(term) < min_len or term in stop or term in terms:
                        continue
                    terms.append(term)

        # Longer terms are more informative, but keep original order for ties.
        terms.sort(key=lambda value: (-len(value), query.find(value)))
        return terms[:max_terms]

    def _fts_query(self, query: str) -> str:
        terms = [term for term in self.search_terms(query, min_len=3, max_terms=28) if len(term) >= 3]
        if not terms:
            return ""
        return " OR ".join(f'"{term.replace(chr(34), chr(34) * 2)}"' for term in terms)

    def search_memories(
        self,
        query: str,
        *,
        limit: int = 3,
        explicit: bool = False,
        include_archived: bool = False,
    ) -> list[dict]:
        query = query.strip()
        if not query:
            return self.list_memories(include_archived=False)[:limit]

        statuses = ["active", "archived"] if (explicit or include_archived) else ["active"]
        placeholders = ",".join("?" for _ in statuses)
        fts_query = self._fts_query(query)
        found: dict[str, dict] = {}
        if fts_query:
            try:
                with self.db.lock:
                    rows = self.db.connection.execute(
                        f"""
                        SELECT m.*, bm25(memories_fts) AS bm25_score
                        FROM memories_fts JOIN memories m ON m.rowid = memories_fts.rowid
                        WHERE memories_fts MATCH ?
                          AND m.status IN ({placeholders})
                          AND m.sensitivity != 'secret'
                        ORDER BY bm25(memories_fts)
                        LIMIT ?
                        """,
                        (fts_query, *statuses, max(limit * 3, 12)),
                    ).fetchall()
                for index, row in enumerate(rows):
                    item = self._serialize(row)
                    item["_rrf"] = 1.0 / (60 + index)
                    found[item["id"]] = item
            except Exception:
                pass

        vector_rows = self._search_vector(query, statuses, max(limit * 2, 8))
        for index, item in enumerate(vector_rows):
            existing = found.setdefault(item["id"], item)
            existing["_rrf"] = existing.get("_rrf", 0.0) + 1.0 / (60 + index)
            existing["_vector_score"] = max(existing.get("_vector_score", 0.0), item.get("_vector_score", 0.0))

        terms = self.search_terms(query, min_len=2, max_terms=12)
        if terms:
            with self.db.lock:
                rows = self.db.connection.execute(
                    f"""
                    SELECT * FROM memories
                    WHERE status IN ({placeholders}) AND sensitivity != 'secret'
                    ORDER BY pinned DESC, updated_at DESC
                    LIMIT 200
                    """,
                    statuses,
                ).fetchall()
            for row in rows:
                item = self._serialize(row)
                haystack = f"{item['summary']} {item['content']} {' '.join(item.get('entities') or [])}"
                if any(term in haystack for term in terms):
                    existing = found.setdefault(item["id"], item)
                    existing["_rrf"] = existing.get("_rrf", 0.0) + 0.5 / (60 + 50)

        scored: list[dict] = []
        for item in found.values():
            if is_meta_memory_content(item.get("summary"), item.get("content")):
                continue
            rrf = float(item.pop("_rrf", 0.0))
            vector_score = float(item.pop("_vector_score", 0.0))
            score = (
                rrf * 30.0
                + vector_score * 0.10
                + item["confidence"] * 0.08
                + item["accessibility"] * 0.12
            )
            if item["pinned"]:
                score += 0.25
            if explicit:
                score += item["cue_sensitivity"] * 0.20
            if item["status"] == "archived":
                score *= 0.75
            item["_score"] = round(score, 5)
            scored.append(item)
        scored.sort(key=lambda item: (item["_score"], item["created_at"]), reverse=True)
        return scored[:limit]

    def _search_vector(self, query: str, statuses: list[str], limit: int) -> list[dict]:
        if not self.embedder or not self.embedder.enabled:
            return []
        if not self.embedder.loaded:
            self.embedder.warmup_async()
            return []
        query_vector = self.embedder.embed_query(query)
        if query_vector is None:
            return []
        placeholders = ",".join("?" for _ in statuses)
        with self.db.lock:
            rows = self.db.connection.execute(
                f"""
                SELECT * FROM memories
                WHERE status IN ({placeholders})
                  AND sensitivity != 'secret'
                  AND embedding IS NOT NULL
                  AND embedding_model = ?
                LIMIT 50000
                """,
                (*statuses, self.embedder.model_name),
            ).fetchall()
        candidates: list[tuple[float, Any]] = []
        for row in rows:
            vector = self.embedder.unpack(row["embedding"], self.embedder.config.embedding_dim)
            if vector is None:
                continue
            score = float(np.dot(vector, query_vector))
            candidates.append((score, row))
        candidates.sort(key=lambda item: item[0], reverse=True)
        results: list[dict] = []
        for score, row in candidates[:limit]:
            item = self._serialize(row)
            item["_vector_score"] = score
            results.append(item)
        return results

    def highlight_memories(self, *, limit: int = 10, include_sensitive: bool = False) -> list[dict]:
        """Return a diverse, high-value memory inventory for broad recall questions."""
        sensitivity_clause = "" if include_sensitive else "AND sensitivity='normal'"
        with self.db.lock:
            rows = self.db.connection.execute(
                f"""
                SELECT * FROM memories
                WHERE status='active'
                  AND sensitivity != 'secret'
                  AND mention_policy != 'never_proactive'
                  {sensitivity_clause}
                ORDER BY pinned DESC, salience DESC, identity_relevance DESC,
                         COALESCE(last_recalled, 0) DESC, created_at DESC
                LIMIT 240
                """
            ).fetchall()
        if include_sensitive:
            # Relationship inventory questions should surface the user's
            # explicitly shared people/relationship memories before lower-value
            # profile fragments fill the result budget.
            rows = [row for row in rows if row["sensitivity"] == "sensitive"] + [
                row for row in rows if row["sensitivity"] != "sensitive"
            ]
        per_kind: dict[str, int] = {}
        highlights: list[dict] = []
        for row in rows:
            item = self._serialize(row)
            if is_meta_memory_content(item.get("summary"), item.get("content")):
                continue
            kind = str(item.get("kind", ""))
            if per_kind.get(kind, 0) >= 2:
                continue
            per_kind[kind] = per_kind.get(kind, 0) + 1
            item["_highlight"] = True
            highlights.append(item)
            if len(highlights) >= limit:
                break
        return highlights

    def reindex_embeddings(self) -> int:
        if not self.embedder or not self.embedder.enabled:
            return 0
        with self.db.lock:
            rows = self.db.connection.execute(
                """
                SELECT id, summary, content, entities FROM memories
                WHERE status != 'deleted'
                  AND (embedding IS NULL OR embedding_model IS NULL OR embedding_model != ?)
                """,
                (self.embedder.model_name,),
            ).fetchall()
        count = 0
        for row in rows:
            if self.db.closed:
                break
            entities = _loads(row["entities"]) or []
            vector = self.embedder.embed_memory_text(row["summary"], row["content"], entities)
            blob = self.embedder.pack(vector)
            if not blob:
                continue
            with self.db.lock:
                self.db.connection.execute(
                    "UPDATE memories SET embedding=?, embedding_model=?, updated_at=? WHERE id=?",
                    (blob, self.embedder.model_name, now_ts(), row["id"]),
                )
                self.db.connection.commit()
            count += 1
        return count

    def add_turn(self, session_id: str, role: str, content: str, *, token_estimate: int | None = None) -> str:
        turn_id = _new_id("turn")
        timestamp = now_ts()
        retention_until = timestamp + 365 * 86400
        with self.db.lock:
            self.db.connection.execute(
                """
                INSERT INTO dialog_turns(
                    id, session_id, role, content, created_at, token_estimate,
                    consolidated, retention_until
                ) VALUES (?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (turn_id, session_id, role, content, timestamp, token_estimate, retention_until),
            )
            self.db.connection.commit()
        return turn_id

    def recent_turns(self, limit: int = 12) -> list[dict]:
        with self.db.lock:
            rows = self.db.connection.execute(
                "SELECT role, content, created_at FROM dialog_turns ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(row) for row in reversed(rows)]

    def search_cold_evidence(self, query: str, limit: int = 8) -> list[dict]:
        fts_query = self._fts_query(query)
        found: dict[str, dict] = {}
        if fts_query:
            try:
                with self.db.lock:
                    rows = self.db.connection.execute(
                        """
                        SELECT t.*, bm25(dialog_turns_fts) AS bm25_score
                        FROM dialog_turns_fts JOIN dialog_turns t ON t.rowid = dialog_turns_fts.rowid
                        WHERE dialog_turns_fts MATCH ?
                        ORDER BY bm25(dialog_turns_fts)
                        LIMIT ?
                        """,
                        (fts_query, max(limit * 3, 12)),
                    ).fetchall()
                for index, row in enumerate(rows):
                    item = dict(row)
                    item["_rank"] = index
                    found[item["id"]] = item
            except Exception:
                pass

        terms = self.search_terms(query, min_len=2, max_terms=12)
        if terms:
            with self.db.lock:
                rows = self.db.connection.execute(
                    "SELECT * FROM dialog_turns ORDER BY created_at DESC LIMIT 500"
                ).fetchall()
            for row in rows:
                item = dict(row)
                if any(term in item["content"] for term in terms):
                    found.setdefault(item["id"], {**item, "_rank": 50})
        results = sorted(found.values(), key=lambda item: item.get("_rank", 50))[:limit]
        for item in results:
            item.pop("_rank", None)
        return results

    def mark_recalled(self, memory_ids: Iterable[str]) -> None:
        ids = list(memory_ids)
        if not ids:
            return
        timestamp = now_ts()
        placeholders = ",".join("?" for _ in ids)
        with self.db.lock:
            self.db.connection.execute(
                f"""
                UPDATE memories
                SET last_recalled=?, rehearsal_count=rehearsal_count+1,
                    accessibility=MIN(1.0, accessibility + 0.02 * (1.0 - accessibility))
                WHERE id IN ({placeholders})
                """,
                (timestamp, *ids),
            )
            for index, src in enumerate(ids):
                for dst in ids[index + 1:]:
                    self.db.connection.execute(
                        """INSERT INTO memory_links(src, dst, weight, co_access_count, created_at)
                           VALUES (?, ?, 0.5, 1, ?)
                           ON CONFLICT(src, dst) DO UPDATE SET
                               weight=MIN(1.0, memory_links.weight + 0.04),
                               co_access_count=memory_links.co_access_count + 1""",
                        (src, dst, timestamp),
                    )
                    self.db.connection.execute(
                        """INSERT INTO memory_links(src, dst, weight, co_access_count, created_at)
                           VALUES (?, ?, 0.5, 1, ?)
                           ON CONFLICT(src, dst) DO UPDATE SET
                               weight=MIN(1.0, memory_links.weight + 0.04),
                               co_access_count=memory_links.co_access_count + 1""",
                        (dst, src, timestamp),
                    )
            self.db.connection.commit()

    def related_memories(self, seed_ids: list[str], *, limit: int = 4, explicit: bool = False) -> list[dict]:
        if not seed_ids or limit <= 0:
            return []
        placeholders = ",".join("?" for _ in seed_ids)
        status_clause = "m.status IN ('active','archived')" if explicit else "m.status='active'"
        policy_clause = "" if explicit else "AND m.mention_policy IN ('free','contextual')"
        with self.db.lock:
            rows = self.db.connection.execute(
                f"""
                SELECT m.*, MAX(l.weight) AS link_weight
                FROM memory_links l
                JOIN memories m ON m.id = l.dst
                WHERE l.src IN ({placeholders})
                  AND l.dst NOT IN ({placeholders})
                  AND {status_clause}
                  AND m.sensitivity != 'secret'
                  {policy_clause}
                GROUP BY m.id
                ORDER BY link_weight DESC, m.salience DESC, m.updated_at DESC
                LIMIT ?
                """,
                (*seed_ids, *seed_ids, limit),
            ).fetchall()
        items: list[dict] = []
        for row in rows:
            item = self._serialize(row)
            if is_meta_memory_content(item.get("summary"), item.get("content")):
                continue
            item["activation"] = round(min(0.55, 0.2 + float(row["link_weight"] or 0.0) * 0.35), 2)
            item["activated_by"] = "association"
            items.append(item)
        return items

    def profile_context(self, max_items: int = 20) -> list[dict]:
        with self.db.lock:
            rows = self.db.connection.execute(
                """
                SELECT * FROM memories
                WHERE status='active' AND kind IN (
                    'profile','preference','boundary','project','routine','self_memory'
                )
                ORDER BY pinned DESC, salience DESC, updated_at DESC
                LIMIT ?
                """,
                (max_items,),
            ).fetchall()
        items = [self._serialize(row) for row in rows]
        return [
            item for item in items
            if not is_meta_memory_content(item.get("summary"), item.get("content"))
        ]

    def create_open_loop(self, content: str, source_ref: str | None = None, due_at: float | None = None) -> str | None:
        content = re.sub(r"^用户(?:的)?", "", content.strip()).strip("：:，, ")
        if not content:
            return None
        with self.db.lock:
            existing = self.db.connection.execute(
                "SELECT id FROM open_loops WHERE content=? AND status IN ('open','due') LIMIT 1",
                (content,),
            ).fetchone()
            if existing:
                return str(existing["id"])
            loop_id = _new_id("loop")
            timestamp = now_ts()
            self.db.connection.execute(
                """
                INSERT INTO open_loops(id, content, status, confidence, source_ref, created_at, due_at, last_discussed_at)
                VALUES (?, ?, 'open', 0.8, ?, ?, ?, ?)
                """,
                (loop_id, content, source_ref, timestamp, due_at, timestamp),
            )
            self.db.connection.commit()
        return loop_id

    def list_open_loops(self, statuses: tuple[str, ...] = ("open", "due")) -> list[dict]:
        placeholders = ",".join("?" for _ in statuses)
        with self.db.lock:
            rows = self.db.connection.execute(
                f"SELECT * FROM open_loops WHERE status IN ({placeholders}) ORDER BY created_at DESC",
                statuses,
            ).fetchall()
        return [dict(row) for row in rows]

    def resolve_open_loop(self, loop_id: str) -> bool:
        with self.db.lock:
            cursor = self.db.connection.execute(
                "UPDATE open_loops SET status='resolved' WHERE id=?", (loop_id,)
            )
            self.db.connection.commit()
        return cursor.rowcount > 0

    def record_context_audit(
        self,
        trace_id: str,
        memory_ids: Iterable[str],
        memory_summaries: Iterable[str],
        token_estimate: int,
        purpose: str = "chat",
    ) -> None:
        with self.db.lock:
            self.db.connection.execute(
                """
                INSERT INTO context_audit(id, trace_id, ts, memory_ids, memory_summaries, token_estimate, purpose)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    _new_id("audit"),
                    trace_id,
                    now_ts(),
                    json.dumps(list(memory_ids), ensure_ascii=False),
                    json.dumps(list(memory_summaries), ensure_ascii=False),
                    token_estimate,
                    purpose,
                ),
            )
            self.db.connection.commit()

    def record_proactive(self, kind: str, reason: str, evidence: Any, score: float, shown: bool = False) -> str:
        event_id = _new_id("pro")
        with self.db.lock:
            self.db.connection.execute(
                """
                INSERT INTO proactive_events(id, ts, kind, reason, evidence_json, score, shown)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (event_id, now_ts(), kind, reason, _json(evidence), score, int(shown)),
            )
            self.db.connection.commit()
        return event_id

    def count_proactive_today(self, now: float | None = None) -> int:
        current = now if now is not None else now_ts()
        midnight = datetime.fromtimestamp(current).replace(
            hour=0, minute=0, second=0, microsecond=0
        ).timestamp()
        with self.db.lock:
            row = self.db.connection.execute(
                "SELECT COUNT(*) AS n FROM proactive_events WHERE shown=1 AND ts>=?",
                (midnight,),
            ).fetchone()
        return int(row["n"] if row else 0)

    def latest_proactive(self, kind: str | None = None, since: float | None = None) -> dict | None:
        clauses = ["shown=1"]
        params: list[Any] = []
        if kind:
            clauses.append("kind=?")
            params.append(kind)
        if since is not None:
            clauses.append("ts>=?")
            params.append(since)
        with self.db.lock:
            row = self.db.connection.execute(
                f"SELECT * FROM proactive_events WHERE {' AND '.join(clauses)} ORDER BY ts DESC LIMIT 1",
                params,
            ).fetchone()
        return dict(row) if row else None

    def mark_latest_proactive_responded(self, within_seconds: int = 1800) -> None:
        since = now_ts() - within_seconds
        with self.db.lock:
            row = self.db.connection.execute(
                "SELECT id FROM proactive_events WHERE shown=1 AND user_responded=0 AND ts>=? ORDER BY ts DESC LIMIT 1",
                (since,),
            ).fetchone()
            if row:
                self.db.connection.execute(
                    "UPDATE proactive_events SET user_responded=1 WHERE id=?", (row["id"],)
                )
                self.db.connection.commit()

    def mark_open_loop_triggered(self, loop_id: str) -> None:
        timestamp = now_ts()
        with self.db.lock:
            self.db.connection.execute(
                """
                UPDATE open_loops
                SET last_triggered_at=?, trigger_count=trigger_count+1,
                    status=CASE WHEN status='open' THEN 'due' ELSE status END
                WHERE id=?
                """,
                (timestamp, loop_id),
            )
            self.db.connection.commit()

    def mark_bootstrap(self) -> None:
        self.set_setting("last_bootstrap_at", str(now_ts()))

    def _serialize(self, row) -> dict:
        item = dict(row)
        item["positive"] = row["id"] == row.get("id") if hasattr(row, "get") else False
        item.pop("embedding", None)
        item["entities"] = _loads(item.get("entities")) or []
        item["metadata"] = _loads(item.get("metadata")) if item.get("metadata") else {}
        item["subjective_frame"] = _loads(item.get("subjective_frame")) if item.get("subjective_frame") else None
        item["pinned"] = bool(item.get("pinned"))
        item["perspective_label"] = PERSPECTIVE_LABELS.get(item.get("perspective"), item.get("perspective"))
        item["kind_label"] = KIND_LABELS.get(item.get("kind"), item.get("kind"))
        item["mention_policy_label"] = POLICY_LABELS.get(item.get("mention_policy"), item.get("mention_policy"))
        return item