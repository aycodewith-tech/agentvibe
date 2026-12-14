#!/usr/bin/env python3
"""
memory.py — AgentVibe feature #3: PERSISTENT CONVERSATION STORAGE

A SQLite database at ~/.agentvibe/memory.db with three tables:

    sessions        one row per conversation thread
    messages        one row per message (FK -> sessions)
    memory_entries  key/value + semantic-ish notes, namespaced per agent

`SessionStore` and `ConversationMemory` in app.py delegate to this module for
persistence while keeping their EXISTING public API unchanged:

    SessionStore:  create/get/current/set_current/rename/delete/list/clear/save
    ConversationMemory: add/get_messages/clear/save/_load, .messages,
                        .agent_name, .max_messages

Both classes here are drop-in compatible with the app.py originals, so a
caller can swap them in without touching call sites.

Design notes
------------
* Connections are per-thread (sqlite3 objects are not shareable), created
  lazily and cached in a thread-local. WAL mode keeps concurrent readers fast.
* Every write is committed immediately — the app crashes often enough that
  buffering is worse than the small cost.
* JSON columns store lists/dicts; the public API returns plain dicts/lists so
  callers cannot tell they are no longer reading .json files.
"""

import json
import os
import sqlite3
import threading
import uuid
from datetime import datetime

AGENTVIBE_DIR = os.path.expanduser("~/.agentvibe")
DB_PATH = os.path.join(AGENTVIBE_DIR, "memory.db")

# Mirrors app.ConversationMemory.MAX_MESSAGES so behaviour matches.
DEFAULT_MAX_MESSAGES = 60

