"""Transactional local persistence; every product query is scoped to its user."""

import hashlib
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from cryptography.fernet import Fernet

from folio.database import Connection, PostgresDatabase


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def uid() -> str:
    return uuid4().hex


def token_hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


class Store:
    def __init__(self, path: str, database_url: str = "", encryption_key: str = "", database_schema: str = "folio"):
        self.postgres = bool(database_url)
        self.remote = None
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        key_path = self.path.with_suffix(".key")
        if self.postgres and not encryption_key and not key_path.exists():
            raise ValueError("Set ENCRYPTION_KEY to the original Folio key before using Supabase.")
        if not encryption_key and not key_path.exists():
            try:
                with key_path.open("xb") as file:
                    file.write(Fernet.generate_key())
            except FileExistsError:
                pass
        self.cipher = Fernet(encryption_key.encode() if encryption_key else key_path.read_bytes())
        if self.postgres:
            self.remote = PostgresDatabase(database_url, database_schema)
            try:
                if not self.one("SELECT to_regclass(?) AS relation", (database_schema + ".users",))["relation"]:
                    raise RuntimeError("Folio schema is missing. Apply the Supabase schema and data migration first.")
            except BaseException:
                self.remote.close()
                raise
            return
        with self.db() as db:
            db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS limits(key TEXT PRIMARY KEY,count INTEGER,reset REAL);
            CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY,email TEXT UNIQUE,password TEXT,created TEXT);
            CREATE TABLE IF NOT EXISTS auth_flows(token TEXT PRIMARY KEY,verifier TEXT NOT NULL,expires REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS auth_identities(user_id TEXT PRIMARY KEY,auth_id TEXT UNIQUE NOT NULL);
            CREATE TABLE IF NOT EXISTS auth_sessions(token TEXT PRIMARY KEY,auth_id TEXT NOT NULL,access_token TEXT NOT NULL,refresh_token TEXT NOT NULL,expires REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY,user_id TEXT,expires REAL);
            CREATE TABLE IF NOT EXISTS snapshots(id TEXT PRIMARY KEY,user_id TEXT,source TEXT,name TEXT,holdings TEXT,created TEXT,
                UNIQUE(user_id,source));
            CREATE TABLE IF NOT EXISTS conversations(id TEXT PRIMARY KEY,user_id TEXT,title TEXT,created TEXT);
            CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY,conversation_id TEXT,role TEXT,content TEXT,created TEXT);
            CREATE TABLE IF NOT EXISTS conversation_summaries(conversation_id TEXT PRIMARY KEY,content TEXT,
                through_id INTEGER,revision INTEGER,updated TEXT);
            CREATE TABLE IF NOT EXISTS context_metrics(id INTEGER PRIMARY KEY,run_id TEXT,phase TEXT,
                estimated_input INTEGER,estimated_output INTEGER,provider_usage TEXT,created TEXT);
            CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY,user_id TEXT,conversation_id TEXT,status TEXT,events TEXT,created TEXT);
            CREATE TABLE IF NOT EXISTS alerts(id TEXT PRIMARY KEY,user_id TEXT,symbol TEXT,exchange TEXT,condition TEXT,target_price REAL,
                status TEXT DEFAULT 'active',created TEXT,triggered TEXT);
            CREATE TABLE IF NOT EXISTS watchlist(user_id TEXT,symbol TEXT,exchange TEXT,PRIMARY KEY(user_id,symbol,exchange));
            CREATE TABLE IF NOT EXISTS connections(user_id TEXT,provider TEXT,secret TEXT,created TEXT,PRIMARY KEY(user_id,provider));
            CREATE TABLE IF NOT EXISTS oauth_states(token TEXT PRIMARY KEY,user_id TEXT,expires REAL);
            CREATE TABLE IF NOT EXISTS pending_changes(id TEXT PRIMARY KEY,user_id TEXT,kind TEXT,payload TEXT,status TEXT,created TEXT);
            CREATE INDEX IF NOT EXISTS snapshots_user ON snapshots(user_id);
            CREATE INDEX IF NOT EXISTS runs_user ON runs(user_id,created);
            CREATE INDEX IF NOT EXISTS messages_conversation ON messages(conversation_id,id);
            """)
            from folio.telegram import SCHEMA

            db.executescript(SCHEMA)
            if "sources" not in {row["name"] for row in db.execute("PRAGMA table_info(messages)")}:
                db.execute("ALTER TABLE messages ADD COLUMN sources TEXT NOT NULL DEFAULT '[]'")
            if "feedback" not in {row["name"] for row in db.execute("PRAGMA table_info(messages)")}:
                db.execute("ALTER TABLE messages ADD COLUMN feedback TEXT CHECK(feedback IN ('up','down'))")

    @contextmanager
    def db(self):
        if self.remote:
            with self.remote.connection() as connection:
                yield connection
            return
        connection = sqlite3.connect(self.path, timeout=20)
        connection.row_factory = sqlite3.Row
        try:
            yield Connection(connection)
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    def close(self):
        if self.remote:
            self.remote.close()

    def all(self, sql: str, values=()) -> list[dict]:
        with self.db() as db:
            return [dict(row) for row in db.execute(sql, values).fetchall()]

    def one(self, sql: str, values=()) -> dict | None:
        rows = self.all(sql, values)
        return rows[0] if rows else None

    def execute(self, sql: str, values=()):
        with self.db() as db:
            db.execute(sql, values)

    def save_snapshot(self, user: str, source: str, name: str, holdings: list[dict]):
        # Reimport replaces the source, rather than doubling the portfolio.
        with self.db() as db:
            if source != "sample":
                db.execute("DELETE FROM snapshots WHERE user_id=? AND source='sample'", (user,))
            db.execute(
                """INSERT INTO snapshots VALUES(?,?,?,?,?,?) ON CONFLICT(user_id,source)
                DO UPDATE SET name=excluded.name,holdings=excluded.holdings,created=excluded.created""",
                (uid(), user, source, name, json.dumps(holdings), now()),
            )

    def snapshots(self, user: str) -> list[dict]:
        rows = self.all("SELECT * FROM snapshots WHERE user_id=? ORDER BY created DESC", (user,))
        for row in rows:
            row["holdings"] = json.loads(row["holdings"])
            del row["user_id"]
        return rows

    def secret(self, user: str, provider: str) -> str | None:
        row = self.one("SELECT secret FROM connections WHERE user_id=? AND provider=?", (user, provider))
        return self.cipher.decrypt(row["secret"].encode()).decode() if row else None

    def save_secret(self, user: str, provider: str, value: str):
        self.execute(
            "INSERT INTO connections VALUES(?,?,?,?) ON CONFLICT(user_id,provider) "
            "DO UPDATE SET secret=excluded.secret,created=excluded.created",
            (user, provider, self.cipher.encrypt(value.encode()).decode(), now()),
        )

    def conversation(self, user: str, conversation: str | None, title: str) -> str:
        if conversation:
            if not self.one("SELECT id FROM conversations WHERE id=? AND user_id=?", (conversation, user)):
                raise ValueError("Conversation not found")
            return conversation
        conversation = uid()
        self.execute("INSERT INTO conversations VALUES(?,?,?,?)", (conversation, user, title[:80], now()))
        return conversation

    def message(self, conversation: str, role: str, content: str, sources=None):
        with self.db() as db:
            return db.execute(
                "INSERT INTO messages(conversation_id,role,content,created,sources) VALUES(?,?,?,?,?) RETURNING id",
                (conversation, role, content, now(), json.dumps(sources or [])),
            ).fetchone()["id"]

    def history(self, conversation: str) -> list[dict]:
        # Durable originals; ContextMemory separately prepares bounded model input.
        return self.all("SELECT role,content FROM messages WHERE conversation_id=? ORDER BY id", (conversation,))
