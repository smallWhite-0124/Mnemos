from __future__ import annotations

import math
import time
from typing import Any

from .config import Config
from .memory import MemoryStore


DECAY_LAMBDA = {
    "profile": 0.002,
    "preference": 0.005,
    "project": 0.010,
    "routine": 0.008,
    "shared_episode": 0.020,
    "user_reported_episode": 0.020,
    "character_anchor_episode": 0.002,
    "self_memory": 0.003,
    "trivial": 0.150,
    "boundary": 0.0,
}

NEVER_ARCHIVE = {"boundary", "profile", "self_memory"}


class MemoryLifecycleService:
    def __init__(self, config: Config, store: MemoryStore):
        self.config = config
        self.store = store

    def run_if_due(self, force: bool = False) -> dict[str, Any] | None:
        now = time.time()
        raw = self.store.get_setting("last_maintenance_at", "0") or "0"
        try:
            last = float(raw)
        except ValueError:
            last = 0.0
        if not force and now - last < 86400:
            return None
        return self.run(now=now)

    def run(self, now: float | None = None) -> dict[str, Any]:
        current = float(now or time.time())
        changed = 0
        archived = 0
        with self.store.db.lock:
            rows = self.store.db.connection.execute(
                "SELECT * FROM memories WHERE status='active'"
            ).fetchall()
            for row in rows:
                kind = str(row["kind"])
                decay = float(DECAY_LAMBDA.get(kind, 0.015))
                if decay <= 0 or bool(row["pinned"]):
                    continue
                last = float(row["last_decayed"] or row["created_at"] or current)
                elapsed_days = max(0.0, (current - last) / 86400.0)
                if elapsed_days <= 0:
                    continue
                accessibility = float(row["accessibility"])
                salience = float(row["salience"])
                floor = float(row["durability_floor"] or 0.0)
                accessibility = max(floor, accessibility * math.exp(-decay * elapsed_days))
                salience = max(0.05, salience * math.exp(-decay * 0.7 * elapsed_days))
                status = str(row["status"])
                archived_at = row["archived_at"]
                recent_recall = float(row["last_recalled"] or 0)
                recent = current - recent_recall < 7 * 86400 if recent_recall else False
                if (
                    accessibility < 0.18
                    and kind not in NEVER_ARCHIVE
                    and not bool(row["pinned"])
                    and not recent
                ):
                    status = "archived"
                    archived_at = current
                    archived += 1
                self.store.db.connection.execute(
                    """
                    UPDATE memories
                    SET accessibility=?, salience=?, status=?, archived_at=?, last_decayed=?, updated_at=?
                    WHERE id=?
                    """,
                    (accessibility, salience, status, archived_at, current, current, row["id"]),
                )
                changed += 1
            expired = self.store.db.connection.execute(
                "DELETE FROM dialog_turns WHERE retention_until IS NOT NULL AND retention_until < ?",
                (current,),
            ).rowcount
            self.store.db.connection.commit()
        self.store.set_setting("last_maintenance_at", str(current))
        return {
            "ok": True,
            "changed": changed,
            "archived": archived,
            "expired_turns": max(0, int(expired or 0)),
            "ts": current,
        }