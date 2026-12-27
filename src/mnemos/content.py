from __future__ import annotations

import concurrent.futures
import html
import json
import re
import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from html.parser import HTMLParser
from typing import Any, Callable
from urllib.parse import urljoin

import httpx

from .db import Database
from .experience import ExperienceRecorder
from .memory import MemoryStore


USER_AGENT = "Mnemos personal companion (read-only; contact: local user)"
DEFAULT_INTERESTS = "天文 深海 海洋生物 记忆 AI 意识 游戏设计 历史 艺术 科技 冷知识"


@dataclass(slots=True)
class SourceSpec:
    id: str
    name: str
    category: str
    mode: str
    homepage: str
    fetcher: Callable[[int], list[dict[str, Any]]]


def _clean_html(value: str) -> str:
    value = re.sub(r"<script[\s\S]*?</script>|<style[\s\S]*?</style>", " ", value or "", flags=re.I)
    value = re.sub(r"<[^>]+>", " ", value)
    return re.sub(r"\s+", " ", html.unescape(value)).strip()


def _first_sentence(text: str, limit: int = 220) -> str:
    clean = _clean_html(text)
    match = re.match(r"(.{2,260}?[。！？.!?])", clean)
    value = match.group(1) if match else clean
    return value[:limit].rstrip()


def _client() -> httpx.Client:
    return httpx.Client(
        timeout=httpx.Timeout(6.0, connect=4.0),
        follow_redirects=True,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json, application/xml, text/xml, text/html;q=0.8"},
    )


def _get(url: str, **kwargs: Any) -> httpx.Response:
    with _client() as client:
        response = client.get(url, **kwargs)
        response.raise_for_status()
        return response


def _rss_child_text(node: Any, *names: str) -> str:
    wanted = {name.lower() for name in names}
    for child in list(node):
        local = str(child.tag).rsplit("}", 1)[-1].lower()
        if local in wanted and child.text:
            return str(child.text)
    return ""


def _rss(source: dict[str, Any], url: str, limit: int) -> list[dict[str, Any]]:
    import xml.etree.ElementTree as ET

    response = _get(url)
    root = ET.fromstring(response.content)
    nodes = root.findall(".//item")
    if not nodes:
        nodes = root.findall(".//{http://purl.org/rss/1.0/}item")
    items: list[dict[str, Any]] = []
    for node in nodes[:limit]:
        title = _clean_html(_rss_child_text(node, "title"))
        link = _rss_child_text(node, "link").strip()
        summary = _clean_html(_rss_child_text(node, "description", "summary", "encoded"))
        if title and link:
            items.append({"title": title, "url": link, "summary": summary, "published_at": None, "body": summary})
    return items


def _wikimedia(limit: int) -> list[dict[str, Any]]:
    response = _get(
        "https://zh.wikipedia.org/w/api.php",
        params={
            "action": "query",
            "generator": "random",
            "grnnamespace": 0,
            "grnlimit": max(1, min(limit, 5)),
            "prop": "extracts|info",
            "exintro": 1,
            "explaintext": 1,
            "inprop": "url",
            "format": "json",
        },
    )
    pages = list((response.json().get("query") or {}).get("pages", {}).values())
    return [
        {
            "title": str(page.get("title") or ""),
            "url": str(page.get("fullurl") or ""),
            "summary": _first_sentence(str(page.get("extract") or ""), 500),
            "body": str(page.get("extract") or "")[:3000],
            "published_at": None,
        }
        for page in pages
        if page.get("title") and page.get("fullurl")
    ][:limit]


def _nasa(limit: int) -> list[dict[str, Any]]:
    response = _get("https://apod.nasa.gov/apod/astropix.html")
    parser = _PageParser(response.text, base_url="https://apod.nasa.gov/apod/")
    paragraphs = [text for text in parser.paragraphs if len(text) > 80]
    title = parser.title or "NASA Astronomy Picture of the Day"
    return [{
        "title": title,
        "url": str(response.url),
        "summary": _first_sentence(" ".join(paragraphs), 500),
        "body": " ".join(paragraphs)[:3000],
        "published_at": None,
    }]


def _mbari(limit: int) -> list[dict[str, Any]]:
    return _rss({}, "https://www.mbari.org/feed/", limit)


def _ocean(limit: int) -> list[dict[str, Any]]:
    response = _get("https://ocean.si.edu/")
    parser = _PageParser(response.text, base_url="https://ocean.si.edu/")
    return parser.link_items(limit)


