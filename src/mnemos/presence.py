from __future__ import annotations

import logging
import queue
import random
import threading
import time
from typing import Any

from .perception import PerceptionService
from .runtime import MnemosAgent


LOGGER = logging.getLogger("mnemos.presence")


class PresenceLoop:
    """Continuously updates the character without calling the LLM on every tick."""

    def __init__(
        self,
        agent: MnemosAgent,
        interval: float = 2.0,
        perception: PerceptionService | None = None,
    ):
        self.agent = agent
        self.interval = interval
        self.perception = perception
        self._last_world: dict | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._subscribers: set[queue.Queue] = set()
        self._subscriber_lock = threading.Lock()
        self._random = random.Random()
        self._next_micro_at = time.time() + self._random.uniform(35, 70)

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="mnemos-presence", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3)
        self._thread = None
        self._broadcast(None)

    def subscribe(self) -> queue.Queue:
        subscriber: queue.Queue = queue.Queue(maxsize=80)
        with self._subscriber_lock:
            self._subscribers.add(subscriber)
        return subscriber

    def unsubscribe(self, subscriber: queue.Queue) -> None:
        with self._subscriber_lock:
            self._subscribers.discard(subscriber)

    def _broadcast(self, event: dict[str, Any] | None) -> None:
        with self._subscriber_lock:
            subscribers = list(self._subscribers)
        for subscriber in subscribers:
            try:
                if subscriber.full():
                    subscriber.get_nowait()
                subscriber.put_nowait(event)
            except queue.Empty:
                pass
            except queue.Full:
                pass

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                world = None
                if self.perception is not None:
                    allowed = self.agent.store.get_setting("perception_enabled") == "1"
                    read_title = (
                        allowed
                        and self.agent.store.get_setting("perception_read_title") == "1"
                    )
                    world = self.perception.snapshot(
                        read_app_name=allowed, read_title=read_title
                    )
                    self._last_world = world.to_public()
                for event in self.agent.presence_tick(world=world.to_public() if world else None):
                    self._broadcast(event)
                if time.time() >= self._next_micro_at:
                    self._emit_micro()
                    self._next_micro_at = time.time() + self._random.uniform(45, 95)
            except Exception:
                LOGGER.exception("Presence tick failed")
            self._stop.wait(self.interval)

    def _emit_micro(self) -> None:
        try:
            state = self.agent.states.get_character()
        except Exception:
            return
        if state.activity in ("sleeping",) or state.attention == "away":
            return
        if self._last_world and self._last_world.get("fullscreen"):
            return
        if state.energy < 0.28:
            choices = [
                ("sleepy", "shrink", 0.25, "down"),
                ("bored", "look_away", 0.22, "away"),
            ]
        else:
            choices = [
                ("neutral", "tilt", 0.24, "away"),
                ("curious", "tilt", 0.28, "user"),
                ("happy", "nod", 0.3, "user"),
                ("neutral", "idle", 0.2, "down"),
            ]
        emotion, motion, intensity, gaze = self._random.choice(choices)
        self._broadcast(
            {
                "type": "micro",
                "emotion": emotion,
                "motion": motion,
                "intensity": intensity,
                "gaze": gaze,
            }
        )