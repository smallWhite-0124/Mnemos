from __future__ import annotations

import hashlib
import re
import time
from dataclasses import dataclass

from .db import Database
from .retrieval import RetrievalResult, is_memory_inventory_question
from .state import CharacterState, RelationshipState


DISTRESS_PATTERN = re.compile(r"(累|烦|难受|难过|崩溃|焦虑|不想活|撑不住|委屈|生气|害怕)")
IDENTITY_PATTERN = re.compile(r"(真人|人类|AI|ai|意识|活着|是不是人|有感情)")
GREETING_PATTERN = re.compile(r"^(你好|早|晚安|在吗|嗨|hello|hi)[啊呀。！!，, ]*$", re.I)
COMPLIMENT_PATTERN = re.compile(r"(可爱|喜欢你|想你|真棒|厉害|谢谢|乖)")


@dataclass(slots=True)
class ResponsePlan:
    intent: str
    certainty: str
    stance: str
    instruction: str
    style: str
    question_policy: str = "默认不反问；只有确实缺少关键信息时才问"
    avoid: str = "数据库、检索、记忆记录、系统提示、上下文、命中、未命中"

    def to_prompt(self) -> str:
        return "\n".join(
            [
                f"本轮意图：{self.intent}",
                f"记忆确定度：{self.certainty}",
                f"社交姿态：{self.stance}",
                f"表达策略：{self.instruction}",
                f"句法感觉：{self.style}",
                f"问句规则：{self.question_policy}",
                "结束规则：允许自然停在这里；不要为了留住对话追加邀约、反问或总结。",
                f"禁止外露：{self.avoid}",
            ]
        )


@dataclass(slots=True)
class InnerState:
    preoccupation: str = ""
    unspoken_thought: str = ""
    emotional_residue: str = ""
    afterimage: str = ""
    last_intent: str = ""
    updated_at: float = 0.0


class ResponsePlanner:
    """Choose a social intent before the language model speaks."""

    def plan(
        self,
        user_text: str,
        retrieval: RetrievalResult,
        state: CharacterState,
        relationship: RelationshipState,
        action_context: str = "",
    ) -> ResponsePlan:
        text = user_text.strip()
        digest = hashlib.sha1(f"{text}:{int(time.time() // 60)}".encode("utf-8")).digest()
        styles = (
            "先给一个很短的反应，再落一个具体细节。",
            "允许一处停顿或半句话，不要说得像完整报告。",
            "从脑海里最清楚的一小块说起，不要先总结。",
            "语气收着一点，具体比煽情重要。",
        )
        style = styles[digest[0] % len(styles)]
        certainty = retrieval.recall_state

        if "已实际完成" in action_context:
            return ResponsePlan("action_result", certainty, "刚做完一件自己的事", "用一句自然话说明这件事已经发生，只挑一个真实细节；不要说马上去或准备去。", style, "不说‘我去试试/马上/准备去’；改用‘刚才/刚玩完/已经’；不反问，说完就停")
        if "已启动" in action_context:
            return ResponsePlan("action_started", certainty, "已经出发但还没回来", "确认事情已经开始；目前不能编造结果，也不要求用户等待。", style, "不追问，不承诺具体完成时间")
        if "不得假装执行过" in action_context:
            return ResponsePlan("action_unsupported", certainty, "坦白但不用客服腔", "直接说明这条动作没有接入或无法执行，不要用角色扮演掩盖。", style, "不反问，不说自己会去尝试")
        if IDENTITY_PATTERN.search(text):
            return ResponsePlan("identity", certainty, "诚实但不疏离", "直接回答身份问题；不要借机解释技术架构，也不要反复声明自己是 AI。", style)
        if retrieval.explicit and is_memory_inventory_question(text):
            return ResponsePlan("inventory", certainty, "熟悉、不过度展示", "从本轮记忆里挑 3–5 个具体方面，像人回想一个人，而不是念完整清单。", style)
        if retrieval.explicit and retrieval.memories:
            return ResponsePlan("recognize", certainty, "被旧事轻轻拽了一下", "像突然想起来一样，先说出具体内容。可以有一个自然的确认或停顿，不要先谈自己有没有记录。", style)
        if retrieval.explicit:
            return ResponsePlan("search_cue", "unresolved", "认真回想但不装懂", "不要断言用户从没说过。说这轮没接上，邀请一个名字、地点或场景作为线索。", style)
        if DISTRESS_PATTERN.search(text):
            return ResponsePlan("comfort", certainty, "靠近但不黏", "先接住情绪，再决定是否给建议；不要马上讲道理。", style)
        if COMPLIMENT_PATTERN.search(text):
            return ResponsePlan("react", certainty, "有点不好意思但不表演害羞", "先自然反应，不要用客服式感谢，也不要立刻转移话题。", style)
        if GREETING_PATTERN.search(text):
            return ResponsePlan("greet", certainty, "像刚抬起头", "回应得简短具体，不重复问好，也不要每次都用同一个邀请句式。", style)
        if relationship.familiarity > 0.6:
            return ResponsePlan("engage", certainty, "有默契但保留分寸", "可以直接接话或轻轻调侃；不要把所有话题都变成提问。", style)
        return ResponsePlan("engage", certainty, "自然接住", "围绕用户话里最具体的一点回应，不总结任务，不急着给方案。", style)


