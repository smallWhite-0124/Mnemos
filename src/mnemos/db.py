from __future__ import annotations

import sqlite3
import threading
from pathlib import Path


SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS agent_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    energy REAL NOT NULL DEFAULT 0.7,
    mood REAL NOT NULL DEFAULT 0.0,
    attention TEXT NOT NULL DEFAULT 'self',
    social_battery REAL NOT NULL DEFAULT 0.8,
    activity TEXT NOT NULL DEFAULT 'idle',
    last_user_contact REAL,
    last_updated REAL NOT NULL,
    metadata TEXT
);

CREATE TABLE IF NOT EXISTS relationship_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    familiarity REAL NOT NULL DEFAULT 0.2,
    trust REAL NOT NULL DEFAULT 0.4,
    ease REAL NOT NULL DEFAULT 0.3,
    summary TEXT,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS inner_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    preoccupation TEXT,
    unspoken_thought TEXT,
    emotional_residue TEXT,
    afterimage TEXT,
    last_intent TEXT,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS life_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    current_activity TEXT,
    current_project TEXT,
    last_tick REAL NOT NULL DEFAULT 0,
    last_event_at REAL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS life_events (
    id TEXT PRIMARY KEY,
    ts REAL NOT NULL,
    activity TEXT NOT NULL,
    content TEXT NOT NULL,
    salience REAL NOT NULL DEFAULT 0.5,
    shared INTEGER NOT NULL DEFAULT 0,
    shared_at REAL,
    metadata TEXT
);

CREATE INDEX IF NOT EXISTS idx_life_events_unshared
    ON life_events(shared, ts DESC);

CREATE TABLE IF NOT EXISTS experience_sessions (
    id TEXT PRIMARY KEY,
    activity TEXT NOT NULL,
    goal TEXT,
    started_at REAL NOT NULL,
    ended_at REAL,
    outcome TEXT,
    score REAL,
    narrative TEXT,
    subjective_frame TEXT,
    metadata TEXT
);

CREATE TABLE IF NOT EXISTS experience_moments (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    ts REAL NOT NULL,
    kind TEXT NOT NULL,
    observation TEXT,
    action TEXT,
    expectation TEXT,
    outcome TEXT,
    surprise REAL NOT NULL DEFAULT 0,
    valence REAL NOT NULL DEFAULT 0,
    arousal REAL NOT NULL DEFAULT 0,
    control REAL NOT NULL DEFAULT 0.5,
    salience REAL NOT NULL DEFAULT 0.5,
    payload TEXT,
    FOREIGN KEY(session_id) REFERENCES experience_sessions(id)
);

CREATE INDEX IF NOT EXISTS idx_experience_moments_session
    ON experience_moments(session_id, ts);

CREATE TABLE IF NOT EXISTS content_items (
    id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL,
    source_name TEXT NOT NULL,
    category TEXT NOT NULL,
    title TEXT NOT NULL,
    url TEXT NOT NULL,
    summary TEXT,
    body TEXT,
    published_at REAL,
    fetched_at REAL NOT NULL,
    consumed INTEGER NOT NULL DEFAULT 0,
    metadata TEXT,
    UNIQUE(source_id, url)
);

CREATE INDEX IF NOT EXISTS idx_content_items_unread
    ON content_items(consumed, fetched_at DESC);

