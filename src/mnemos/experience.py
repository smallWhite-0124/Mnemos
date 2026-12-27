from __future__ import annotations

import hashlib
import json
import random
import time
import uuid
from typing import Any

from .db import Database


class ExperienceRecorder:
    """Records the causal chain behind an activity, not just its final score."""

    def __init__(self, db: Database):
        self.db = db

    def start(self, *, activity: str, goal: str, metadata: dict[str, Any] | None = None) -> str:
        session_id = f"exp_{uuid.uuid4().hex[:14]}"
        with self.db.lock:
            self.db.connection.execute(
                """INSERT INTO experience_sessions(id, activity, goal, started_at, metadata)
                   VALUES (?, ?, ?, ?, ?)""",
                (session_id, activity, goal, time.time(), json.dumps(metadata or {}, ensure_ascii=False)),
            )
            self.db.connection.commit()
        return session_id

    def moment(self, session_id: str, *, kind: str, observation: str = "", action: str = "", expectation: str = "", outcome: str = "", surprise: float = 0.0, valence: float = 0.0, arousal: float = 0.0, control: float = 0.5, salience: float = 0.5, payload: dict[str, Any] | None = None) -> str:
        moment_id = f"mom_{uuid.uuid4().hex[:14]}"
        with self.db.lock:
            self.db.connection.execute(
                """INSERT INTO experience_moments(id, session_id, ts, kind, observation, action, expectation, outcome, surprise, valence, arousal, control, salience, payload)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (moment_id, session_id, time.time(), kind, observation, action, expectation, outcome, float(surprise), float(valence), float(arousal), float(control), float(salience), json.dumps(payload or {}, ensure_ascii=False)),
            )
            self.db.connection.commit()
        return moment_id

    def finish(self, session_id: str, *, outcome: str, score: float, metadata: dict[str, Any] | None = None) -> dict[str, Any]:
        narrative, frame = self._reflect(session_id, outcome=outcome, score=score)
        with self.db.lock:
            row = self.db.connection.execute("SELECT metadata FROM experience_sessions WHERE id=?", (session_id,)).fetchone()
            merged = json.loads(row["metadata"] or "{}") if row else {}
            merged.update(metadata or {})
            self.db.connection.execute(
                """UPDATE experience_sessions SET ended_at=?, outcome=?, score=?, narrative=?, subjective_frame=?, metadata=? WHERE id=?""",
                (time.time(), outcome, float(score), narrative, json.dumps(frame, ensure_ascii=False), json.dumps(merged, ensure_ascii=False), session_id),
            )
            self.db.connection.commit()
        return self.get(session_id) or {}

    def get(self, session_id: str) -> dict[str, Any] | None:
        with self.db.lock:
            session = self.db.connection.execute("SELECT * FROM experience_sessions WHERE id=?", (session_id,)).fetchone()
            moments = self.db.connection.execute("SELECT * FROM experience_moments WHERE session_id=? ORDER BY ts, rowid", (session_id,)).fetchall()
        if not session:
            return None
        item = dict(session)
        item["metadata"] = json.loads(item.get("metadata") or "{}")
        item["subjective_frame"] = json.loads(item.get("subjective_frame") or "{}")
        item["moments"] = [dict(moment) for moment in moments]
        return item

    def _reflect(self, session_id: str, *, outcome: str, score: float) -> tuple[str, dict[str, Any]]:
        session = self.get(session_id) or {}
        moments = sorted(session.get("moments", []), key=lambda item: (float(item.get("salience") or 0), float(item.get("ts") or 0)), reverse=True)[:5]
        significant = [item for item in moments if float(item.get("salience") or 0) >= 0.55] or moments[:2]
        observations = list(dict.fromkeys(
            str(item.get("observation") or "").strip()
            for item in significant
            if item.get("observation")
        ))
        outcomes = list(dict.fromkeys(
            str(item.get("outcome") or "").strip()
            for item in significant
            if item.get("outcome")
        ))
        strongest = significant[0] if significant else {}
        reaction = self._reaction(significant)
        noticed = observations[0] if observations else "先把局面看了一遍"
        changed = outcomes[0] if outcomes else outcome
        meaning = "想再试一次" if any(float(item.get("valence") or 0) > 0.25 for item in significant) else "决定先停一下"
        later_items = observations[1:3]
        parts = [f"{noticed}。"]
        for index, later in enumerate(later_items):
            connector = "后来" if index == 0 else "再后来"
            parts.append(f"{connector}{later}。")
        parts.append(f"{reaction}。")
        if outcome and outcome not in noticed and outcome not in later:
            parts.append(f"最后{outcome}。")
        narrative = "".join(parts)
        return narrative, {
            "noticed": noticed,
            "expected": str(strongest.get("expectation") or ""),
            "reaction": reaction,
            "meaning": meaning,
            "outcome": outcome,
            "score": score,
        }

    @staticmethod
    def _reaction(moments: list[dict[str, Any]]) -> str:
        if not moments:
            return "没留下什么特别的感觉"
        frustration = sum(max(0.0, -float(item.get("valence") or 0)) for item in moments)
        delight = sum(max(0.0, float(item.get("valence") or 0)) for item in moments)
        surprise = sum(float(item.get("surprise") or 0) for item in moments)
        if frustration > delight * 1.3:
            return "有点不服气，但也不想把同一件事变成机械重复"
        if delight > frustration * 1.3:
            return "比我预想的有意思，想把这个感觉多留一会儿"
        if surprise > 1.0:
            return "和我预想的不太一样，停下来多看了一眼"
        return "不算刺激，但比我一个人发呆要有内容"


class Game2048:
    def __init__(self, *, seed: int):
        self.random = random.Random(seed)
        self.rng = self.random
        self.board = [[0 for _ in range(4)] for _ in range(4)]
        self.score = 0
        self.max_tile = 0
        self._spawn()
        self._spawn()

    def _spawn(self) -> int:
        empty = [(r, c) for r in range(4) for c in range(4) if self.board[r][c] == 0]
        if not empty:
            return 0
        r, c = self.random.choice(empty)
        self.board[r][c] = 4 if self.random.random() < 0.1 else 2
        self.max_tile = max(self.max_tile, self.board[r][c])
        return self.board[r][c]

    @staticmethod
    def _merge(row: list[int]) -> tuple[list[int], int]:
        values = [value for value in row if value]
        merged: list[int] = []
        gained = 0
        index = 0
        while index < len(values):
            if index + 1 < len(values) and values[index] == values[index + 1]:
                value = values[index] * 2
                merged.append(value)
                gained += value
                index += 2
            else:
                merged.append(values[index])
                index += 1
        return merged + [0] * (4 - len(merged)), gained

    def _move_left(self, board: list[list[int]]) -> tuple[list[list[int]], int, bool]:
        new_board: list[list[int]] = []
        gained_total = 0
        changed = False
        for row in board:
            merged, gained = self._merge(row)
            gained_total += gained
            changed = changed or merged != row
            new_board.append(merged)
        return new_board, gained_total, changed

    @staticmethod
    def _transpose(board: list[list[int]]) -> list[list[int]]:
        return [list(row) for row in zip(*board)]

    @staticmethod
    def _reverse(board: list[list[int]]) -> list[list[int]]:
        return [list(reversed(row)) for row in board]

    def move(self, direction: str) -> tuple[bool, int, int]:
        board = self.board
        if direction == "up":
            board = self._transpose(board)
        elif direction == "right":
            board = self._reverse(board)
        elif direction == "down":
            board = self._reverse(self._transpose(board))
        new_board, gained, changed = self._move_left(board)
        if direction == "up":
            new_board = self._transpose(new_board)
        elif direction == "right":
            new_board = self._reverse(new_board)
        elif direction == "down":
            new_board = self._reverse(self._transpose(new_board))
        if changed:
            before_max = self.max_tile
            self.board = new_board
            self.score += gained
            spawned = self._spawn()
            self.max_tile = max(before_max, max(max(row) for row in self.board))
            return True, gained, spawned
        return False, 0, 0

    def valid_moves(self) -> list[str]:
        moves: list[str] = []
        for direction in ("up", "left", "down", "right"):
            board = self.board
            if direction == "up":
                board = self._transpose(board)
            elif direction == "right":
                board = self._reverse(board)
            elif direction == "down":
                board = self._reverse(self._transpose(board))
            _, _, changed = self._move_left(board)
            if changed:
                moves.append(direction)
        return moves

    def heuristic(self) -> float:
        empty = sum(cell == 0 for row in self.board for cell in row)
        max_tile = max(max(row) for row in self.board)
        corners = {self.board[0][0], self.board[0][3], self.board[3][0], self.board[3][3]}
        corner_bonus = 1.0 if max_tile in corners else 0.0
        smoothness = 0.0
        for r in range(4):
            for c in range(4):
                value = self.board[r][c]
                if not value:
                    continue
                if c + 1 < 4 and self.board[r][c + 1]:
                    smoothness -= abs(value - self.board[r][c + 1])
                if r + 1 < 4 and self.board[r + 1][c]:
                    smoothness -= abs(value - self.board[r + 1][c])
        monotonic = sum(max(row[i] - row[i + 1] for i in range(3)) for row in self.board)
        return empty * 2.8 + smoothness * 0.08 + monotonic * 0.015 + corner_bonus * 1.5

    def choose_direction(self) -> str | None:
        moves = self.valid_moves()
        if not moves:
            return None
        scored: list[tuple[float, str]] = []
        for direction in moves:
            clone = Game2048.__new__(Game2048)
            clone.board = [row[:] for row in self.board]
            clone.score = self.score
            clone.max_tile = self.max_tile
            clone.random = self.random
            clone.rng = self.random
            changed, gained, _ = clone.move(direction)
            if changed:
                scored.append((clone.heuristic() + gained * 0.03, direction))
        scored.sort(reverse=True)
        return scored[0][1] if scored else None


def play_2048_experience(recorder: ExperienceRecorder, *, now: float | None = None) -> dict[str, Any]:
    seed = int(now or time.time())
    game = Game2048(seed=seed)
    session = recorder.start(activity="自己玩一局 2048", goal="试着把大数字留在角落里，看看能走多远", metadata={"game": "2048", "seed": seed})
    moves = 0
    last_max = 0
    low_space_streak = 0
    while moves < 500:
        direction = game.choose_direction()
        if direction is None:
            break
        before_max = game.max_tile
        before_empty = sum(cell == 0 for row in game.board for cell in row)
        moved, gained, spawned = game.move(direction)
        if not moved:
            continue
        moves += 1
        after_empty = sum(cell == 0 for row in game.board for cell in row)
        if game.max_tile > last_max:
            last_max = game.max_tile
            if game.max_tile >= 32:
                recorder.moment(session, kind="milestone", observation=f"我第一次把数字合到了 {game.max_tile}", action=f"继续按 {direction} 方向整理", expectation="想把这个大数字留在角落", outcome=f"分数来到 {game.score}", valence=0.5, arousal=0.55, control=0.65, salience=min(0.9, 0.55 + game.max_tile / 1024), payload={"max_tile": game.max_tile, "score": game.score})
        if before_empty <= 2 and after_empty <= 2:
            low_space_streak += 1
            if low_space_streak == 1:
                recorder.moment(session, kind="tension", observation="我看到空格只剩下一两个，棋盘开始变挤", action="选择还能腾出空间的方向", expectation="先把局面撑开一点", outcome="还是被新出现的数字挤住了", surprise=0.3, valence=-0.25, arousal=0.65, control=0.35, salience=0.68)
        else:
            low_space_streak = 0
        if spawned == 4 and before_empty <= 3:
            recorder.moment(session, kind="setback", observation="我本来只剩一点空隙", action="继续整理同一片区域", expectation="希望出现一个还能合并的小数字", outcome="新数字落在了最碍事的位置", surprise=0.45, valence=-0.4, arousal=0.5, control=0.3, salience=0.68)
    result = recorder.finish(session, outcome="棋盘没有可走的方向了", score=game.score, metadata={"moves": moves, "max_tile": game.max_tile})
    reaction = str(result.get("subjective_frame", {}).get("reaction") or "还是有点在意")
    moments = result.get("moments") or []
    milestone = next((item for item in reversed(moments) if item.get("kind") == "milestone"), None)
    tension = next((item for item in reversed(moments) if item.get("kind") == "tension"), None)
    setback = next((item for item in reversed(moments) if item.get("kind") == "setback"), None)
    milestone_text = str((milestone or {}).get("observation") or f"最高合到了 {game.max_tile}")
    tension_text = str((tension or {}).get("observation") or "后面空格越来越紧")
    setback_text = str((setback or {}).get("observation") or "最后还是被布局卡住了")
    candidates = [
        f"{milestone_text}。本来以为还能再往上走，结果{tension_text}，最后只能停手。",
        f"这局 2048 走了 {moves} 步，分数 {game.score}，最高是 {game.max_tile}。{setback_text}，我有点不甘心。",
        f"刚才玩 2048，最有印象的是{milestone_text}。但到后面{tension_text}，整盘又堵死了。",
        f"我原本想把 {game.max_tile} 再往上推一点，{tension_text}。停下来的那一刻，{reaction}。",
        f"2048 结束在 {game.score} 分，最高 {game.max_tile}。{setback_text}，所以这次没觉得痛快。",
    ]
    candidates = list(dict.fromkeys(candidates))
    digest = hashlib.sha1(f"{seed}:{game.score}:{moves}:{game.max_tile}".encode("utf-8")).digest()
    result["share_candidates"] = candidates
    result["event_content"] = result.get("narrative") or "棋盘最后没有可走的方向了"
    result["share_hint"] = candidates[digest[0] % len(candidates)]
    return result
