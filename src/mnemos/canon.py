from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml


@dataclass(slots=True)
class CharacterCanon:
    raw: dict[str, Any]

    @property
    def name(self) -> str:
        return str(self.raw.get("name", "Mnemos"))

    @property
    def display_name(self) -> str:
        return str(self.raw.get("display_name", self.name))

    def _as_list(self, key: str) -> list[str]:
        value = self.raw.get(key, [])
        if isinstance(value, str):
            return [value]
        return [str(item) for item in value]

    def examples_text(self) -> str:
        examples = self.raw.get("canon_examples", []) or []
        lines: list[str] = []
        for item in examples[:8]:
            user = str(item.get("user", "")).strip()
            assistant = str(item.get("assistant", "")).strip()
            if user and assistant:
                lines.append(f"用户：{user}\n{self.name}：{assistant}")
        return "\n\n".join(lines) if lines else "（暂无示例）"

    def to_prompt(self) -> str:
        style = self.raw.get("speech_style", {}) or {}
        relationship_style = str(self.raw.get("relationship_style", ""))
        knowledge_limits = str(self.raw.get("knowledge_limits", ""))
        identity = str(self.raw.get("identity", ""))
        return "\n".join(
            [
                f"你叫 {self.name}。",
                f"自我认知：{identity}",
                f"性格：{'、'.join(self._as_list('temperament'))}",
                f"价值观：{'；'.join(self._as_list('values'))}",
                f"偏好：{'、'.join(self._as_list('likes'))}",
                f"不喜欢：{'、'.join(self._as_list('dislikes'))}",
                f"小习惯：{'；'.join(self._as_list('quirks'))}",
                f"说话方式：默认{style.get('default_length', '1-2 句')}；最多 {style.get('max_segments', 3)} 个短气泡；语气词{style.get('particles', '少量')}。",
                f"关系风格：{relationship_style}",
                f"知识边界：{knowledge_limits}",
                f"禁止表达：{'；'.join(self._as_list('forbidden_phrases'))}",
                f"禁止模式：{'；'.join(self._as_list('forbidden_patterns'))}",
                "",
                "角色语气示例（只学习语气，不要逐字复读）：",
                self.examples_text(),
            ]
        )


def load_canon(path: str | Path) -> CharacterCanon:
    with Path(path).open("r", encoding="utf-8") as handle:
        data = yaml.safe_load(handle) or {}
    if not isinstance(data, dict):
        raise ValueError("character.yaml 必须是对象")
    return CharacterCanon(raw=data)