CREATE TABLE IF NOT EXISTS memories (
    id TEXT PRIMARY KEY,
    subject TEXT NOT NULL,
    kind TEXT NOT NULL,
    content TEXT NOT NULL,
    summary TEXT NOT NULL,
    entities TEXT,
    confidence REAL NOT NULL DEFAULT 0.7
        CHECK (confidence >= 0.0 AND confidence <= 1.0),
    sensitivity TEXT NOT NULL DEFAULT 'normal',
    source TEXT NOT NULL,
    source_ref TEXT,
    evidence TEXT,
    encoding_strength REAL NOT NULL DEFAULT 0.7
        CHECK (encoding_strength >= 0.0 AND encoding_strength <= 1.0),
    salience REAL NOT NULL DEFAULT 0.5
        CHECK (salience >= 0.0 AND salience <= 1.0),
    accessibility REAL NOT NULL DEFAULT 0.7
        CHECK (accessibility >= 0.0 AND accessibility <= 1.0),
    cue_sensitivity REAL NOT NULL DEFAULT 0.6
        CHECK (cue_sensitivity >= 0.0 AND cue_sensitivity <= 1.0),
    perspective TEXT NOT NULL DEFAULT 'user_reported'
        CHECK (perspective IN ('character_experienced', 'shared_experienced', 'user_reported')),
    emotional_owner TEXT NOT NULL DEFAULT 'user'
        CHECK (emotional_owner IN ('character', 'user', 'shared')),
    subjective_frame TEXT,
    emotional_intensity REAL NOT NULL DEFAULT 0.3
        CHECK (emotional_intensity >= 0.0 AND emotional_intensity <= 1.0),
    identity_relevance REAL NOT NULL DEFAULT 0.3
        CHECK (identity_relevance >= 0.0 AND identity_relevance <= 1.0),
    durability_floor REAL NOT NULL DEFAULT 0.05
        CHECK (durability_floor >= 0.0 AND durability_floor <= 1.0),
    rehearsal_count INTEGER NOT NULL DEFAULT 0,
    mention_policy TEXT NOT NULL DEFAULT 'contextual'
        CHECK (mention_policy IN ('free', 'contextual', 'cue_only', 'never_proactive')),
    detail_level TEXT NOT NULL DEFAULT 'standard'
        CHECK (detail_level IN ('gist', 'standard', 'detailed')),
    last_cue_recovered REAL,
    pinned INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'archived', 'superseded', 'deleted')),
    superseded_by TEXT,
    created_at REAL NOT NULL,
    observed_at REAL,
    updated_at REAL NOT NULL,
    valid_from REAL,
    valid_until REAL,
    last_recalled REAL,
    last_decayed REAL,
    archived_at REAL,
    confirmed_count INTEGER NOT NULL DEFAULT 0,
    contradicted_count INTEGER NOT NULL DEFAULT 0,
    embedding_model TEXT,
    embedding BLOB,
    metadata TEXT
);

CREATE INDEX IF NOT EXISTS idx_mem_subject ON memories(subject);
CREATE INDEX IF NOT EXISTS idx_mem_kind ON memories(kind);
CREATE INDEX IF NOT EXISTS idx_mem_status ON memories(status);
CREATE INDEX IF NOT EXISTS idx_mem_accessibility ON memories(accessibility);

CREATE TABLE IF NOT EXISTS profile_snapshots (
    id TEXT PRIMARY KEY,
    version INTEGER NOT NULL,
    content TEXT NOT NULL,
    source_ids TEXT,
    created_at REAL NOT NULL,
    active INTEGER NOT NULL DEFAULT 1
);

CREATE INDEX IF NOT EXISTS idx_profile_snapshots_active
    ON profile_snapshots(active, version DESC);

CREATE TABLE IF NOT EXISTS memory_links (
    src TEXT NOT NULL,
    dst TEXT NOT NULL,
    weight REAL NOT NULL DEFAULT 0.5,
    co_access_count INTEGER NOT NULL DEFAULT 1,
    created_at REAL NOT NULL,
    PRIMARY KEY (src, dst)
);

CREATE TABLE IF NOT EXISTS dialog_turns (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at REAL NOT NULL,
    token_estimate INTEGER,
    consolidated INTEGER NOT NULL DEFAULT 0,
    cold_archived_at REAL,
    retention_until REAL,
    embedding_model TEXT,
    embedding BLOB,
    metadata TEXT
);

CREATE INDEX IF NOT EXISTS idx_turns_consolidated
    ON dialog_turns(consolidated, created_at);
CREATE INDEX IF NOT EXISTS idx_turns_retention
    ON dialog_turns(retention_until);

CREATE TABLE IF NOT EXISTS open_loops (
    id TEXT PRIMARY KEY,
    content TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'due', 'resolved', 'dropped')),
    confidence REAL NOT NULL DEFAULT 0.7,
    source_ref TEXT,
    created_at REAL NOT NULL,
    due_at REAL,
    last_discussed_at REAL,
    last_triggered_at REAL,
    trigger_count INTEGER NOT NULL DEFAULT 0,
    metadata TEXT
);

CREATE INDEX IF NOT EXISTS idx_open_loops_status
    ON open_loops(status, due_at);

CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE,
    payload TEXT,
    state TEXT NOT NULL DEFAULT 'pending',
    attempts INTEGER NOT NULL DEFAULT 0,
    leased_until REAL,
    next_run_at REAL,
    last_error TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS proactive_events (
    id TEXT PRIMARY KEY,
    ts REAL NOT NULL,
    kind TEXT NOT NULL,
    reason TEXT NOT NULL,
    evidence_json TEXT,
    score REAL,
    shown INTEGER NOT NULL DEFAULT 0,
    clicked INTEGER NOT NULL DEFAULT 0,
    dismissed INTEGER NOT NULL DEFAULT 0,
    user_responded INTEGER NOT NULL DEFAULT 0,
    metadata TEXT
);