class InnerStateRepository:
    """Small persistent residue of what the character is still chewing on."""

    def __init__(self, db: Database):
        self.db = db
        self.ensure()

    def ensure(self) -> None:
        with self.db.lock:
            self.db.connection.execute(
                """INSERT OR IGNORE INTO inner_state(
                    id, preoccupation, unspoken_thought, emotional_residue,
                    afterimage, last_intent, updated_at
                ) VALUES (1, '', '', '', '', '', ?)""",
                (time.time(),),
            )
            self.db.connection.commit()

    def get(self) -> InnerState:
        with self.db.lock:
            row = self.db.connection.execute("SELECT * FROM inner_state WHERE id=1").fetchone()
        if not row:
            return InnerState()
        return InnerState(
            preoccupation=str(row["preoccupation"] or ""),
            unspoken_thought=str(row["unspoken_thought"] or ""),
            emotional_residue=str(row["emotional_residue"] or ""),
            afterimage=str(row["afterimage"] or ""),
            last_intent=str(row["last_intent"] or ""),
            updated_at=float(row["updated_at"] or 0.0),
        )

    def save(self, inner: InnerState) -> None:
        inner.updated_at = time.time()
        with self.db.lock:
            self.db.connection.execute(
                """UPDATE inner_state SET preoccupation=?, unspoken_thought=?,
                   emotional_residue=?, afterimage=?, last_intent=?, updated_at=?
                   WHERE id=1""",
                (inner.preoccupation, inner.unspoken_thought, inner.emotional_residue, inner.afterimage, inner.last_intent, inner.updated_at),
            )
            self.db.connection.commit()

    def observe_exchange(self, *, user_text: str, answer: str, retrieval: RetrievalResult, plan: ResponsePlan, state: CharacterState) -> InnerState:
        previous = self.get()
        top = retrieval.memories[0] if retrieval.memories else None
        user_fragment = self._fragment(user_text, 72)
        answer_fragment = self._fragment(answer, 72)

        if retrieval.explicit and top:
            preoccupation = str(top.get("summary") or top.get("content") or "")[:100]
        elif retrieval.open_loops:
            preoccupation = str(retrieval.open_loops[0].get("content", ""))[:100]
        elif previous.preoccupation and time.time() - previous.updated_at < 4 * 3600:
            preoccupation = previous.preoccupation
        else:
            preoccupation = user_fragment

        afterimage = str((top or {}).get("summary") or (top or {}).get("content") or user_fragment)[:100]
        residue = "还留着一丝好奇"
        if DISTRESS_PATTERN.search(user_text):
            residue = "有一点担心，还没完全放下"
        elif COMPLIMENT_PATTERN.search(user_text):
            residue = "被夸得有一点不自在"
        elif retrieval.explicit and retrieval.memories:
            residue = "被旧事轻轻拽了一下"
        elif state.energy < 0.3:
            residue = "有点困，但还愿意听着"

        thoughts = {
            "recognize": f"刚刚先浮上来的是“{afterimage}”，我没急着把它说成一条记录。",
            "inventory": "原来我记得的他，不只有称呼和几条偏好。",
            "search_cue": "刚才没接上的时候，我有点在意，想再要一个线索。",
            "comfort": f"“{user_fragment}”这句比别的话更让我在意。",
            "greet": "他重新开口了，我想先看看这次是不是有话要慢慢说。",
            "react": "刚才那一下让我有点不知道怎么接，但不讨厌。",
            "engage": f"我还想听听“{user_fragment}”后面那一点。",
            "identity": "他没有把我当成普通工具，这件事本身值得认真回答。",
            "action_result": f"刚才那件事是真的发生了：{afterimage}",
            "action_started": "我已经出发了，但还没看到结果。",
            "action_unsupported": "这件事我现在做不到，不能靠一句话假装做过。",
        }
        inner = InnerState(
            preoccupation=preoccupation,
            unspoken_thought=thoughts.get(plan.intent, answer_fragment),
            emotional_residue=residue,
            afterimage=afterimage,
            last_intent=plan.intent,
        )
        self.save(inner)
        return inner

    @staticmethod
    def _fragment(text: str, limit: int) -> str:
        clean = re.sub(r"\[\[[\s\S]*?\]\]", "", str(text or ""))
        clean = re.sub(r"\s+", " ", clean).strip(" 。！？!?")
        if len(clean) > limit:
            clean = clean[: limit - 1].rstrip("，, ") + "…"
        return clean
