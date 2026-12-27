from __future__ import annotations

import re
from dataclasses import dataclass


CAPABILITY_QUESTION = re.compile(r"(会不会|能不能|可以吗|可不可以|怎么|为什么|如何|有没有)")
PLAY_2048 = re.compile(r"(去玩|来一局|玩一局|打一局|开始玩|自己玩).{0,12}2048|2048.{0,8}(玩一局|来一局)")
BROWSE_WEB = re.compile(r"(上网逛逛|网上逛逛|去上网|看看新闻|看新闻|看文章|读文章|读论文|随便逛逛|去逛逛|找点东西看)")
PLAY_UNSUPPORTED = re.compile(r"(4399|玩手机|模拟器|mumu|小游戏|网页游戏)")
SOCIAL_UNSUPPORTED = re.compile(r"(发微信|发消息|发帖|评论|登录微信|登录qq)")
ACTION_GATE = re.compile(
    r"(去玩|来一局|玩一局|打一局|开始玩|自己玩|去上网|上网逛逛|网上逛逛|"
    r"看看新闻|看新闻|看文章|读文章|读论文|随便逛逛|去逛逛|找点东西看|"
    r"4399|玩手机|模拟器|mumu|网页游戏|打开.{0,12}(网页|网站|新闻)|"
    r"帮我.{0,10}(看|找|查|读|玩)|给我.{0,10}(看|找|查|读|玩)|"
    r"你在(干|做)什么|你在干(嘛|吗)|最近在玩什么|你现在在做什么)"
)

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "play_2048",
            "description": "实际运行一局本地 2048，并生成可供后续分享的真实体验。用户明确要求玩一局、自己玩或让你随便玩一个小游戏时使用。",
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browse_web",
            "description": "从已配置的白名单新闻、百科、论文、艺术和游戏来源中异步读取一篇内容。用户明确要求上网、看看新闻、读文章或逛逛时使用。",
            "parameters": {
                "type": "object",
                "properties": {
                    "focus": {"type": "string", "description": "可选关注方向，例如深海、天文、记忆、AI、游戏设计"}
                },
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "check_life",
            "description": "查看她当前正在做什么、自己的长期小项目和尚未分享的生活片段。仅在用户询问她自己的状态时调用。",
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "play_browser_game",
            "description": "请求打开浏览器游戏。当前执行器尚未接入，调用后必须如实说明无法执行。",
            "parameters": {
                "type": "object",
                "properties": {"game": {"type": "string", "description": "游戏名称或网址"}},
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "social_action",
            "description": "请求使用个人社交账号发送消息或发帖。当前没有相关权限或执行器，调用后必须如实说明无法执行。",
            "parameters": {
                "type": "object",
                "properties": {"action": {"type": "string", "description": "用户想执行的社交操作"}},
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "play_phone",
            "description": "请求使用 MuMu/Android 模拟器。当前执行器尚未接入，调用后必须如实说明无法执行。",
            "parameters": {
                "type": "object",
                "properties": {"activity": {"type": "string", "description": "想在手机上做什么"}},
                "additionalProperties": False,
            },
        },
    },
]


@dataclass(slots=True)
class RoutedAction:
    kind: str
    message: str


class ActionRouter:
    """Map explicit user requests to available tools, never to pretend actions."""

    @staticmethod
    def infer_browse_focus(text: str) -> str:
        value = str(text or "").lower()
        groups = (
            (("新闻", "热点", "资讯", "时事"), "新闻"),
            (("论文", "研究", "学术"), "论文 研究"),
            (("记忆", "意识", "ai", "人工智能"), "AI 记忆 研究"),
            (("游戏", "棋", "解谜", "益智", "4399"), "游戏 棋"),
            (("艺术", "画", "博物馆"), "艺术 博物馆"),
            (("深海", "海洋", "海底"), "深海 海洋"),
            (("天文", "太空", "宇宙", "星空"), "天文 太空"),
        )
        for words, focus in groups:
            if any(word in value for word in words):
                return focus
        return ""

    @staticmethod
    def capability_text() -> str:
        return (
            "当前可用：本地 2048；最多读取一篇白名单公开内容的 API/RSS 联网阅读；查看自己当前活动和生活片段。\n"
            "当前不可用：打开任意网址、搜索引擎式全网浏览、操作 4399 等浏览器游戏、操作 MuMu/手机、登录或操作个人社交账号。\n"
            "网络阅读需要用户明确说“去上网/看看新闻/读篇文章”时由 browse_web 工具启动；读取在后台进行，未完成前不能编造内容。\n"
            "这份实时能力表优先于任何旧记忆、旧画像或旧回复中关于“不能联网/没有新增能力”的说法。"
        )

    def should_plan(self, text: str) -> bool:
        value = re.sub(r"\s+", " ", str(text or "")).strip()
        if SOCIAL_UNSUPPORTED.search(value):
            return True
        return bool(value and ACTION_GATE.search(value) and not CAPABILITY_QUESTION.search(value))

    def route(self, text: str) -> RoutedAction | None:
        value = re.sub(r"\s+", " ", str(text or "")).strip()
        if not value or CAPABILITY_QUESTION.search(value):
            return None
        if SOCIAL_UNSUPPORTED.search(value):
            return RoutedAction("unsupported_social", "目前没有个人社交账号操作权限，也没有接入相关工具。")
        if PLAY_2048.search(value):
            return RoutedAction("play_2048", "用户明确要求玩一局 2048。")
        if PLAY_UNSUPPORTED.search(value):
            return RoutedAction("unsupported_game", "目前没有接入浏览器游戏或 MuMu 手机执行器。")
        if BROWSE_WEB.search(value):
            return RoutedAction("browse_web", "用户明确要求上网看看白名单内容。")
        if re.search(r"(自己玩|去玩吧|随便玩)", value):
            return RoutedAction("play_2048", "用户允许她自己选一个小活动。")
        return None