_local = threading.local()
_schema_lock = threading.Lock()
_schema_ready = set()


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _connect(path=None):
    """Return a per-thread connection, creating the schema on first use."""
    path = os.path.abspath(path or DB_PATH)
    key = (path, threading.get_ident())
    conn = getattr(_local, "conns", {}).get(key)
    if conn is not None:
        return conn
    os.makedirs(os.path.dirname(path), exist_ok=True)
    conn = sqlite3.connect(path, timeout=10.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
    except Exception:
        pass
    if path not in _schema_ready:
        with _schema_lock:
            if path not in _schema_ready:
                _create_schema(conn)
                _schema_ready.add(path)
    if not hasattr(_local, "conns"):
        _local.conns = {}
    _local.conns[key] = conn
    return conn


def _create_schema(conn):
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS sessions (
            id        TEXT PRIMARY KEY,
            title     TEXT NOT NULL DEFAULT 'New session',
            agent     TEXT DEFAULT '',
            created   TEXT,
            updated   TEXT,
            meta      TEXT DEFAULT '{}'
        );

        CREATE TABLE IF NOT EXISTS messages (
            id        INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL,
            role      TEXT NOT NULL,
            content   TEXT,
            ts        TEXT,
            meta      TEXT DEFAULT '{}',
            FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_messages_session
            ON messages(session_id, id);

        CREATE TABLE IF NOT EXISTS memory_entries (
            id        INTEGER PRIMARY KEY AUTOINCREMENT,
            namespace TEXT NOT NULL DEFAULT 'default',
            key       TEXT NOT NULL,
            value     TEXT,
            kind      TEXT DEFAULT 'note',
            created   TEXT,
            updated   TEXT,
            UNIQUE(namespace, key)
        );
        CREATE INDEX IF NOT EXISTS idx_memory_ns
            ON memory_entries(namespace, updated);

        CREATE TABLE IF NOT EXISTS kv (
            key   TEXT PRIMARY KEY,
            value TEXT
        );
        """
    )
    conn.commit()


# ---------------------------------------------------------------------------
# Session model
# ---------------------------------------------------------------------------
class Session:
    """One conversation thread — same shape as app.Session."""

    def __init__(self, sid, title="", agent="", created=None, updated=None,
                 messages=None):
        self.id = sid
        self.title = title or "New session"
        self.agent = agent or ""
        self.created = created or _now()
        self.updated = updated or self.created
        self.messages = list(messages or [])

    def to_dict(self):
        return {"id": self.id, "title": self.title, "agent": self.agent,
                "created": self.created, "updated": self.updated,
                "messages": self.messages[-DEFAULT_MAX_MESSAGES:]}

    @classmethod
    def from_dict(cls, d):
        return cls(d.get("id", ""), d.get("title", ""), d.get("agent", ""),
                   d.get("created"), d.get("updated"),
                   d.get("messages") or [])

    def add(self, role, content):
        self.messages.append({"role": role, "content": content or "",
                              "ts": _now()})
        if len(self.messages) > DEFAULT_MAX_MESSAGES:
            self.messages = self.messages[-DEFAULT_MAX_MESSAGES:]
        self.updated = _now()

    def preview(self):
        for m in reversed(self.messages):
            if m.get("role") == "user" and (m.get("content") or "").strip():
                return " ".join(str(m["content"]).split())[:48]
        return ""

    def display(self):
        mark = self.title
        p = self.preview()
        if p:
            mark += f"  ·  {p}"
        if self.messages:
            mark += f"  ({len(self.messages)})"
        return mark


def _safe_sid(s):
    import re
    return re.sub(r"[^a-zA-Z0-9_.-]", "_", str(s))


# ---------------------------------------------------------------------------
# SessionStore (SQLite-backed, app.py-compatible API)
# ---------------------------------------------------------------------------
class SessionStore:
    """Persists sessions to ~/.agentvibe/memory.db (SQLite).

    Public API is identical to app.py's SessionStore, so it can be used as a
    drop-in replacement / backend.
    """

    def __init__(self, path=None):
        self.db_path = os.path.abspath(path or DB_PATH)
        self.sessions = {}
        self.order = []
        self.current_id = ""
        self.lock = threading.RLock()
        self._load()
        if not self.order:
            self.create(title="Main")

    # -- persistence ------------------------------------------------------
    def _load(self):
        conn = _connect(self.db_path)
        cur = conn.execute(
            "SELECT id, title, agent, created, updated FROM sessions "
            "ORDER BY rowid ASC")
        for r in cur.fetchall():
            ses = Session(r["id"], r["title"], r["agent"],
                          r["created"], r["updated"])
            ses.messages = self._load_messages(r["id"])
            if not ses.id:
                continue
            self.sessions[ses.id] = ses
            self.order.append(ses.id)
        cur = conn.execute(
            "SELECT value FROM kv WHERE key='current_session'")
        row = cur.fetchone()
        self.current_id = row["value"] if row else ""
        if self.current_id not in self.sessions:
            self.current_id = self.order[0] if self.order else ""

    def _load_messages(self, sid):
        conn = _connect(self.db_path)
        cur = conn.execute(
            "SELECT role, content, ts FROM messages WHERE session_id=? "
            "ORDER BY id ASC", (sid,))
        out = []
        for r in cur.fetchall():
            out.append({"role": r["role"], "content": r["content"] or "",
                        "ts": r["ts"] or _now()})
        return out

    def save(self):
        with self.lock:
            self._save_one(None)
        return True

    def _save_one(self, sid=None):
        conn = _connect(self.db_path)
        ids = [sid] if sid else list(self.order)
        with conn:
            for i in ids:
                ses = self.sessions.get(i)
                if not ses:
                    continue
                conn.execute(
                    "INSERT INTO sessions(id,title,agent,created,updated) "
                    "VALUES(?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET "
                    "title=excluded.title, agent=excluded.agent, "
                    "updated=excluded.updated",
                    (ses.id, ses.title, ses.agent, ses.created, ses.updated))
                conn.execute("DELETE FROM messages WHERE session_id=?",
                             (ses.id,))
                for m in ses.messages[-DEFAULT_MAX_MESSAGES:]:
                    conn.execute(
                        "INSERT INTO messages(session_id,role,content,ts) "
                        "VALUES(?,?,?,?)",
                        (ses.id, m.get("role", ""), m.get("content", ""),
                         m.get("ts", "")))
            conn.execute(
                "INSERT INTO kv(key,value) VALUES('current_session',?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (self.current_id,))

    # -- CRUD -------------------------------------------------------------
    def create(self, title="", agent="", activate=True):
        sid = _safe_sid(_now().replace(":", "").replace("-", "")
                        .replace("T", "-")[:15] + "-" +
                        uuid.uuid4().hex[:6])
        ses = Session(sid, title or "New session", agent)
        with self.lock:
            self.sessions[sid] = ses
            self.order.append(sid)
            if activate or not self.current_id:
                self.current_id = sid
        self._save_one(sid)
        self._set_current_kv()
        return ses

    def get(self, sid):
        return self.sessions.get(sid)

    def current(self):
        return self.sessions.get(self.current_id)

    def set_current(self, sid):
        if sid in self.sessions:
            self.current_id = sid
            self._set_current_kv()
            return True
        return False

    def _set_current_kv(self):
        conn = _connect(self.db_path)
        with conn:
            conn.execute(
                "INSERT INTO kv(key,value) VALUES('current_session',?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (self.current_id,))

    def rename(self, sid, title):
        ses = self.sessions.get(sid)
        if not ses:
            return False
        ses.title = (title or "").strip() or "Untitled"
        ses.updated = _now()
        self._save_one(sid)
        return True

    def delete(self, sid):
        with self.lock:
            if sid not in self.sessions:
                return False
            self.sessions.pop(sid, None)
            if sid in self.order:
                self.order.remove(sid)
            if self.current_id == sid:
                self.current_id = self.order[0] if self.order else ""
        conn = _connect(self.db_path)
        with conn:
            conn.execute("DELETE FROM messages WHERE session_id=?", (sid,))
            conn.execute("DELETE FROM sessions WHERE id=?", (sid,))
        self._set_current_kv()
        if not self.order:
            self.create(title="Main")
        return True

    def list(self):
        return [self.sessions[i] for i in self.order if i in self.sessions]

    def clear(self, sid):
        ses = self.sessions.get(sid)
        if not ses:
            return False
        ses.messages = []
        ses.updated = _now()
        self._save_one(sid)
        return True

    # -- extras -----------------------------------------------------------
    def append_message(self, sid, role, content):
        """Append a message straight to the DB (used by web/termi)."""
        ses = self.sessions.get(sid)
        if not ses:
            return False
        ses.add(role, content)
        conn = _connect(self.db_path)
        with conn:
            conn.execute(
                "INSERT INTO messages(session_id,role,content,ts) "
                "VALUES(?,?,?,?)", (sid, role, content or "", _now()))
            conn.execute(
                "INSERT INTO sessions(id,title,agent,created,updated) "
                "VALUES(?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET "
                "updated=excluded.updated",
                (ses.id, ses.title, ses.agent, ses.created, ses.updated))
        return True

    def last_active(self):
        """Most recently updated session (used on app start to restore).

        Ties on the timestamp are broken by (has messages, position in
        self.order) — several sessions are often created within the same
        second, and a plain string compare would then restore the wrong one.
        """
        best = None
        best_key = None
        for pos, sid in enumerate(self.order):
            s = self.sessions.get(sid)
            if not s:
                continue
            key = (s.updated or "", 1 if len(s.messages) > 0 else 0, pos)
            if best_key is None or key > best_key:
                best, best_key = s, key
        return best

    def restore_last(self):
        """Restore the last active session. Returns the Session or None."""
        ses = self.last_active()
        if ses:
            self.current_id = ses.id
            self._set_current_kv()
        return ses


# ---------------------------------------------------------------------------
# ConversationMemory (SQLite-backed, app.py-compatible API)
# ---------------------------------------------------------------------------
class ConversationMemory:
    """Per-agent message history, persisted to memory_entries/messages.

    API-compatible with app.ConversationMemory:
        .agent_name .max_messages .messages
        add(role, content) get_messages() clear() save() _load()
    """

    MAX_MESSAGES = DEFAULT_MAX_MESSAGES

    def __init__(self, agent_name, max_messages=None, path=None, namespace=None):
        self.agent_name = agent_name
        self.max_messages = max_messages or self.MAX_MESSAGES
        self.db_path = os.path.abspath(path or DB_PATH)
        self.namespace = namespace or f"agent:{agent_name}"
        self.messages = []
        self.lock = threading.Lock()
        self._load()

    # -- persistence ------------------------------------------------------
    def _load(self):
        conn = _connect(self.db_path)
        cur = conn.execute(
            "SELECT value FROM memory_entries WHERE namespace=? AND key=?",
            (self.namespace, "conversation"))
        row = cur.fetchone()
        if row and row["value"]:
            try:
                data = json.loads(row["value"])
                if isinstance(data, list):
                    self.messages = data[-self.max_messages:]
            except Exception:
                pass
        return self.messages

    def save(self):
        conn = _connect(self.db_path)
        payload = json.dumps(self.messages[-self.max_messages:],
                             ensure_ascii=False)
        with conn:
            conn.execute(
                "INSERT INTO memory_entries"
                "(namespace,key,value,kind,created,updated) "
                "VALUES(?,?,?,?,?,?) ON CONFLICT(namespace,key) DO UPDATE SET "
                "value=excluded.value, updated=excluded.updated",
                (self.namespace, "conversation", payload, "conversation",
                 _now(), _now()))
        return True

    # -- API --------------------------------------------------------------
    def add(self, role, content):
        with self.lock:
            self.messages.append({"role": role, "content": content or "",
                                  "ts": _now()})
            if len(self.messages) > self.max_messages:
                self.messages = self.messages[-self.max_messages:]
        self.save()
        return True

    def get_messages(self):
        with self.lock:
            return list(self.messages)

    def clear(self):
        with self.lock:
            self.messages = []
        self.save()
        return True

    # -- extra ------------------------------------------------------------
    def set_note(self, key, value, kind="note"):
        """Store an arbitrary namespaced memory entry."""
        conn = _connect(self.db_path)
        with conn:
            conn.execute(
                "INSERT INTO memory_entries"
                "(namespace,key,value,kind,created,updated) VALUES(?,?,?,?,?,?) "
                "ON CONFLICT(namespace,key) DO UPDATE SET "
                "value=excluded.value, updated=excluded.updated",
                (self.namespace, key, str(value), kind, _now(), _now()))
        return True

    def get_note(self, key, default=None):
        conn = _connect(self.db_path)
        cur = conn.execute(
            "SELECT value FROM memory_entries WHERE namespace=? AND key=?",
            (self.namespace, key))
        row = cur.fetchone()
        return row["value"] if row else default

    def notes(self):
        conn = _connect(self.db_path)
        cur = conn.execute(
            "SELECT key, value, kind, updated FROM memory_entries "
            "WHERE namespace=? ORDER BY updated DESC", (self.namespace,))
        return [dict(r) for r in cur.fetchall()]


# ---------------------------------------------------------------------------
# Module-level convenience
# ---------------------------------------------------------------------------
def memory_namespaces(path=None):
    """List every namespace present in memory_entries."""
    conn = _connect(path)
    cur = conn.execute("SELECT DISTINCT namespace FROM memory_entries "
                       "ORDER BY namespace")
    return [r["namespace"] for r in cur.fetchall()]


def get_memory(agent_name, namespace=None, path=None):
    """Return a ConversationMemory bound to `agent_name`."""
    return ConversationMemory(agent_name, namespace=namespace, path=path)


def stats(path=None):
    db = os.path.abspath(path or DB_PATH)
    conn = _connect(db)
    out = {}
    for t in ("sessions", "messages", "memory_entries"):
        try:
            out[t] = conn.execute(f"SELECT COUNT(*) c FROM {t}").fetchone()["c"]
        except Exception:
            out[t] = -1
    out["db"] = db
    out["size_kb"] = round(os.path.getsize(db) / 1024, 1) \
        if os.path.exists(db) else 0
    return out


def reset_all(path=None):
    """Delete every row. Destructive — used by tests only."""
    conn = _connect(path)
    with conn:
        conn.execute("DELETE FROM messages")
        conn.execute("DELETE FROM sessions")
        conn.execute("DELETE FROM memory_entries")
        conn.execute("DELETE FROM kv")
    return True


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(prog="memory.py",
                                 description="AgentVibe persistent storage")
    ap.add_argument("--stats", action="store_true")
    ap.add_argument("--sessions", action="store_true")
    ap.add_argument("--namespaces", action="store_true")
    args = ap.parse_args(argv)

    if args.sessions:
        st = SessionStore()
        print(f"sessions in {DB_PATH}:")
        for s in st.list():
            cur = " *" if s.id == st.current_id else ""
            print(f"  {s.id}{cur}  {s.display()}")
        return 0
    if args.namespaces:
        print("\n".join(memory_namespaces()) or "(none)")
        return 0
    print(json.dumps(stats(), indent=2))
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main())