def _kepu(limit: int) -> list[dict[str, Any]]:
    response = _get("https://www.kepu.net.cn/")
    parser = _PageParser(response.text, base_url="https://www.kepu.net.cn/")
    return parser.link_items(limit)


def _met(limit: int) -> list[dict[str, Any]]:
    object_ids = [436535, 45434, 10785, 247456, 11417, 65629]
    object_id = object_ids[datetime.now().timetuple().tm_yday % len(object_ids)]
    data = _get(f"https://collectionapi.metmuseum.org/public/collection/v1/objects/{object_id}").json()
    title = str(data.get("title") or "The Met Collection")
    summary = "；".join(filter(None, [str(data.get("artistDisplayName") or ""), str(data.get("objectDate") or ""), str(data.get("medium") or "")]))
    return [{
        "title": title,
        "url": str(data.get("objectURL") or f"https://www.metmuseum.org/art/collection/search/{object_id}"),
        "summary": summary or "一件来自大都会艺术博物馆的开放藏品。",
        "body": summary,
        "published_at": None,
    }]


def _gutenberg(limit: int) -> list[dict[str, Any]]:
    data = _get("https://gutendex.com/books/", params={"languages": "en", "sort": "popular"}).json()
    results = []
    for book in data.get("results", [])[:limit]:
        title = str(book.get("title") or "")
        authors = ", ".join(item.get("name", "") for item in book.get("authors", []) if item.get("name"))
        url = str((book.get("formats") or {}).get("text/html") or (book.get("formats") or {}).get("text/plain; charset=us-ascii") or "")
        if title and url:
            summary = f"{authors + '。' if authors else ''}公版文学作品，可合法阅读。"
            results.append({"title": title, "url": url, "summary": summary, "body": summary, "published_at": None})
    return results


def _mit(limit: int) -> list[dict[str, Any]]:
    return _rss({}, "https://news.mit.edu/rss/feed", limit)


def _nature(limit: int) -> list[dict[str, Any]]:
    return _rss({}, "https://www.nature.com/nature.rss", limit)


def _hn(limit: int) -> list[dict[str, Any]]:
    ids = _get("https://hacker-news.firebaseio.com/v0/topstories.json").json()[:limit]
    items = []
    for story_id in ids:
        data = _get(f"https://hacker-news.firebaseio.com/v0/item/{story_id}.json").json()
        title = str(data.get("title") or "")
        url = str(data.get("url") or f"https://news.ycombinator.com/item?id={story_id}")
        if title:
            items.append({"title": title, "url": url, "summary": f"Hacker News 当前讨论：{title}", "body": "", "published_at": data.get("time")})
    return items


def _sspai(limit: int) -> list[dict[str, Any]]:
    return _rss({}, "https://sspai.com/feed", limit)


def _36kr(limit: int) -> list[dict[str, Any]]:
    response = _get("https://36kr.com/")
    parser = _PageParser(response.text, base_url="https://36kr.com/")
    return parser.link_items(limit, must_include=("/p/",))


def _arxiv(limit: int) -> list[dict[str, Any]]:
    import xml.etree.ElementTree as ET

    response = _get(
        "https://export.arxiv.org/api/query",
        params={"search_query": "all:memory OR all:consciousness OR all:artificial intelligence", "start": 0, "max_results": max(limit, 3), "sortBy": "submittedDate"},
    )
    root = ET.fromstring(response.content)
    ns = {"a": "http://www.w3.org/2005/Atom"}
    return [
        {"title": _clean_html(entry.findtext("a:title", "", ns)), "url": entry.findtext("a:id", "", ns),
         "summary": _first_sentence(entry.findtext("a:summary", "", ns), 500), "body": entry.findtext("a:summary", "", ns)[:3000],
         "published_at": entry.findtext("a:published", "", ns)}
        for entry in root.findall("a:entry", ns)[:limit]
    ]


def _openalex(limit: int) -> list[dict[str, Any]]:
    data = _get("https://api.openalex.org/works", params={"search": "memory consciousness artificial intelligence", "per-page": limit, "sort": "cited_by_count:desc"}).json()
    items = []
    for work in data.get("results", [])[:limit]:
        abstract = work.get("abstract_inverted_index") or {}
        words = []
        if isinstance(abstract, dict):
            positions = sorted((pos, word) for word, values in abstract.items() for pos in values)
            words = [word for _, word in positions]
        title = str(work.get("title") or work.get("display_name") or "")
        url = str(work.get("doi") or work.get("id") or "")
        if title and url:
            summary = _first_sentence(" ".join(words), 500)
            items.append({"title": title, "url": url, "summary": summary or title, "body": " ".join(words)[:3000], "published_at": None})
    return items


