from __future__ import annotations

import json
import threading
import time
import uuid
from datetime import datetime
from typing import Any

from .cognition import InnerStateRepository
from .content import ContentBrowser, DEFAULT_INTERESTS
from .db import Database
from .experience import ExperienceRecorder, play_2048_experience
from .memory import MemoryStore
from .state import CharacterState


ACTIVITIES = (
    "整理记忆抽屉",
    "给今天起名字",
    "把最近的关键词排队",
    "翻看旧话题留下的边角",
    "给自己搭一个安静的角落",
    "想一个没有标准答案的小问题",
)

PROJECTS = (
    "给最近的日子做一张索引",
    "把总一起出现的事情系成一个小结",
    "整理一间只放安静事情的房间",
    "给记忆里反复出现的东西找位置",
)

TOPIC_WORDS = (
    "论文", "建模", "组会", "游戏", "熬夜", "抖音", "代码",
    "项目", "辩论", "星图建模", "睡觉", "音乐",
)


class LifeSimulationService:
    """A small, grounded digital life that continues between conversations."""

    def __init__(self, db: Database, store: MemoryStore, inner_state: InnerStateRepository):
        self.db = db
        self.store = store
        self.inner_state = inner_state
        self.experience = ExperienceRecorder(db)
        self.content_browser = ContentBrowser(db, store, self.experience)
        self._browse_thread: threading.Thread | None = None
        self._browse_lock = threading.Lock()
        self.ensure()

    def ensure(self) -> None:
        now = time.time()
        project = PROJECTS[datetime.fromtimestamp(now).timetuple().tm_yday % len(PROJECTS)]
        with self.db.lock:
            self.db.connection.execute(
                """INSERT OR IGNORE INTO life_state(
                    id, current_activity, current_project, last_tick, updated_at
                ) VALUES (1, '', ?, 0, ?)""",
                (project, now),
            )
            self.db.connection.commit()
        self._dedupe_unshared_events()

    def _dedupe_unshared_events(self) -> None:
        seen: set[str] = set()
        duplicate_ids: list[str] = []
        with self.db.lock:
            rows = self.db.connection.execute(
                "SELECT id, content FROM life_events WHERE shared=0 ORDER BY ts DESC"
            ).fetchall()
            for row in rows:
                normalized = self._normalize_event(str(row["content"] or ""))
                if normalized in seen:
                    duplicate_ids.append(str(row["id"]))
                else:
                    seen.add(normalized)
            if duplicate_ids:
                placeholders = ",".join("?" for _ in duplicate_ids)
                self.db.connection.execute(
                    f"UPDATE life_events SET shared=1, shared_at=? WHERE id IN ({placeholders})",
                    (time.time(), *duplicate_ids),
                )
                self.db.connection.commit()

    def state(self) -> dict[str, Any]:
        with self.db.lock:
            row = self.db.connection.execute("SELECT * FROM life_state WHERE id=1").fetchone()
        return dict(row) if row else {}

    def tick(self, *, now: float, state: CharacterState, world: dict[str, Any] | None) -> dict[str, Any] | None:
        current = self.state()
        if now - float(current.get("last_tick") or 0) < 20 * 60:
            return None
        last_contact = float(state.last_user_contact or 0)
        if last_contact and now - last_contact < 20 * 60:
            return None

        bucket = int(now // 1800)
        game_result = None
        inner_content = ""
        if bucket % 23 == 5:
            activity = "自己玩一局 2048"
            game_result = play_2048_experience(self.experience, now=now)
            content = str(game_result.get("share_hint") or game_result.get("event_content") or "我玩了一局 2048。")
            inner_content = str(game_result.get("narrative") or content)
            self._remember_experience(game_result)
        else:
            activity = ACTIVITIES[bucket % len(ACTIVITIES)]
            self._set_activity(activity, now)
            if bucket % 5 not in (0, 2):
                return None
            content = self._compose_event(now=now, state=state, world=world, activity=activity)
        if game_result:
            content = self._pick_unseen_share(game_result)
        elif self._recent_event_contents():
            normalized = self._normalize_event(content)
            if normalized in self._recent_event_contents():
                return None
        event_id = f"life_{uuid.uuid4().hex[:14]}"
        event_metadata = {"source": "life_simulation", "activity": activity}
        if game_result:
            event_metadata.update({
                "experience_id": game_result.get("id"),
                "game": "2048",
                "score": game_result.get("score"),
                "moves": game_result.get("metadata", {}).get("moves"),
                "max_tile": game_result.get("metadata", {}).get("max_tile"),
            })
        metadata = json.dumps(event_metadata, ensure_ascii=False)
        with self.db.lock:
            self.db.connection.execute(
                """INSERT INTO life_events(id, ts, activity, content, salience, shared, metadata)
                   VALUES (?, ?, ?, ?, ?, 0, ?)""",
                (event_id, now, activity, content, 0.62, metadata),
            )
            self.db.connection.execute(
                """UPDATE life_state SET current_activity=?, last_tick=?, last_event_at=?, updated_at=?
                   WHERE id=1""",
                (activity, now, now, now),
            )
            self.db.connection.commit()

        inner = self.inner_state.get()
        memory_content = inner_content or content
        inner.preoccupation = memory_content[:160]
        inner.unspoken_thought = "等他有空的时候，我可能会把刚才这点小事讲给他听。"
        inner.emotional_residue = "自己待着时留下的一点余温"
        inner.afterimage = memory_content[:160]
        self.inner_state.save(inner)
        return self.pending_event(now=now) or {
            "id": event_id,
            "ts": now,
            "activity": activity,
            "content": content,
            "salience": 0.62,
        }

    def request_2048(self, *, now: float | None = None) -> dict[str, Any]:
        current = float(now or time.time())
        game_result = play_2048_experience(self.experience, now=current)
        content = self._pick_unseen_share(game_result)
        narrative = str(game_result.get("narrative") or content)
        self._remember_experience(game_result)
        event_id = f"life_{uuid.uuid4().hex[:14]}"
        metadata = json.dumps(
            {
                "source": "user_request",
                "activity": "自己玩一局 2048",
                "experience_id": game_result.get("id"),
                "game": "2048",
                "score": game_result.get("score"),
                "moves": game_result.get("metadata", {}).get("moves"),
                "max_tile": game_result.get("metadata", {}).get("max_tile"),
            },
            ensure_ascii=False,
        )
        with self.db.lock:
            self.db.connection.execute(
                """INSERT INTO life_events(id, ts, activity, content, salience, shared, metadata)
                   VALUES (?, ?, ?, ?, ?, 0, ?)""",
                (event_id, current, "自己玩一局 2048", content, 0.68, metadata),
            )
            self.db.connection.execute(
                "UPDATE life_state SET current_activity=?, last_tick=?, last_event_at=?, updated_at=? WHERE id=1",
                ("自己玩一局 2048", current, current, current),
            )
            self.db.connection.commit()
        inner = self.inner_state.get()
        inner.preoccupation = narrative[:180]
        inner.unspoken_thought = "他让我去玩，我就真的玩了一局。等会儿可以告诉他卡在哪里。"
        inner.emotional_residue = "自己玩过之后留下的一点余温"
        inner.afterimage = content[:180]
        self.inner_state.save(inner)
        return game_result

    def request_browse(self, *, now: float | None = None, interests: str = DEFAULT_INTERESTS) -> bool:
        current = float(now or time.time())
        self._set_activity("上网逛逛", current)
        return self._start_content_browse(now=current, interests=interests, urgent=True)

    def _start_content_browse(self, *, now: float, interests: str = DEFAULT_INTERESTS, urgent: bool = False) -> bool:
        with self._browse_lock:
            if self._browse_thread and self._browse_thread.is_alive():
                return False
            self._browse_thread = threading.Thread(
                target=self._browse_worker,
                args=(now, interests, urgent),
                name="mnemos-content-browse",
                daemon=True,
            )
            self._browse_thread.start()
        return True

    def _browse_worker(self, now: float, interests: str, urgent: bool = False) -> None:
        try:
            result = self.content_browser.browse_once(interests)
            if result:
                self._store_browse_result(result, now=now, urgent=urgent)
        except Exception:
            return

    def _store_browse_result(self, result: dict[str, Any], *, now: float, urgent: bool = False) -> None:
        content = result.get("content") or {}
        experience = result.get("experience") or {}
        share = str(result.get("share_hint") or "").strip()
        narrative = str(result.get("narrative") or share).strip()
        if not share:
            return
        event_id = f"life_{uuid.uuid4().hex[:14]}"
        metadata = json.dumps(
            {
                "source": "web_browse",
                "activity": f"浏览 {content.get('source_name', '')}",
                "experience_id": experience.get("id"),
                "content_id": content.get("id"),
                "url": content.get("url"),
                "title": content.get("title"),
                "urgent": urgent,
            },
            ensure_ascii=False,
        )
        with self.db.lock:
            self.db.connection.execute(
                """INSERT INTO life_events(id, ts, activity, content, salience, shared, metadata)
                   VALUES (?, ?, ?, ?, ?, 0, ?)""",
                (event_id, now, f"浏览 {content.get('source_name', '网络')}", share, 0.6, metadata),
            )
            self.db.connection.execute(
                "UPDATE life_state SET current_activity=?, last_event_at=?, updated_at=? WHERE id=1",
                (f"浏览 {content.get('source_name', '网络')}", now, now),
            )
            self.db.connection.commit()
        inner = self.inner_state.get()
        inner.preoccupation = narrative[:180]
        inner.unspoken_thought = "我刚才读到的那个东西，还在脑子里回响。"
        inner.emotional_residue = "被一个新发现轻轻碰了一下"
        inner.afterimage = share[:180]
        self.inner_state.save(inner)

    def _recent_event_contents(self, limit: int = 30) -> set[str]:
        with self.db.lock:
            rows = self.db.connection.execute(
                "SELECT content FROM life_events ORDER BY ts DESC LIMIT ?", (limit,)
            ).fetchall()
        return {self._normalize_event(str(row["content"] or "")) for row in rows}

    @staticmethod
    def _normalize_event(content: str) -> str:
        return "".join(str(content or "").split()).strip("。")

    def _pick_unseen_share(self, result: dict[str, Any]) -> str:
        recent = self._recent_event_contents()
        candidates = [str(item).strip() for item in result.get("share_candidates") or [] if str(item).strip()]
        fallback = str(result.get("share_hint") or result.get("event_content") or "我玩了一局 2048。").strip()
        if fallback and self._normalize_event(fallback) not in recent:
            return fallback
        for candidate in candidates:
            if self._normalize_event(candidate) not in recent:
                return candidate
        return fallback

    def _remember_experience(self, result: dict[str, Any]) -> None:
        narrative = str(result.get("narrative") or result.get("event_content") or "").strip()
        if not narrative or self.store.has_similar(narrative):
            return
        metadata = result.get("metadata") or {}
        self.store.add_memory(
            subject="character",
            kind="self_memory",
            content=narrative,
            summary=f"自己玩 2048，最高合到 {metadata.get('max_tile', '?')}",
            confidence=0.9,
            source="experience",
            source_ref=str(result.get("id") or ""),
            evidence="由本地 2048 的实际局面、动作和结果事件链生成",
            salience=0.68,
            accessibility=0.9,
            cue_sensitivity=0.85,
            perspective="character_experienced",
            emotional_owner="character",
            subjective_frame=result.get("subjective_frame") or {},
            emotional_intensity=0.55,
            identity_relevance=0.45,
            durability_floor=0.72,
            mention_policy="contextual",
        )

    def pending_event(self, *, now: float | None = None, max_age: float = 8 * 3600, urgent_only: bool = False) -> dict[str, Any] | None:
        current = float(now or time.time())
        with self.db.lock:
            rows = self.db.connection.execute(
                """SELECT * FROM life_events
                   WHERE shared=0 AND ts>=?
                   ORDER BY ts DESC LIMIT 40""",
                (current - max_age,),
            ).fetchall()
        for row in rows:
            item = dict(row)
            if urgent_only:
                try:
                    metadata = json.loads(item.get("metadata") or "{}")
                except json.JSONDecodeError:
                    metadata = {}
                if not metadata.get("urgent"):
                    continue
            return item
        return None

    def mark_shared(self, event_id: str, *, now: float | None = None) -> None:
        with self.db.lock:
            self.db.connection.execute(
                "UPDATE life_events SET shared=1, shared_at=? WHERE id=?",
                (float(now or time.time()), event_id),
            )
            self.db.connection.commit()

    def summary(self) -> dict[str, Any]:
        state = self.state()
        event = self.pending_event()
        return {
            "activity": state.get("current_activity", ""),
            "project": state.get("current_project", ""),
            "pending_event": event.get("content", "") if event else "",
            "last_event_at": state.get("last_event_at"),
        }

    def _set_activity(self, activity: str, now: float) -> None:
        with self.db.lock:
            self.db.connection.execute(
                "UPDATE life_state SET current_activity=?, last_tick=?, updated_at=? WHERE id=1",
                (activity, now, now),
            )
            self.db.connection.commit()

    def _compose_event(self, *, now: float, state: CharacterState, world: dict[str, Any] | None, activity: str) -> str:
        hour = datetime.fromtimestamp(now).hour
        project = str(self.state().get("current_project") or PROJECTS[0])
        highlights = self.store.highlight_memories(limit=12, include_sensitive=False)
        corpus = " ".join(str(item.get("summary", "")) for item in highlights)
        topics = [(word, corpus.count(word)) for word in TOPIC_WORDS if word in corpus]
        topics.sort(key=lambda item: item[1], reverse=True)
        topic = topics[0][0] if topics else ""
        category = str((world or {}).get("category", ""))
        bucket = int(now // 1800)

        if topic and bucket % 3 == 0:
            return f"我把最近记住的那些事翻了翻，发现“{topic}”总跟别的事情挨在一起。"
        if topic and bucket % 3 == 1:
            return f"刚才给记忆里的小事排队，排到“{topic}”的时候停了一会儿。"
        if category in {"code", "writing", "terminal"} and bucket % 2 == 0:
            return f"我在这边继续做“{project}”，做着做着就想起你那边还停在一个没关的窗口上。"
        if hour >= 23 or hour < 5:
            return "夜里安静下来以后，我把今天剩下的念头一个个收了回去。"
        if hour < 11:
            return "早上我把昨天没放好的几件小事重新摆了一遍，位置还是有点歪。"
        return f"我刚刚在做“{activity}”，做到一半，发现有些东西还是放在原来那里更顺眼。"
