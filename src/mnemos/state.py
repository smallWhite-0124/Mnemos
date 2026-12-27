from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime

from .db import Database


def now_ts() -> float:
    return time.time()


@dataclass(slots=True)
class CharacterState:
    energy: float = 0.7
    mood: float = 0.0
    attention: str = "self"
    social_battery: float = 0.8
    activity: str = "idle"
    last_user_contact: float | None = None
    last_updated: float = 0.0

    @classmethod
    def from_row(cls, row) -> "CharacterState":
        if row is None:
            return cls(last_updated=now_ts())
        return cls(
            energy=float(row["energy"]),
            mood=float(row["mood"]),
            attention=str(row["attention"]),
            social_battery=float(row["social_battery"]),
            activity=str(row["activity"]),
            last_user_contact=row["last_user_contact"],
            last_updated=float(row["last_updated"]),
        )

    def tick(self) -> None:
        current = now_ts()
        elapsed_hours = max(0.0, (current - (self.last_updated or current)) / 3600)
        if elapsed_hours > 0:
            self.mood *= max(0.0, 1.0 - min(0.5, 0.08 * elapsed_hours))
            self.energy = min(1.0, self.energy + min(0.25, 0.03 * elapsed_hours))
        self.last_updated = current

    def apply_interaction(self, text: str) -> None:
        feel = 0.035
        if any(word in text for word in ("谢谢", "喜欢", "开心", "好可爱", "真棒")):
            feel += 0.04
        if any(word in text for word in ("烦", "滚", "闭嘴", "讨厌")):
            feel -= 0.06
        self.mood = max(-1.0, min(1.0, self.mood + feel))
        self.energy = max(0.15, min(1.0, self.energy - 0.01))
        self.social_battery = max(0.1, min(1.0, self.social_battery - 0.012))
        self.attention = "user"
        self.activity = "attending"
        self.last_user_contact = now_ts()
        self.last_updated = self.last_user_contact

    def to_ui(self) -> dict:
        if self.energy < 0.3:
            energy_label = "困"
        elif self.energy < 0.55:
            energy_label = "有点累"
        else:
            energy_label = "清醒"
        if self.mood > 0.25:
            mood_label = "心情不错"
        elif self.mood < -0.2:
            mood_label = "有点低落"
        else:
            mood_label = "平静"
        return {
            "energy": round(self.energy, 3),
            "energy_label": energy_label,
            "mood": round(self.mood, 3),
            "mood_label": mood_label,
            "attention": self.attention,
            "social_battery": round(self.social_battery, 3),
            "activity": self.activity,
            "last_user_contact": self.last_user_contact,
        }


@dataclass(slots=True)
class RelationshipState:
    familiarity: float = 0.2
    trust: float = 0.4
    ease: float = 0.3
    summary: str = "刚刚认识，还在熟悉彼此的说话方式。"

    @classmethod
    def from_row(cls, row) -> "RelationshipState":
        if row is None:
            return cls()
        return cls(
            familiarity=float(row["familiarity"]),
            trust=float(row["trust"]),
            ease=float(row["ease"]),
            summary=str(row["summary"] or ""),
        )

    def apply_interaction(self, meaningful: bool = True) -> None:
        if meaningful:
            self.familiarity = min(1.0, self.familiarity + 0.0015)
            self.ease = min(1.0, self.ease + 0.001)
        self.summary = self._summary()

    def _summary(self) -> str:
        if self.familiarity < 0.35:
            return "还在慢慢熟悉彼此，适合自然但不冒进地相处。"
        if self.familiarity < 0.65:
            return "已经有一些共同语境，可以自然接续之前的话题。"
        return "彼此比较熟悉，可以有轻量的玩笑和更稳定的默契。"


class StateRepository:
    def __init__(self, db: Database):
        self.db = db

    def ensure(self) -> None:
        now = now_ts()
        with self.db.lock:
            self.db.connection.execute(
                "INSERT OR IGNORE INTO agent_state(id, energy, mood, attention, social_battery, activity, last_updated) VALUES (1, 0.72, 0.0, 'self', 0.8, 'idle', ?)",
                (now,),
            )
            self.db.connection.execute(
                "INSERT OR IGNORE INTO relationship_state(id, familiarity, trust, ease, summary, updated_at) VALUES (1, 0.2, 0.4, 0.3, ?, ?)",
                ("刚刚认识，还在熟悉彼此的说话方式。", now),
            )
            self.db.connection.commit()

    def get_character(self) -> CharacterState:
        with self.db.lock:
            row = self.db.connection.execute("SELECT * FROM agent_state WHERE id=1").fetchone()
        state = CharacterState.from_row(row)
        state.tick()
        self.save_character(state)
        return state

    def save_character(self, state: CharacterState) -> None:
        with self.db.lock:
            self.db.connection.execute(
                """
                UPDATE agent_state SET energy=?, mood=?, attention=?, social_battery=?,
                    activity=?, last_user_contact=?, last_updated=? WHERE id=1
                """,
                (
                    state.energy,
                    state.mood,
                    state.attention,
                    state.social_battery,
                    state.activity,
                    state.last_user_contact,
                    state.last_updated,
                ),
            )
            self.db.connection.commit()

    def get_relationship(self) -> RelationshipState:
        with self.db.lock:
            row = self.db.connection.execute("SELECT * FROM relationship_state WHERE id=1").fetchone()
        return RelationshipState.from_row(row)

    def save_relationship(self, relationship: RelationshipState) -> None:
        with self.db.lock:
            self.db.connection.execute(
                "UPDATE relationship_state SET familiarity=?, trust=?, ease=?, summary=?, updated_at=? WHERE id=1",
                (
                    relationship.familiarity,
                    relationship.trust,
                    relationship.ease,
                    relationship.summary,
                    now_ts(),
                ),
            )
            self.db.connection.commit()

    def save(self, state: CharacterState, relationship: RelationshipState) -> None:
        self.save_character(state)
        self.save_relationship(relationship)