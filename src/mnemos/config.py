from __future__ import annotations

import os
import stat
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[2]


@dataclass(slots=True)
class Config:
    root_dir: Path
    data_dir: Path
    character_file: Path
    log_level: str
    server_host: str
    server_port: int
    llm_mode: str
    llm_base_url: str
    llm_model: str
    llm_api_key_env: str
    llm_temperature: float
    llm_max_tokens: int
    llm_timeout: float
    ambient_top_k: int
    explicit_top_k: int
    cold_top_k: int
    profile_max_items: int
    cold_archive_days: int
    proactive_level: str
    quiet_hours: tuple[str, str]
    window_width: int
    window_height: int
    transparent: bool
    on_top: bool
    frameless: bool
    avatar_mode: str
    avatar_model_url: str
    embedding_enabled: bool
    embedding_backend: str
    embedding_model: str
    embedding_dim: int
    embedding_query_prefix: str
    embedding_cache_dir: Path
    embedding_hf_endpoint: str
    perception_enabled: bool
    perception_blocklist: tuple[str, ...]
    raw: dict[str, Any]

    @property
    def database_path(self) -> Path:
        return self.data_dir / "mnemos.db"

    @property
    def api_key(self) -> str | None:
        value = os.getenv(self.llm_api_key_env, "").strip()
        return value or None

    @property
    def effective_llm_mode(self) -> str:
        if self.llm_mode == "auto":
            return "deepseek" if self.api_key else "mock"
        return self.llm_mode


def _resolve(root: Path, value: str | os.PathLike[str]) -> Path:
    path = Path(value).expanduser()
    return path if path.is_absolute() else (root / path).resolve()


def _load_dotenv(path: Path) -> None:
    """Load a tiny KEY=VALUE .env file without an extra dependency."""
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def save_api_key(
    api_key: str,
    env_name: str = "DEEPSEEK_API_KEY",
    env_path: str | Path | None = None,
) -> Path:
    """Persist one API key to .env without returning or logging its value."""
    path = Path(env_path) if env_path else PROJECT_ROOT / ".env"
    path.parent.mkdir(parents=True, exist_ok=True)
    key = str(api_key).strip()
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    output: list[str] = []
    replaced = False
    for line in lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            name, _ = stripped.split("=", 1)
            if name.strip() == env_name:
                if key and not replaced:
                    output.append(f"{env_name}={key}")
                    replaced = True
                continue
        output.append(line)
    if key and not replaced:
        output.append(f"{env_name}={key}")
    path.write_text("\n".join(output).rstrip() + "\n", encoding="utf-8")
    try:
        path.chmod(stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass
    if key:
        os.environ[env_name] = key
    else:
        os.environ.pop(env_name, None)
    return path


def load_config(path: str | Path | None = None) -> Config:
    _load_dotenv(PROJECT_ROOT / ".env")
    config_path = Path(path) if path else Path(os.getenv("MNEMOS_CONFIG", PROJECT_ROOT / "config.toml"))
    config_path = config_path.expanduser().resolve()
    raw: dict[str, Any] = {}
    if config_path.exists():
        with config_path.open("rb") as handle:
            raw = tomllib.load(handle)

    app = raw.get("app", {})
    server = raw.get("server", {})
    llm = raw.get("llm", {})
    memory = raw.get("memory", {})
    presence = raw.get("presence", {})
    ui = raw.get("ui", {})
    avatar = raw.get("avatar", {})
    embedding = raw.get("embedding", {})
    perception = raw.get("perception", {})

    data_dir = _resolve(PROJECT_ROOT, app.get("data_dir", "data"))
    character_file = _resolve(PROJECT_ROOT, app.get("character_file", "character.yaml"))
    data_dir.mkdir(parents=True, exist_ok=True)

    quiet_hours_raw = presence.get("quiet_hours", ["23:30", "08:00"])
    quiet_hours = (str(quiet_hours_raw[0]), str(quiet_hours_raw[1]))

    return Config(
        root_dir=PROJECT_ROOT,
        data_dir=data_dir,
        character_file=character_file,
        log_level=str(app.get("log_level", "INFO")),
        server_host=str(server.get("host", "127.0.0.1")),
        server_port=int(server.get("port", 8765)),
        llm_mode=str(llm.get("mode", "auto")),
        llm_base_url=str(llm.get("base_url", "https://api.deepseek.com/v1")),
        llm_model=str(llm.get("model", "deepseek-chat")),
        llm_api_key_env=str(llm.get("api_key_env", "DEEPSEEK_API_KEY")),
        llm_temperature=float(llm.get("temperature", 0.8)),
        llm_max_tokens=int(llm.get("max_output_tokens", 700)),
        llm_timeout=float(llm.get("request_timeout_seconds", 40)),
        ambient_top_k=int(memory.get("ambient_top_k", 3)),
        explicit_top_k=int(memory.get("explicit_top_k", 10)),
        cold_top_k=int(memory.get("cold_top_k", 8)),
        profile_max_items=int(memory.get("profile_max_items", 20)),
        cold_archive_days=int(memory.get("cold_archive_days", 365)),
        proactive_level=str(presence.get("proactive_level", "balanced")),
        quiet_hours=quiet_hours,
        window_width=int(ui.get("window_width", 430)),
        window_height=int(ui.get("window_height", 680)),
        transparent=bool(ui.get("transparent", True)),
        on_top=bool(ui.get("on_top", True)),
        frameless=bool(ui.get("frameless", True)),
        avatar_mode=str(avatar.get("mode", "live2d")),
        avatar_model_url=str(
            avatar.get(
                "model_url",
                "/assets/live2d/whale/model/c_0120.model3.json",
            )
        ),
        embedding_enabled=(
            os.getenv("MNEMOS_EMBEDDING_ENABLED", "").strip() != "0"
            and bool(embedding.get("enabled", True))
        ),
        embedding_backend=str(embedding.get("backend", "fastembed")),
        embedding_model=str(embedding.get("model", "BAAI/bge-small-zh-v1.5")),
        embedding_dim=int(embedding.get("dim", 512)),
        embedding_query_prefix=str(
            embedding.get("query_prefix", "为这个句子生成表示以用于检索相关文章：")
        ),
        embedding_cache_dir=_resolve(
            PROJECT_ROOT, embedding.get("cache_dir", "data/models/fastembed")
        ),
        embedding_hf_endpoint=str(
            embedding.get("hf_endpoint", "https://hf-mirror.com")
        ),
        perception_enabled=bool(perception.get("enabled", False)),
        perception_blocklist=tuple(str(item) for item in perception.get("blocklist", [])),
        raw=raw,
    )