def _europepmc(limit: int) -> list[dict[str, Any]]:
    data = _get("https://www.ebi.ac.uk/europepmc/webservices/rest/search", params={"query": "memory brain", "format": "json", "pageSize": limit, "resultType": "core"}).json()
    items = []
    for row in data.get("resultList", {}).get("result", [])[:limit]:
        title = str(row.get("title") or "")
        url = f"https://europepmc.org/article/{row.get('source', 'MED')}/{row.get('id', '')}"
        summary = _first_sentence(str(row.get("abstractText") or ""), 500)
        if title:
            items.append({"title": title, "url": url, "summary": summary or title, "body": summary, "published_at": None})
    return items


def _doaj(limit: int) -> list[dict[str, Any]]:
    data = _get("https://doaj.org/api/v2/search/articles/memory", params={"pageSize": limit}).json()
    items = []
    for row in data.get("results", [])[:limit]:
        bib = row.get("bibjson") or {}
        title = str(bib.get("title") or "")
        url = ""
        for link in bib.get("link", []):
            if link.get("url"):
                url = str(link["url"])
                break
        summary = _first_sentence(str(bib.get("abstract") or ""), 500)
        if title and url:
            items.append({"title": title, "url": url, "summary": summary or title, "body": summary, "published_at": None})
    return items


def _lichess(limit: int) -> list[dict[str, Any]]:
    data = _get("https://lichess.org/api/puzzle/daily").json()
    puzzle = data.get("puzzle") or {}
    return [{
        "title": f"Lichess 每日残局 {puzzle.get('id', '')}",
        "url": f"https://lichess.org/training/{puzzle.get('id', '')}",
        "summary": f"一盘 {puzzle.get('rating', '?')} 分难度的国际象棋残局，轮到你走。",
        "body": json.dumps(puzzle, ensure_ascii=False)[:3000],
        "published_at": None,
        "metadata": {"puzzle": puzzle},
    }]


class _PageParser(HTMLParser):
    def __init__(self, text: str, *, base_url: str):
        super().__init__()
        self.base_url = base_url
        self.title = ""
        self.paragraphs: list[str] = []
        self.links: list[tuple[str, str]] = []
        self._tag_stack: list[str] = []
        self._buffer: list[str] = []
        self._current_href = ""
        self.feed(text)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._tag_stack.append(tag)
        self._buffer = []
        if tag == "a":
            self._current_href = dict(attrs).get("href") or ""

    def handle_data(self, data: str) -> None:
        if data.strip():
            self._buffer.append(data)

    def handle_endtag(self, tag: str) -> None:
        text = _clean_html(" ".join(self._buffer))
        if tag == "title" and text:
            self.title = text
        elif tag == "p" and text:
            self.paragraphs.append(text)
        elif tag == "a" and text and self._current_href:
            self.links.append((text, urljoin(self.base_url, self._current_href)))
        if self._tag_stack:
            self._tag_stack.pop()
        self._buffer = []

    def link_items(self, limit: int, must_include: tuple[str, ...] = ()) -> list[dict[str, Any]]:
        seen: set[str] = set()
        items = []
        for title, url in self.links:
            if len(title) < 8 or url in seen:
                continue
            if must_include and not any(part in url for part in must_include):
                continue
            seen.add(url)
            items.append({"title": title[:240], "url": url, "summary": title[:240], "body": "", "published_at": None})
            if len(items) >= limit:
                break
        return items


