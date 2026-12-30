"""Tiny SQLite layer. Calls are short, so they run inline under a lock (WAL mode)."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from typing import Any

from .settings import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL, pw_hash TEXT NOT NULL, created_at REAL);
CREATE TABLE IF NOT EXISTS sessions (
  token TEXT PRIMARY KEY, user_id INTEGER NOT NULL, expires_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS hosts (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, address TEXT NOT NULL,
  transport TEXT NOT NULL DEFAULT 'winrm', port INTEGER, username TEXT,
  secret_enc TEXT, ssh_key_enc TEXT, auth TEXT NOT NULL DEFAULT 'negotiate',
  use_ssl INTEGER NOT NULL DEFAULT 1, verify_cert INTEGER NOT NULL DEFAULT 1,
  shell TEXT NOT NULL DEFAULT 'powershell', tags TEXT NOT NULL DEFAULT '', notes TEXT NOT NULL DEFAULT '',
  default_mode TEXT, last_info TEXT, host_key TEXT, configuration_name TEXT, created_at REAL);
CREATE TABLE IF NOT EXISTS mcp_servers (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, transport TEXT NOT NULL,
  command TEXT, args TEXT NOT NULL DEFAULT '[]', env_enc TEXT, url TEXT, headers_enc TEXT,
  enabled INTEGER NOT NULL DEFAULT 1, created_at REAL);
CREATE TABLE IF NOT EXISTS conversations (
  id INTEGER PRIMARY KEY, title TEXT NOT NULL, model TEXT NOT NULL, mode TEXT NOT NULL,
  host_id INTEGER, created_at REAL, updated_at REAL);
CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY, conversation_id INTEGER NOT NULL, role TEXT NOT NULL,
  content TEXT NOT NULL, meta TEXT, created_at REAL);
CREATE INDEX IF NOT EXISTS ix_messages_conv ON messages(conversation_id, id);
CREATE TABLE IF NOT EXISTS attachments (
  id TEXT PRIMARY KEY, owner_id INTEGER NOT NULL, conversation_id INTEGER, name TEXT NOT NULL, mime TEXT NOT NULL,
  kind TEXT NOT NULL, size INTEGER NOT NULL, data BLOB NOT NULL, text TEXT, pages INTEGER, cost INTEGER NOT NULL,
  created_at REAL);
CREATE INDEX IF NOT EXISTS ix_attachments_conv ON attachments(conversation_id);
CREATE TABLE IF NOT EXISTS attachment_pages (
  attachment_id TEXT NOT NULL REFERENCES attachments(id) ON DELETE CASCADE, page INTEGER NOT NULL, data BLOB NOT NULL,
  PRIMARY KEY (attachment_id, page));
-- Messages sent while the agent was working and not read by it yet. held: they wait for the engineer to send
-- them (the turn was stopped or failed, or Tether restarted), and are never picked up on their own.
CREATE TABLE IF NOT EXISTS queued_messages (
  id INTEGER PRIMARY KEY, conversation_id INTEGER NOT NULL, username TEXT NOT NULL, text TEXT NOT NULL,
  files TEXT NOT NULL DEFAULT '[]', held INTEGER NOT NULL DEFAULT 0, created_at REAL);
CREATE INDEX IF NOT EXISTS ix_queued_conv ON queued_messages(conversation_id, id);
CREATE TABLE IF NOT EXISTS audit (
  id INTEGER PRIMARY KEY, ts REAL NOT NULL, username TEXT, conversation_id INTEGER,
  host TEXT, tool TEXT NOT NULL, command TEXT, risk TEXT, decision TEXT NOT NULL,
  ok INTEGER, duration_ms INTEGER, output TEXT);
CREATE INDEX IF NOT EXISTS ix_audit_ts ON audit(ts);
CREATE TABLE IF NOT EXISTS usage (
  id INTEGER PRIMARY KEY, ts REAL NOT NULL, conversation_id INTEGER, model TEXT,
  input_tokens INTEGER, output_tokens INTEGER);
CREATE TABLE IF NOT EXISTS provider_connections (
  id INTEGER PRIMARY KEY, owner_id INTEGER, kind TEXT NOT NULL, label TEXT, secret_enc TEXT, base_url TEXT,
  meta TEXT, created_at REAL, updated_at REAL);
CREATE TABLE IF NOT EXISTS workflows (
  id INTEGER PRIMARY KEY, slug TEXT UNIQUE NOT NULL, name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
  category TEXT NOT NULL DEFAULT 'General', prompt TEXT NOT NULL, requires_host INTEGER NOT NULL DEFAULT 1,
  args_hint TEXT NOT NULL DEFAULT '', default_mode TEXT, builtin INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS resume_keys (
  host_id INTEGER PRIMARY KEY, key_hash TEXT UNIQUE NOT NULL, created_by TEXT NOT NULL,
  started_at REAL NOT NULL, last_seen REAL NOT NULL);
"""

_lock = threading.RLock()
_conn: sqlite3.Connection | None = None


def conn() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        _conn = sqlite3.connect(settings.db_path, check_same_thread=False, isolation_level=None)
        _conn.row_factory = sqlite3.Row
        _conn.execute("PRAGMA journal_mode=WAL")
        _conn.execute("PRAGMA foreign_keys=ON")
        _conn.executescript(SCHEMA)
        _migrate(_conn)
    return _conn