CREATE TABLE IF NOT EXISTS context_audit (
    id TEXT PRIMARY KEY,
    trace_id TEXT NOT NULL,
    ts REAL NOT NULL,
    memory_ids TEXT,
    memory_summaries TEXT,
    token_estimate INTEGER,
    purpose TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS consolidation_log (
    id TEXT PRIMARY KEY,
    ts REAL NOT NULL,
    input_tokens INTEGER,
    output_tokens INTEGER,
    added INTEGER DEFAULT 0,
    merged INTEGER DEFAULT 0,
    superseded INTEGER DEFAULT 0,
    discarded INTEGER DEFAULT 0,
    error TEXT,
    detail TEXT
);
"""


MEMORY_FTS = """
CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
    summary,
    content,
    entities,
    content='memories',
    content_rowid='rowid',
    tokenize='trigram'
);

CREATE TRIGGER IF NOT EXISTS memories_ai AFTER INSERT ON memories BEGIN
    INSERT INTO memories_fts(rowid, summary, content, entities)
    VALUES (new.rowid, new.summary, new.content, new.entities);
END;

CREATE TRIGGER IF NOT EXISTS memories_ad AFTER DELETE ON memories BEGIN
    INSERT INTO memories_fts(memories_fts, rowid, summary, content, entities)
    VALUES ('delete', old.rowid, old.summary, old.content, old.entities);
END;

CREATE TRIGGER IF NOT EXISTS memories_au AFTER UPDATE ON memories BEGIN
    INSERT INTO memories_fts(memories_fts, rowid, summary, content, entities)
    VALUES ('delete', old.rowid, old.summary, old.content, old.entities);
    INSERT INTO memories_fts(rowid, summary, content, entities)
    VALUES (new.rowid, new.summary, new.content, new.entities);
END;
"""


DIALOG_FTS = """
CREATE VIRTUAL TABLE IF NOT EXISTS dialog_turns_fts USING fts5(
    content,
    content='dialog_turns',
    content_rowid='rowid',
    tokenize='trigram'
);

CREATE TRIGGER IF NOT EXISTS dialog_turns_ai AFTER INSERT ON dialog_turns BEGIN
    INSERT INTO dialog_turns_fts(rowid, content)
    VALUES (new.rowid, new.content);
END;

CREATE TRIGGER IF NOT EXISTS dialog_turns_ad AFTER DELETE ON dialog_turns BEGIN
    INSERT INTO dialog_turns_fts(dialog_turns_fts, rowid, content)
    VALUES ('delete', old.rowid, old.content);
END;

CREATE TRIGGER IF NOT EXISTS dialog_turns_au AFTER UPDATE ON dialog_turns BEGIN
    INSERT INTO dialog_turns_fts(dialog_turns_fts, rowid, content)
    VALUES ('delete', old.rowid, old.content);
    INSERT INTO dialog_turns_fts(rowid, content)
    VALUES (new.rowid, new.content);
END;
"""


class Database:
    """Single-process SQLite access with one connection and a write lock."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(
            str(self.path),
            check_same_thread=False,
            timeout=10,
        )
        self.connection.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        self.fts_tokenizer = "trigram"
        self.closed = False

    def initialize(self) -> None:
        with self.lock:
            self.connection.execute("PRAGMA journal_mode=WAL")
            self.connection.execute("PRAGMA synchronous=NORMAL")
            self.connection.execute("PRAGMA foreign_keys=ON")
            self.connection.executescript(SCHEMA)
            self._ensure_column("memories", "last_decayed", "REAL")
            self._ensure_column("memories", "archived_at", "REAL")
            self._create_fts("memories_fts", MEMORY_FTS)
            self._create_fts("dialog_turns_fts", DIALOG_FTS)
            self.connection.execute(
                "INSERT OR REPLACE INTO schema_meta(key, value) VALUES ('version', '1')"
            )
            self.connection.commit()

    def _ensure_column(self, table: str, column: str, definition: str) -> None:
        columns = {
            row[1] for row in self.connection.execute(f"PRAGMA table_info({table})")
        }
        if column not in columns:
            self.connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

    def _create_fts(self, table: str, script: str) -> None:
        try:
            self.connection.executescript(script)
            self.fts_tokenizer = "trigram"
        except sqlite3.OperationalError:
            # Older SQLite builds without trigram support still get lexical search.
            self.fts_tokenizer = "unicode61"
            fallback = script.replace(", tokenize='trigram'", "")
            tables = {
                row[0]
                for row in self.connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            if table in tables:
                self.connection.execute(f"DROP TABLE {table}")
            self.connection.executescript(fallback)

    def close(self) -> None:
        with self.lock:
            self.closed = True
            self.connection.close()