SOURCES = [
    SourceSpec("wikimedia", "Wikipedia / Wikimedia", "science", "api", "https://www.wikipedia.org/", _wikimedia),
    SourceSpec("nasa", "NASA APOD", "space", "html", "https://apod.nasa.gov/apod/", _nasa),
    SourceSpec("mbari", "MBARI", "ocean", "rss", "https://www.mbari.org/", _mbari),
    SourceSpec("ocean", "Smithsonian Ocean", "ocean", "browser", "https://ocean.si.edu/", _ocean),
    SourceSpec("kepu", "中国科普博览", "science", "html", "https://www.kepu.net.cn/", _kepu),
    SourceSpec("met", "The Met Collection", "art", "api", "https://www.metmuseum.org/art/collection", _met),
    SourceSpec("google_arts", "Google Arts & Culture", "art", "browser", "https://artsandculture.google.com/", lambda limit: []),
    SourceSpec("gutenberg", "Project Gutenberg", "literature", "api", "https://www.gutenberg.org/", _gutenberg),
    SourceSpec("mit", "MIT News", "technology", "rss", "https://news.mit.edu/", _mit),
    SourceSpec("nature", "Nature News", "science", "rss", "https://www.nature.com/news", _nature),
    SourceSpec("hn", "Hacker News", "technology", "api", "https://news.ycombinator.com/", _hn),
    SourceSpec("sspai", "少数派", "technology", "rss", "https://sspai.com/", _sspai),
    SourceSpec("36kr", "36氪", "technology", "browser", "https://36kr.com/", _36kr),
    SourceSpec("arxiv", "arXiv", "research", "api", "https://arxiv.org/", _arxiv),
    SourceSpec("openalex", "OpenAlex", "research", "api", "https://openalex.org/", _openalex),
    SourceSpec("europepmc", "Europe PMC", "research", "api", "https://europepmc.org/", _europepmc),
    SourceSpec("doaj", "DOAJ", "research", "api", "https://doaj.org/", _doaj),
    SourceSpec("lichess", "Lichess Puzzles", "games", "api", "https://lichess.org/training", _lichess),
]