# Columns added after the first release: (table, column, definition)
MIGRATIONS = [
    ("mcp_servers", "auth_type", "TEXT NOT NULL DEFAULT 'none'"),  # none | headers | oauth
    ("mcp_servers", "oauth_client_id", "TEXT"),
    ("mcp_servers", "oauth_client_secret_enc", "TEXT"),
    ("mcp_servers", "oauth_scope", "TEXT"),
    ("mcp_servers", "oauth_state_enc", "TEXT"),  # encrypted JSON: tokens + registered client
    ("hosts", "last_seen", "REAL"),
    ("users", "totp_secret_enc", "TEXT"),
    # Multi-user. Accounts that existed before roles were added become admins.
    ("users", "role", "TEXT NOT NULL DEFAULT 'admin'"),
    ("users", "display_name", "TEXT"),
    ("users", "disabled", "INTEGER NOT NULL DEFAULT 0"),
    ("users", "must_change_password", "INTEGER NOT NULL DEFAULT 0"),
    ("users", "last_login", "REAL"),
    ("users", "created_by", "TEXT"),
    ("conversations", "created_by", "TEXT"),
    ("users", "entra_oid", "TEXT"),
    ("sessions", "method", "TEXT NOT NULL DEFAULT 'password'"),
    # Hatz models search on almost every turn whenever the tool is offered, so it is opt-in per chat.
    ("conversations", "web_search", "INTEGER NOT NULL DEFAULT 0"),
    # Per-user ownership: chats, connect-back sessions and personal MCP servers belong to one person.
    ("conversations", "owner_id", "INTEGER"),
    ("conversations", "connection_id", "INTEGER"),
    ("hosts", "owner_id", "INTEGER"),
    ("mcp_servers", "owner_id", "INTEGER"),  # NULL = shared (admin-managed)
    ("usage", "user_id", "INTEGER"),
    ("usage", "provider", "TEXT"),
    # Parts of input_tokens: read from the provider's prompt cache, and written to it.
    ("usage", "cached_tokens", "INTEGER NOT NULL DEFAULT 0"),
    ("usage", "cache_write_tokens", "INTEGER NOT NULL DEFAULT 0"),
    # Several servers per chat (JSON list of host ids); host_id stays the first of them, the default target.
    ("conversations", "host_ids", "TEXT"),
    # Compaction: a summary of the first summary_count messages stands in for them when the model is called.
    ("conversations", "summary", "TEXT"),
    ("conversations", "summary_count", "INTEGER NOT NULL DEFAULT 0"),
    ("conversations", "ticket", "TEXT NOT NULL DEFAULT ''"),  # ticket details the engineer pasted
]


def _migrate(c: sqlite3.Connection) -> None:
    for table, col, definition in MIGRATIONS:
        cols = {r[1] for r in c.execute(f"PRAGMA table_info({table})")}
        if col not in cols:
            c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {definition}")
            if (table, col) == ("conversations", "host_ids"):
                c.execute("UPDATE conversations SET host_ids = CASE WHEN host_id IS NULL THEN '[]' "
                          "ELSE '[' || host_id || ']' END")
            if (table, col) == ("conversations", "owner_id"):
                c.execute("UPDATE conversations SET owner_id=(SELECT id FROM users WHERE username=conversations.created_by)")
    for table in ("hosts", "mcp_servers"):
        _names_per_owner(c, table)
        c.execute(f"CREATE UNIQUE INDEX IF NOT EXISTS ux_{table}_owner_name ON {table}(owner_id, name)")


def _names_per_owner(c: sqlite3.Connection, table: str) -> None:
    """Names used to be unique across everyone; now servers and MCP connections belong to one person, so two
    people can each have a 'DC01' or a 'github'. SQLite can't drop a column constraint, so rebuild the table."""
    sql = (c.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone() or [""])[0]
    if "name TEXT UNIQUE" not in sql:
        return
    cols = [r[1] for r in c.execute(f"PRAGMA table_info({table})")]
    new_sql = sql.replace(f"CREATE TABLE {table}", f"CREATE TABLE {table}_new", 1).replace(
        "name TEXT UNIQUE NOT NULL", "name TEXT NOT NULL")
    c.execute("BEGIN")
    try:
        c.execute(new_sql)
        c.execute(f"INSERT INTO {table}_new({','.join(cols)}) SELECT {','.join(cols)} FROM {table}")
        c.execute(f"DROP TABLE {table}")
        c.execute(f"ALTER TABLE {table}_new RENAME TO {table}")
        c.execute("COMMIT")
    except Exception:
        c.execute("ROLLBACK")
        raise


def q(sql: str, params: tuple | list = ()) -> list[dict[str, Any]]:
    with _lock:
        return [dict(r) for r in conn().execute(sql, params).fetchall()]


def one(sql: str, params: tuple | list = ()) -> dict[str, Any] | None:
    rows = q(sql, params)
    return rows[0] if rows else None


def ex(sql: str, params: tuple | list = ()) -> int:
    with _lock:
        cur = conn().execute(sql, params)
        return cur.lastrowid or cur.rowcount


def get_setting(key: str, default: Any = None) -> Any:
    row = one("SELECT value FROM settings WHERE key=?", (key,))
    return json.loads(row["value"]) if row else default


def set_setting(key: str, value: Any) -> None:
    ex("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
       (key, json.dumps(value)))


def now() -> float:
    return time.time()
