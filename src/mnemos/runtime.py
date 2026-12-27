from __future__ import annotations

import json
import re
import threading
import time
import uuid
from datetime import datetime
from typing import Any, Iterator

from .actions import ActionRouter, TOOLS
from .canon import CharacterCanon
from .cognition import InnerStateRepository, ResponsePlanner
from .config import Config
from .consolidation import ConsolidationService
from .context import ContextCompiler
from .db import Database
from .embedding import EmbeddingService
from .life import LifeSimulationService
from .lifecycle import MemoryLifecycleService
from .llm import LLMClient, LLMContext, make_llm, meta_event_from_line
from .memory import MemoryStore
from .proactive import ProactiveComposer
from .retrieval import RetrievalService, is_explicit_recall
from .state import CharacterState, RelationshipState, StateRepository


SENSITIVE_WORDS = (
    "初恋",
    "创伤",
    "去世",
    "离世",
    "自杀",
    "抑郁",
    "家庭",
    "羞耻",
    "性侵",
    "病",
    "医院",
    "死亡",
)


class MnemosAgent:
    def __init__(self, config: Config, canon: CharacterCanon, db: Database):
        self.config = config
        self.canon = canon
        self.db = db
        self.embedder = EmbeddingService(config)
        self.store = MemoryStore(db, embedder=self.embedder)
        self.lifecycle = MemoryLifecycleService(config, self.store)
        self._last_maintenance_check = 0.0
        self.embedder.warmup_async()
        threading.Thread(
            target=self._warm_embedding_index,
            name="mnemos-embedding-index",
            daemon=True,
        ).start()
        self.states = StateRepository(db)
        self.states.ensure()
        self.inner_state = InnerStateRepository(db)
        self.planner = ResponsePlanner()
        self.actions = ActionRouter()
        self.life = LifeSimulationService(db, self.store, self.inner_state)
        self.retrieval = RetrievalService(config, self.store)
        self.compiler = ContextCompiler(config, canon, self.store)
        self.llm = make_llm(config)
        self.proactive = ProactiveComposer(canon, self.store, self.llm)
        self.consolidation = ConsolidationService(config, canon, self.store, self.llm, self.states)
        self.session_id = f"session_{uuid.uuid4().hex[:10]}"
        self._last_world: dict[str, Any] = {}
        self._last_world_event_key: tuple[Any, ...] | None = None
        self._opening_cache: dict[str, Any] | None = None
        self._opening_attempted = False
        self._proactive_failure_at = 0.0

    def llm_status(self) -> dict[str, Any]:
        return {
            "ok": True,
            "configured": bool(self.config.api_key),
            "mode": self.llm.name,
            "provider": "DeepSeek",
            "model": self.config.llm_model,
        }

    def reload_llm(self) -> dict[str, Any]:
        self.llm = make_llm(self.config)
        self.proactive.llm = self.llm
        self.consolidation.llm = self.llm
        return self.llm_status()

    def _warm_embedding_index(self) -> None:
        self.embedder._ensure_model()
        if self.embedder.loaded:
            try:
                self.store.reindex_embeddings()
            except Exception:
                pass

    def bootstrap(self) -> dict[str, Any]:
        settings = self.store.get_settings()
        onboarded = settings.get("onboarded") == "1"
        state = self.states.get_character()
        relationship = self.states.get_relationship()
        memories = self.store.list_memories(include_archived=True)
        loops = self.store.list_open_loops()
        self.store.mark_bootstrap()
        return {
            "ok": True,
            "onboarded": onboarded,
            "needs_onboarding": not onboarded,
            "character": {
                "name": self.canon.name,
                "display_name": self.canon.display_name,
                "identity": self.canon.raw.get("identity", ""),
            },
            "avatar": {
                "mode": self.config.avatar_mode,
                "model_url": self.config.avatar_model_url,
                "fallback": "svg",
            },
            "embedding": self.embedder.status(),
            "profile_snapshot": self.store.get_active_profile_snapshot() or {
                "content": self.store.fallback_profile_snapshot(),
                "version": 0,
            },
            "consolidation_pending": len(self.store.unconsolidated_turns(limit=40)),
            "settings": {
                "user_name": settings.get("user_name", ""),
                "tone": settings.get("tone", "balanced"),
                "proactive_level": settings.get("proactive_level", self.config.proactive_level),
                "perception_enabled": settings.get("perception_enabled", "0") == "1",
                "perception_read_title": settings.get("perception_read_title", "0") == "1",
                "tts_enabled": settings.get("tts_enabled", "1") == "1",
                "content_life_enabled": settings.get("content_life_enabled", "0") == "1",
            },
            "state": state.to_ui(),
            "world": dict(self._last_world),
            "life": self.life.summary(),
            "content_sources": self.life.content_browser.source_status(),
            "relationship": {
                "familiarity": round(relationship.familiarity, 3),
                "trust": round(relationship.trust, 3),
                "ease": round(relationship.ease, 3),
                "summary": relationship.summary,
            },
            "memory_count": len(memories),
            "open_loop_count": len(loops),
            "llm_mode": self.llm.name,
            "is_mock": self.llm.name == "mock",
            "llm_configured": bool(self.config.api_key),
            "llm_model": self.config.llm_model,
            "opening": self._opening(state),
        }

    def complete_onboarding(self, payload: dict[str, Any]) -> dict[str, Any]:
        name = str(payload.get("name", "")).strip()[:40]
        tone = str(payload.get("tone", "balanced"))
        proactive = str(payload.get("proactive_level", "balanced"))
        perception = bool(payload.get("perception_enabled", False))
        if not name:
            name = "你"
        if tone not in ("balanced", "gentle", "playful"):
            tone = "balanced"
        if proactive not in ("quiet", "balanced", "lively"):
            proactive = "balanced"

        self.store.set_setting("user_name", name)
        self.store.set_setting("tone", tone)
        self.store.set_setting("proactive_level", proactive)
        self.store.set_setting("perception_enabled", "1" if perception else "0")
        self.store.set_setting("onboarded", "1")

        existing = self.store.search_memories(f"称呼 {name}", limit=5, explicit=False)
        if not any("称呼" in item["summary"] and name in item["content"] for item in existing):
            self.store.add_memory(
                subject="user",
                kind="profile",
                content=f"用户的称呼是 {name}。",
                summary=f"称呼：{name}",
                confidence=1.0,
                source="user_explicit",
                evidence=f"用户在首次使用中设置称呼为 {name}",
                pinned=True,
                accessibility=0.98,
                cue_sensitivity=0.98,
                perspective="user_reported",
                emotional_owner="user",
                durability_floor=0.98,
                mention_policy="contextual",
                detail_level="standard",
            )

        state = self.states.get_character()
        state.last_user_contact = time.time()
        state.attention = "user"
        state.activity = "attending"
        state.last_updated = state.last_user_contact
        self.states.save_character(state)

        message = f"好，{name}。我记住了。以后我会慢慢熟悉你的说话方式。"
        return {
            "ok": True,
            "message": message,
            "meta": {"emotion": "happy", "motion": "nod", "intensity": 0.45, "gaze": "user"},
        }

    def stream_chat(self, user_text: str) -> Iterator[dict[str, Any]]:
        user_text = user_text.strip()
        if not user_text:
            return
        trace_id = f"trace_{uuid.uuid4().hex[:12]}"
        state = self.states.get_character()
        relationship = self.states.get_relationship()
        explicit = is_explicit_recall(user_text)
        retrieval = self.retrieval.retrieve(user_text, explicit=explicit)

        yield {"type": "status", "status": "thinking"}
        world = self._last_world if self.store.get_setting("perception_enabled") == "1" else None
        inner_before = self.inner_state.get()
        action_context, action_events = self._execute_user_actions(user_text)
        for action_event in action_events:
            yield action_event
        plan = self.planner.plan(user_text, retrieval, state, relationship, action_context=action_context)
        messages, audit = self.compiler.build(
            user_text,
            retrieval,
            state,
            relationship,
            world=world,
            inner_state=inner_before,
            plan=plan,
            action_context=action_context,
            capability_context=self.actions.capability_text(),
        )
        self.store.add_turn(self.session_id, "user", user_text, token_estimate=max(1, len(user_text) // 3))
        self.store.mark_latest_proactive_responded()

        context = LLMContext(
            user_text=user_text,
            retrieval=retrieval,
            user_name=self.store.get_setting("user_name", "用户"),
            canon=self.canon,
        )

        full_text_parts: list[str] = []
        meta_sent = False
        buffer = ""
        meta = {"emotion": "neutral", "motion": "idle", "intensity": 0.4, "gaze": "user"}

        try:
            for chunk in self.llm.stream(messages, context):
                buffer += chunk
                while True:
                    match = re.search(r"\[\[(.*?)\]\]", buffer, re.S)
                    if match:
                        if match.start() > 0:
                            piece = buffer[: match.start()]
                            full_text_parts.append(piece)
                            yield {"type": "chunk", "text": piece}
                        meta = meta_event_from_line(match.group(0))
                        meta_sent = True
                        yield {"type": "meta", **meta}
                        buffer = buffer[match.end():]
                        continue

                    # Never stream a possible metadata opener until it is complete.
                    hold_at = buffer.rfind("[[")
                    if hold_at >= 0:
                        safe = buffer[:hold_at]
                        buffer = buffer[hold_at:]
                    elif buffer.endswith("["):
                        safe = buffer[:-1]
                        buffer = "["
                    else:
                        safe = buffer
                        buffer = ""
                    if safe:
                        full_text_parts.append(safe)
                        yield {"type": "chunk", "text": safe}
                    break

            if buffer:
                if buffer.startswith("[[") and ("=" in buffer or ";" in buffer):
                    buffer = ""
                elif buffer:
                    full_text_parts.append(buffer)
                    yield {"type": "chunk", "text": buffer}
            if not meta_sent:
                yield {"type": "meta", **meta}
        except Exception as exc:
            meta = {"emotion": "concerned", "motion": "shrink", "intensity": 0.35, "gaze": "down"}
            fallback = "我刚刚走神了一下。你再说一次，我认真听。"
            full_text_parts = [fallback]
            yield {"type": "meta", **meta}
            yield {"type": "chunk", "text": fallback}
            yield {"type": "error", "message": str(exc)}

        answer = "".join(full_text_parts).strip()
        if not answer:
            answer = "我在。只是刚才没组织好语言。"
            yield {"type": "chunk", "text": answer}

        state.apply_interaction(user_text)
        relationship.apply_interaction(meaningful=len(user_text) >= 8)
        state.activity = "idle"
        self.states.save(state, relationship)
        self.store.add_turn(
            self.session_id,
            "assistant",
            answer,
            token_estimate=max(1, len(answer) // 3),
        )
        if retrieval.memory_ids:
            self.store.mark_recalled(retrieval.memory_ids)
        self.inner_state.observe_exchange(
            user_text=user_text,
            answer=answer,
            retrieval=retrieval,
            plan=plan,
            state=state,
        )
        self.store.record_context_audit(
            trace_id,
            audit["memory_ids"],
            audit["memory_summaries"],
            int(audit["token_estimate"]),
            "chat",
        )
        extracted = self._extract_memory(user_text, answer)
        yield {
            "type": "done",
            "state": state.to_ui(),
            "relationship": {
                "familiarity": round(relationship.familiarity, 3),
                "ease": round(relationship.ease, 3),
                "summary": relationship.summary,
            },
            "memory_writes": extracted,
            "recall_state": retrieval.recall_state,
            "action_context": action_context,
            "used_memories": [
                {
                    "id": item["id"],
                    "summary": item["summary"],
                    "perspective": item["perspective"],
                }
                for item in retrieval.memories
            ],
            "used_cold_evidence": [
                {
                    "id": item.get("id"),
                    "role": item.get("role"),
                    "excerpt": str(item.get("content", ""))[:120],
                }
                for item in retrieval.cold_evidence[:5]
            ],
            "avatar": {
                "mode": self.config.avatar_mode,
                "model_url": self.config.avatar_model_url,
                "fallback": "svg",
            },
            "embedding": self.embedder.status(),
            "profile_snapshot": self.store.get_active_profile_snapshot() or {
                "content": self.store.fallback_profile_snapshot(),
                "version": 0,
            },
            "consolidation_pending": len(self.store.unconsolidated_turns(limit=40)),
            "settings": {
                "proactive_level": self.store.get_setting("proactive_level", self.config.proactive_level),
            },
        }
        if len(self.store.unconsolidated_turns(limit=40)) >= self.consolidation.min_turns:
            if self.llm.name == "mock":
                self.consolidation.maybe_run(force=False)
            else:
                threading.Thread(
                    target=self.consolidation.maybe_run,
                    kwargs={"force": False},
                    name="mnemos-consolidation",
                    daemon=True,
                ).start()

    def force_consolidate(self) -> dict[str, Any]:
        result = self.consolidation.maybe_run(force=True)
        return result or {"ok": True, "skipped": True}

    def force_maintenance(self) -> dict[str, Any]:
        return self.lifecycle.run()

    def presence_tick(self, now: float | None = None, world: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        if self.store.get_setting("onboarded") != "1":
            return []
        perception_enabled = self.store.get_setting("perception_enabled") == "1"
        if perception_enabled and world is not None:
            self._last_world = dict(world)
        elif not perception_enabled:
            self._last_world = {}
        world_snapshot = dict(self._last_world)
        current = float(now if now is not None else time.time())
        if current - self._last_maintenance_check >= 3600:
            self._last_maintenance_check = current
            try:
                self.lifecycle.run_if_due(force=False)
            except Exception:
                pass
        state = self.states.get_character()
        previous = (state.attention, state.activity, round(state.energy, 2), round(state.mood, 2))

        if state.last_user_contact:
            idle = max(0.0, current - float(state.last_user_contact))
            if idle < 120:
                state.attention = "user"
                state.activity = "attending"
            elif idle < 3600:
                state.attention = "self"
                state.activity = "idle"
            elif idle < 7200:
                state.attention = "self"
                state.activity = "sleepy"
            else:
                state.attention = "away"
                state.activity = "sleeping"
        else:
            state.attention = "self"
            state.activity = "idle"

        state.tick()
        current_state = (state.attention, state.activity, round(state.energy, 2), round(state.mood, 2))
        self.states.save_character(state)
        self.life.tick(now=current, state=state, world=world_snapshot)

        events: list[dict[str, Any]] = []
        if current_state != previous:
            events.append({"type": "state", "state": state.to_ui(), "world": world_snapshot})

        # Publish a compact UI snapshot every 15 seconds or immediately when
        # the foreground app changes. Tiny idle-time changes must not spam SSE.
        idle_bucket = int(float(world_snapshot.get("idle_seconds") or 0) // 15)
        world_key = (
            perception_enabled,
            world_snapshot.get("app_label"),
            world_snapshot.get("category"),
            world_snapshot.get("title"),
            bool(world_snapshot.get("fullscreen")),
            bool(world_snapshot.get("sensitive")),
            idle_bucket,
        )
        if world_key != self._last_world_event_key:
            self._last_world_event_key = world_key
            events.append({"type": "world", "world": world_snapshot})

        proactive = self._proactive_candidate(
            state,
            current,
            world=world_snapshot if perception_enabled else None,
        )
        if proactive:
            events.append(proactive)
        return events

    def _proactive_candidate(self, state: CharacterState, now: float, world: dict[str, Any] | None = None) -> dict[str, Any] | None:
        level = self.store.get_setting("proactive_level", self.config.proactive_level)
        if level == "quiet" or self._in_quiet_hours(now):
            return None
        if world and world.get("sensitive"):
            # Privacy-sensitive apps are the only context that suppresses an
            # opener completely. Fullscreen work, games and media may still
            # receive a low-pressure message from her.
            return None
        if self._proactive_failure_at and now - self._proactive_failure_at < 600:
            return None
        urgent_life = self.life.pending_event(now=now, urgent_only=True)
        if urgent_life:
            return self._share_life_event(urgent_life, state, now, world)

        daily_budget = 5 if level == "lively" else 3
        if self.store.count_proactive_today(now) >= daily_budget:
            return None
        recent_proactive = self.store.latest_proactive(since=now - 3600)
        if recent_proactive:
            return None

        last_contact = float(state.last_user_contact or now)
        idle_seconds = max(0.0, now - last_contact)
        if state.attention not in ("self", "user") or idle_seconds < 600 or idle_seconds > 7200:
            return None

        loops = [
            item
            for item in self.store.list_open_loops()
            if now - float(item.get("created_at", now)) >= 600
        ]
        last_any = self.store.latest_proactive()
        life_event = self.life.pending_event(now=now)
        if life_event and (not last_any or last_any.get("kind") != "life"):
            return self._share_life_event(life_event, state, now, world)

        # Open loops are one source of initiative, not the default reason to
        # speak. Most proactive beats should come from a present thought or the
        # current situation, without asking the user to continue anything.
        force_contextual = bool(last_any and last_any.get("kind") == "open_loop")
        open_loop_slot = not last_any or int(now // 1800) % 3 == 0
        loop = None if force_contextual or not open_loop_slot else self.proactive.choose_open_loop(loops, now)
        if loop is None:
            if idle_seconds < 1200:
                return None
            if last_any is None and not open_loop_slot:
                return None

        relationship = self.states.get_relationship()
        text, meta, kind = self.proactive.compose(
            state=state,
            relationship=relationship,
            world=world,
            now=now,
            loop=loop,
            inner=self.inner_state.get(),
            allow_llm=True,
        )
        if not text:
            self._proactive_failure_at = now
            return None
        evidence: dict[str, Any] = {"text": text, "kind": kind}
        if loop:
            evidence.update({"open_loop_id": loop["id"], "content": loop["content"]})
        event_id = self.store.record_proactive(
            kind,
            "一个具体话题自然浮上来" if loop else "她只是此刻想说一句",
            evidence,
            0.72 if loop else 0.45,
            shown=True,
        )
        if loop:
            self.store.mark_open_loop_triggered(str(loop["id"]))
        return {
            "type": "proactive",
            "event_id": event_id,
            "reason": kind,
            "text": text,
            "meta": meta,
        }

    def _share_life_event(
        self,
        life_event: dict[str, Any],
        state: CharacterState,
        now: float,
        world: dict[str, Any] | None,
    ) -> dict[str, Any] | None:
        text, meta, kind = self.proactive.compose(
            state=state,
            relationship=self.states.get_relationship(),
            world=world,
            now=now,
            loop=None,
            inner=self.inner_state.get(),
            life_event=life_event,
            allow_llm=True,
        )
        if not text:
            self._proactive_failure_at = now
            return None
        event_id = self.store.record_proactive(
            kind,
            "她自己待着时留下的一点小事",
            {"life_event_id": life_event["id"], "content": life_event["content"], "text": text},
            0.58,
            shown=True,
        )
        self.life.mark_shared(str(life_event["id"]), now=now)
        return {"type": "proactive", "event_id": event_id, "reason": kind, "text": text, "meta": meta}

    def _in_quiet_hours(self, now: float) -> bool:
        start_text, end_text = self.config.quiet_hours

        def minutes(value: str) -> int:
            hour, minute = value.split(":", 1)
            return int(hour) * 60 + int(minute)

        start, end = minutes(start_text), minutes(end_text)
        current = datetime.fromtimestamp(now)
        current_minutes = current.hour * 60 + current.minute
        if start <= end:
            return start <= current_minutes < end
        return current_minutes >= start or current_minutes < end

    def list_memories(self) -> list[dict[str, Any]]:
        return self.store.list_memories(include_archived=True)

    def delete_memory(self, memory_id: str) -> bool:
        deleted = self.store.delete_memory(memory_id)
        if deleted:
            self.store.save_profile_snapshot(self.store.fallback_profile_snapshot(), [])
        return deleted

    def correct_memory(self, memory_id: str, content: str) -> dict[str, Any]:
        new_id = self.store.correct_memory(memory_id, content.strip(), evidence="用户手动纠正")
        if not new_id:
            return {"ok": False, "error": "memory not found"}
        self.store.save_profile_snapshot(self.store.fallback_profile_snapshot(), [new_id])
        return {"ok": True, "new_id": new_id}

    def memory_why(self, memory_id: str) -> dict[str, Any] | None:
        return self.store.memory_why(memory_id)

    def profile_snapshot(self) -> dict[str, Any]:
        snapshot = self.store.get_active_profile_snapshot()
        if snapshot:
            return snapshot
        return {
            "id": "",
            "version": 0,
            "content": self.store.fallback_profile_snapshot(),
            "source_ids": [],
        }

    def list_open_loops(self) -> list[dict[str, Any]]:
        return self.store.list_open_loops()

    def resolve_open_loop(self, loop_id: str) -> bool:
        return self.store.resolve_open_loop(loop_id)

    def update_settings(self, payload: dict[str, Any]) -> dict[str, Any]:
        allowed = {
            "tone": {"balanced", "gentle", "playful"},
            "proactive_level": {"quiet", "balanced", "lively"},
        }
        changed: dict[str, str] = {}
        for key, values in allowed.items():
            if key in payload and str(payload[key]) in values:
                value = str(payload[key])
                self.store.set_setting(key, value)
                changed[key] = value
        if "perception_enabled" in payload:
            value = "1" if bool(payload["perception_enabled"]) else "0"
            self.store.set_setting("perception_enabled", value)
            changed["perception_enabled"] = value
        if "perception_read_title" in payload:
            value = "1" if bool(payload["perception_read_title"]) else "0"
            self.store.set_setting("perception_read_title", value)
            changed["perception_read_title"] = value
        if "tts_enabled" in payload:
            value = "1" if bool(payload["tts_enabled"]) else "0"
            self.store.set_setting("tts_enabled", value)
            changed["tts_enabled"] = value
        if "content_life_enabled" in payload:
            value = "1" if bool(payload["content_life_enabled"]) else "0"
            self.store.set_setting("content_life_enabled", value)
            changed["content_life_enabled"] = value
        if "user_name" in payload:
            name = str(payload["user_name"]).strip()[:32]
            self.store.set_setting("user_name", name)
            changed["user_name"] = name
            if name:
                content = f"用户的称呼是 {name}。"
                if not self.store.has_similar(content):
                    self.store.add_memory(
                        subject="user",
                        kind="profile",
                        content=content,
                        summary=f"称呼：{name}",
                        confidence=1.0,
                        source="user_setting",
                        evidence="用户在设置中修改了称呼",
                        perspective="user_reported",
                        emotional_owner="user",
                        durability_floor=0.92,
                    )
        return {"ok": True, "changed": changed}

    def health(self) -> dict[str, Any]:
        return {
            "ok": True,
            "character": self.canon.name,
            "llm_mode": self.llm.name,
            "database": str(self.config.database_path),
            "fts_tokenizer": self.db.fts_tokenizer,
            "embedding": self.embedder.status(),
        }

    def _execute_user_action(self, user_text: str) -> str:
        context, _ = self._execute_user_actions(user_text)
        return context

    def _execute_user_actions(self, user_text: str) -> tuple[str, list[dict[str, Any]]]:
        if not self.actions.should_plan(user_text):
            return "", []
        calls: list[dict[str, Any]] = []
        if getattr(self.llm, "name", "mock") != "mock":
            recent = self.store.recent_turns(limit=4)
            context_lines = [f"{'用户' if turn['role'] == 'user' else self.canon.name}：{turn['content']}" for turn in recent]
            planner_messages = [
                {
                    "role": "system",
                    "content": (
                        "你是 Mnemos 的动作路由器。只有用户明确要求现在执行一个动作时才调用工具。"
                        "能力询问、假设、回忆和普通聊天绝不调用工具。不要自己回答用户，只决定是否调用工具。"
                        "如果用户要求尚未接入的能力，也调用对应工具，让宿主返回真实不可用结果。"
                    ),
                },
                {"role": "user", "content": "最近对话：\n" + "\n".join(context_lines) + f"\n\n本轮用户：{user_text}"},
            ]
            try:
                calls = self.llm.plan_tools(planner_messages, TOOLS)
            except Exception:
                calls = []
        if not calls:
            routed = self.actions.route(user_text)
            if routed:
                name_map = {
                    "unsupported_game": "play_browser_game",
                    "unsupported_social": "social_action",
                }
                calls = [{"id": "", "name": name_map.get(routed.kind, routed.kind), "arguments": {}}]
        results: list[str] = []
        events: list[dict[str, Any]] = []
        for call in calls[:3]:
            name = str(call.get("name", ""))
            arguments = dict(call.get("arguments")) if isinstance(call.get("arguments"), dict) else {}
            if name == "browse_web":
                inferred_focus = self.actions.infer_browse_focus(user_text)
                if inferred_focus:
                    arguments["focus"] = inferred_focus
            result = self._execute_tool(name, arguments)
            results.append(f"{name}: {result['context']}")
            events.append({"type": "tool", "name": name, "ok": bool(result.get("ok")), "summary": result.get("summary", name), "status": "done"})
        if not results:
            return "", events
        return "本轮工具已真实执行：\n" + "\n".join(f"- {item}" for item in results), events

    def _execute_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if name == "play_2048":
            result = self.life.request_2048(now=time.time())
            narrative = str(result.get("event_content") or result.get("narrative") or "").strip()
            metadata = result.get("metadata") or {}
            context = (
                "已实际完成一局本地 2048。"
                f"最高数字 {metadata.get('max_tile', '?')}，分数 {int(result.get('score') or 0)}，"
                f"步数 {metadata.get('moves', '?')}。"
                f"真实经历摘要：{narrative}"
            )
            return {"ok": True, "context": context, "summary": "已经玩完一局 2048"}
        if name == "browse_web":
            focus = str(arguments.get("focus", "")).strip()
            interests = focus or "天文 深海 记忆 AI 游戏设计 历史 艺术 科技"
            started = self.life.request_browse(now=time.time(), interests=interests)
            if started:
                return {
                    "ok": True,
                    "context": f"已启动白名单网页阅读，关注方向：{interests}。目前还没有读到结果，不得编造文章内容。",
                    "summary": "已经开始上网逛逛",
                }
            return {"ok": False, "context": "网页阅读启动失败或已有任务在运行；不得声称已经读到内容。", "summary": "网页阅读没有启动"}
        if name == "check_life":
            life = self.life.summary()
            return {
                "ok": True,
                "context": f"当前活动：{life.get('activity') or '没有特定活动'}；自己的小项目：{life.get('project') or '暂无'}；未分享片段：{life.get('pending_event') or '暂无'}。",
                "summary": "查看了自己的生活状态",
            }
        if name == "play_browser_game":
            return {"ok": False, "context": "浏览器游戏执行器尚未接入，无法打开或操作网页游戏。不得假装执行过。", "summary": "浏览器游戏尚未接入"}
        if name == "play_phone":
            return {"ok": False, "context": "MuMu/Android 手机执行器尚未接入，无法操作手机。不得假装执行过。", "summary": "手机执行器尚未接入"}
        if name == "social_action":
            return {"ok": False, "context": "没有个人社交账号操作权限，也没有接入相关执行器。不得假装执行过。", "summary": "社交操作没有权限"}
        return {"ok": False, "context": f"未知工具 {name}，没有执行任何动作。", "summary": "未知工具"}

    def _opening(self, state: CharacterState) -> dict[str, Any] | None:
        if self.store.get_setting("onboarded") != "1":
            return None
        proactive = self.store.get_setting("proactive_level", self.config.proactive_level)
        if proactive == "quiet":
            return None
        if self._opening_attempted:
            return self._opening_cache
        self._opening_attempted = True
        relationship = self.states.get_relationship()
        text, meta, _ = self.proactive.compose(
            state=state,
            relationship=relationship,
            world=self._last_world,
            now=time.time(),
            loop=None,
            inner=self.inner_state.get(),
            allow_llm=True,
        )
        self._opening_cache = {"text": text, "meta": meta, "reason": "return"} if text else None
        return self._opening_cache

    def _extract_memory(self, user_text: str, assistant_text: str) -> list[dict[str, str]]:
        writes: list[dict[str, str]] = []
        text = user_text.strip()

        name_match = re.search(r"我叫([\u4e00-\u9fffA-Za-z0-9_\- ]{1,24})", text)
        if name_match:
            name = name_match.group(1).strip("，。,.!！ ")
            if name and name != self.store.get_setting("user_name", ""):
                self.store.set_setting("user_name", name)
                content = f"用户的称呼是 {name}。"
                if not self.store.has_similar(content):
                    self.store.add_memory(
                        subject="user",
                        kind="profile",
                        content=content,
                        summary=f"称呼：{name}",
                        confidence=1.0,
                        source="user_explicit",
                        evidence=text,
                        pinned=True,
                        accessibility=0.98,
                        cue_sensitivity=0.98,
                        perspective="user_reported",
                        emotional_owner="user",
                        durability_floor=0.98,
                        mention_policy="contextual",
                    )
                    writes.append({"kind": "profile", "summary": f"称呼：{name}"})

        recall_question = is_explicit_recall(text) or text.rstrip().endswith(("？", "?"))
        preference = None
        if not recall_question:
            preference = re.search(r"我(?:很|有点)?(不)?喜欢(.{1,80})", text)
        if preference:
            disliked = bool(preference.group(1))
            thing = preference.group(2).strip("。！! ")
            content = f"用户{'不喜欢' if disliked else '喜欢'}{thing}。"
            if len(thing) >= 2 and not self.store.has_similar(content):
                self.store.add_memory(
                    subject="user",
                    kind="preference",
                    content=content,
                    summary=f"{'不喜欢' if disliked else '喜欢'}：{thing}",
                    confidence=0.9,
                    source="user_explicit",
                    evidence=text,
                    accessibility=0.9,
                    cue_sensitivity=0.88,
                    perspective="user_reported",
                    emotional_owner="user",
                    durability_floor=0.4,
                    mention_policy="contextual",
                )
                writes.append({"kind": "preference", "summary": f"{'不喜欢' if disliked else '喜欢'}：{thing}"})

        boundary = re.search(r"不要(?:再)?主动提(.{1,80})", text)
        if boundary:
            thing = boundary.group(1).strip("。！! ")
            content = f"用户要求不要主动提起：{thing}。"
            if not self.store.has_similar(content):
                self.store.add_memory(
                    subject="user",
                    kind="boundary",
                    content=content,
                    summary=f"边界：不要主动提{thing}",
                    confidence=1.0,
                    source="user_explicit",
                    evidence=text,
                    pinned=True,
                    accessibility=1.0,
                    cue_sensitivity=1.0,
                    perspective="user_reported",
                    emotional_owner="user",
                    durability_floor=1.0,
                    mention_policy="never_proactive",
                )
                writes.append({"kind": "boundary", "summary": f"边界：不要主动提{thing}"})

        # A question like “你还记得我小时候那个地方吗” is a recall request,
        # not a new autobiographical memory. Never write it as a fresh episode.
        high_impact = None
        if not recall_question:
            high_impact = re.search(
                r"(我小时候.{1,180}|我以前.{1,180}|我曾经.{1,180}|我的初恋.{1,180}|我最难忘.{1,180}|我到现在还记得.{1,180})",
                text,
            )
        remember = re.search(r"记住(?:这件事|这个)?[：:，,]?\s*(.{2,220})", text)
        candidate = high_impact.group(1).strip("。！! ") if high_impact else None
        if remember and not candidate:
            candidate = remember.group(1).strip("。！! ")
        if candidate:
            sensitive = any(word in candidate for word in SENSITIVE_WORDS)
            content = candidate.rstrip("。") + "。"
            if not self.store.has_similar(content):
                self.store.add_memory(
                    subject="user",
                    kind="user_reported_episode",
                    content=content,
                    summary=candidate[:72],
                    confidence=0.9,
                    sensitivity="sensitive" if sensitive else "normal",
                    source="dialogue",
                    evidence=text,
                    accessibility=0.92 if high_impact else 0.82,
                    cue_sensitivity=0.95,
                    perspective="user_reported",
                    emotional_owner="user",
                    emotional_intensity=0.8 if high_impact else 0.45,
                    identity_relevance=0.75 if high_impact else 0.35,
                    durability_floor=0.75 if high_impact else 0.35,
                    mention_policy="cue_only" if sensitive or high_impact else "contextual",
                    detail_level="gist" if high_impact else "standard",
                )
                writes.append({"kind": "user_reported_episode", "summary": candidate[:72]})

        reminder = re.search(r"提醒我(.{2,160})", text)
        if reminder:
            loop_content = reminder.group(1).strip("。！! ")
            loop_id = self.store.create_open_loop(loop_content)
            if loop_id:
                writes.append({"kind": "open_loop", "summary": loop_content})

        if any(word in text for word in ("安静点", "别说话", "闭嘴", "先别主动")):
            self.store.set_setting("proactive_level", "quiet")
            writes.append({"kind": "setting", "summary": "已切到安静模式"})

        return writes