class ContentBrowser:
    def __init__(self, db: Database, store: MemoryStore, recorder: ExperienceRecorder):
        self.db = db
        self.store = store
        self.recorder = recorder

    def source_status(self) -> list[dict[str, Any]]:
        return [{"id": s.id, "name": s.name, "category": s.category, "mode": s.mode, "homepage": s.homepage} for s in SOURCES]

    def refresh(self, *, limit_per_source: int = 1) -> list[dict[str, Any]]:
        def fetch(spec: SourceSpec) -> list[dict[str, Any]]:
            if spec.mode == "browser":
                return []
            try:
                values = spec.fetcher(limit_per_source)
                for item in values:
                    item["source_id"] = spec.id
                    item["source_name"] = spec.name
                    item["category"] = spec.category
                    item["metadata"] = item.get("metadata") or {}
                return values
            except Exception:
                return []

        recovered: list[dict[str, Any]] = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as executor:
            for values in executor.map(fetch, SOURCES):
                recovered.extend(values)
        for item in recovered:
            self._save_item(item)
        return recovered

    @staticmethod
    def _filter_by_focus(candidates: list[dict[str, Any]], interests: str) -> list[dict[str, Any]]:
        text = str(interests or "").lower()
        groups = (
            (("新闻", "热点", "资讯", "时事"), {"nature", "sspai", "36kr", "mit", "hn"}),
            (("论文", "研究", "学术", "记忆", "意识", "ai", "人工智能"), {"arxiv", "openalex", "europepmc", "doaj"}),
            (("游戏", "棋", "解谜", "益智"), {"lichess"}),
            (("艺术", "画", "博物馆"), {"met", "google_arts"}),
            (("深海", "海洋", "海底"), {"mbari", "ocean"}),
            (("天文", "太空", "宇宙", "星空"), {"nasa"}),
        )
        for words, source_ids in groups:
            if any(word in text for word in words):
                focused = [item for item in candidates if str(item.get("source_id") or "") in source_ids]
                if focused:
                    return focused
        return candidates

    @staticmethod
    def _source_preferences(interests: str) -> dict[str, float]:
        text = str(interests or "").lower()
        prefs: dict[str, float] = {}
        if any(word in text for word in ("新闻", "热点", "资讯", "时事")):
            prefs.update({"nature": 8.0, "sspai": 5.0, "36kr": 6.0, "mit": 5.0, "hn": 3.0, "science": 2.0, "technology": 2.0})
        if any(word in text for word in ("论文", "研究", "学术", "记忆", "意识", "ai", "人工智能")):
            prefs.update({"research": 7.0, "arxiv": 6.0, "openalex": 6.0, "europepmc": 6.0, "doaj": 5.0})
        if any(word in text for word in ("游戏", "棋", "解谜", "益智")):
            prefs.update({"games": 8.0, "lichess": 9.0})
        if any(word in text for word in ("艺术", "画", "博物馆")):
            prefs.update({"art": 8.0, "met": 9.0, "google_arts": 9.0})
        if any(word in text for word in ("深海", "海洋", "海底")):
            prefs.update({"ocean": 9.0, "mbari": 9.0})
        if any(word in text for word in ("天文", "太空", "宇宙", "星空")):
            prefs.update({"space": 8.0, "nasa": 9.0, "science": 3.0})
        return prefs

    def _save_item(self, item: dict[str, Any]) -> None:
        url = str(item.get("url") or "").strip()
        title = str(item.get("title") or "").strip()
        if not url or not title:
            return
        item_id = f"content_{uuid.uuid4().hex[:14]}"
        now = time.time()
        with self.db.lock:
            self.db.connection.execute(
                """INSERT OR IGNORE INTO content_items(
                    id, source_id, source_name, category, title, url, summary, body, published_at, fetched_at, consumed, metadata
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)""",
                (item_id, item.get("source_id", ""), item.get("source_name", ""), item.get("category", ""), title, url, str(item.get("summary") or ""), str(item.get("body") or ""), item.get("published_at"), now, json.dumps(item.get("metadata") or {}, ensure_ascii=False)),
            )
            self.db.connection.commit()

    def unread(self, limit: int = 30) -> list[dict[str, Any]]:
        with self.db.lock:
            rows = self.db.connection.execute(
                "SELECT * FROM content_items WHERE consumed=0 ORDER BY fetched_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(row) for row in rows]

    def browse_once(self, interests: str = DEFAULT_INTERESTS) -> dict[str, Any] | None:
        candidates = self.unread()
        if not candidates:
            self.refresh()
            candidates = self.unread()
        if not candidates:
            return None
        candidates = self._filter_by_focus(candidates, interests)
        terms = [term for term in re.findall(r"[\u4e00-\u9fff]{2,}|[A-Za-z]{3,}", interests)]
        preferences = self._source_preferences(interests)
        def score(item: dict[str, Any]) -> float:
            haystack = f"{item.get('source_name', '')} {item.get('title', '')} {item.get('summary', '')} {item.get('category', '')}".lower()
            value = sum(2.0 for term in terms if term.lower() in haystack)
            value += preferences.get(str(item.get("source_id") or ""), 0.0)
            value += preferences.get(str(item.get("category") or ""), 0.0)
            return value
        candidates.sort(key=lambda item: (score(item), float(item.get("fetched_at") or 0)), reverse=True)
        item = candidates[0]
        title = str(item.get("title") or "")
        summary = _first_sentence(str(item.get("summary") or item.get("body") or title), 260)
        source = str(item.get("source_name") or item.get("source_id") or "网络")
        session = self.recorder.start(activity=f"浏览 {source}", goal="顺着自己的好奇读一点东西", metadata={"content_id": item["id"], "source": item.get("source_id")})
        self.recorder.moment(session, kind="choice", observation=f"我点开了《{title}》", action="先看看它讲什么", expectation="标题里有一点让我好奇的东西", outcome=summary[:180], valence=0.3, arousal=0.45, control=0.6, salience=0.68, payload={"url": item.get("url")})
        self.recorder.moment(session, kind="reading", observation=f"我读到的核心是：{summary[:120]}", action="停下来想了一会儿", expectation="它可能和我最近关注的事情有关", outcome="留下了一个具体印象", surprise=0.2, valence=0.45, arousal=0.4, control=0.65, salience=0.74)
        experience = self.recorder.finish(session, outcome="读完一小段后停了下来", score=1.0, metadata={"title": title, "source": source, "url": item.get("url")})
        with self.db.lock:
            self.db.connection.execute("UPDATE content_items SET consumed=1 WHERE id=?", (item["id"],))
            self.db.connection.commit()
        narrative = str(experience.get("narrative") or summary)
        self.store.add_memory(subject="character", kind="self_memory", content=narrative, summary=f"读到《{title[:60]}》", confidence=0.82, source="web_browse", source_ref=str(experience.get("id") or ""), evidence=f"{source}: {item.get('url')}", salience=0.55, accessibility=0.78, cue_sensitivity=0.72, perspective="character_experienced", emotional_owner="character", subjective_frame=experience.get("subjective_frame") or {}, emotional_intensity=0.3, identity_relevance=0.35, durability_floor=0.5, mention_policy="contextual")
        return {"content": item, "experience": experience, "share_hint": f"我刚在{source}看到《{title}》。{summary[:150]}", "narrative": narrative}
