from __future__ import annotations

import base64
import hashlib
import json
import logging
import secrets
import sqlite3
import threading
from datetime import datetime, timezone
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from app import config

log = logging.getLogger(__name__)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class Storage:
    """
    Lightweight dual-backend key-value & log store.
    - Uses PostgreSQL if DATABASE_URL (postgres:// or postgresql://) is set.
    - Falls back seamlessly to local SQLite (data/itu_cep.db).
    Also provides AES/Fernet encryption for sensitive state (ITU credentials & session cookies).
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._use_pg = config.DATABASE_URL.startswith(("postgres://", "postgresql://"))
        self._init_db()
        self._fernet = self._build_fernet()

    def _pg_conn(self):
        import psycopg
        conn_url = config.DATABASE_URL
        if conn_url.startswith("postgres://"):
            conn_url = "postgresql://" + conn_url[len("postgres://"):]
        return psycopg.connect(conn_url, autocommit=True)

    def _sqlite_conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(config.SQLITE_PATH), timeout=15)
        conn.execute("PRAGMA journal_mode=WAL;")
        return conn

    def _init_db(self) -> None:
        ddl_kv = """
        CREATE TABLE IF NOT EXISTS kv_store (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        """
        ddl_notif = """
        CREATE TABLE IF NOT EXISTS notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            category TEXT NOT NULL,
            title TEXT NOT NULL,
            body TEXT NOT NULL,
            url TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        """
        ddl_notif_pg = """
        CREATE TABLE IF NOT EXISTS notifications (
            id BIGSERIAL PRIMARY KEY,
            category TEXT NOT NULL,
            title TEXT NOT NULL,
            body TEXT NOT NULL,
            url TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        """
        with self._lock:
            if self._use_pg:
                with self._pg_conn() as conn:
                    with conn.cursor() as cur:
                        cur.execute(ddl_kv)
                        cur.execute(ddl_notif_pg)
                log.info("Storage initialized with PostgreSQL.")
            else:
                with self._sqlite_conn() as conn:
                    conn.execute(ddl_kv)
                    conn.execute(ddl_notif)
                    conn.commit()
                log.info("Storage initialized with SQLite at %s", config.SQLITE_PATH)

    def _build_fernet(self) -> Fernet:
        secret = config.APP_SECRET
        if not secret:
            secret_file = config.DATA_DIR / ".secret_key"
            if secret_file.exists():
                secret = secret_file.read_text(encoding="utf-8").strip()
            else:
                secret = secrets.token_urlsafe(32)
                secret_file.write_text(secret, encoding="utf-8")
        key_bytes = hashlib.sha256(secret.encode("utf-8")).digest()
        return Fernet(base64.urlsafe_b64encode(key_bytes))

    def get_secret_bytes(self) -> bytes:
        secret = config.APP_SECRET
        if not secret:
            secret = (config.DATA_DIR / ".secret_key").read_text(encoding="utf-8").strip()
        return hashlib.sha256(secret.encode("utf-8")).digest()

    # ------------------------------------------------------------------ JSON KV

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            if self._use_pg:
                with self._pg_conn() as conn:
                    with conn.cursor() as cur:
                        cur.execute("SELECT value FROM kv_store WHERE key = %s", (key,))
                        row = cur.fetchone()
            else:
                with self._sqlite_conn() as conn:
                    row = conn.execute("SELECT value FROM kv_store WHERE key = ?", (key,)).fetchone()
        if not row:
            return default
        try:
            return json.loads(row[0])
        except json.JSONDecodeError:
            return default

    def set(self, key: str, value: Any) -> None:
        raw = json.dumps(value, ensure_ascii=False)
        now = utc_now_iso()
        with self._lock:
            if self._use_pg:
                with self._pg_conn() as conn:
                    with conn.cursor() as cur:
                        cur.execute(
                            """
                            INSERT INTO kv_store (key, value, updated_at)
                            VALUES (%s, %s, %s)
                            ON CONFLICT (key) DO UPDATE
                            SET value = EXCLUDED.value, updated_at = EXCLUDED.updated_at
                            """,
                            (key, raw, now),
                        )
            else:
                with self._sqlite_conn() as conn:
                    conn.execute(
                        """
                        INSERT INTO kv_store (key, value, updated_at)
                        VALUES (?, ?, ?)
                        ON CONFLICT (key) DO UPDATE
                        SET value = excluded.value, updated_at = excluded.updated_at
                        """,
                        (key, raw, now),
                    )
                    conn.commit()

    def delete(self, key: str) -> None:
        with self._lock:
            if self._use_pg:
                with self._pg_conn() as conn:
                    with conn.cursor() as cur:
                        cur.execute("DELETE FROM kv_store WHERE key = %s", (key,))
            else:
                with self._sqlite_conn() as conn:
                    conn.execute("DELETE FROM kv_store WHERE key = ?", (key,))
                    conn.commit()

    # ------------------------------------------------------------ Encrypted KV

    def set_encrypted(self, key: str, value: Any) -> None:
        payload = json.dumps(value, ensure_ascii=False).encode("utf-8")
        token = self._fernet.encrypt(payload).decode("ascii")
        self.set(key, {"_enc": token})

    def get_encrypted(self, key: str, default: Any = None) -> Any:
        wrapped = self.get(key)
        if not isinstance(wrapped, dict) or "_enc" not in wrapped:
            return default
        try:
            raw = self._fernet.decrypt(wrapped["_enc"].encode("ascii"))
            return json.loads(raw.decode("utf-8"))
        except (InvalidToken, json.JSONDecodeError, ValueError):
            log.warning("Could not decrypt key %s (APP_SECRET may have changed).", key)
            return default

    # ------------------------------------------------------- Notification logs

    def log_notification(self, category: str, title: str, body: str, url: str = "/") -> None:
        now = utc_now_iso()
        with self._lock:
            if self._use_pg:
                with self._pg_conn() as conn:
                    with conn.cursor() as cur:
                        cur.execute(
                            "INSERT INTO notifications (category, title, body, url, created_at) VALUES (%s, %s, %s, %s, %s)",
                            (category, title, body, url, now),
                        )
            else:
                with self._sqlite_conn() as conn:
                    conn.execute(
                        "INSERT INTO notifications (category, title, body, url, created_at) VALUES (?, ?, ?, ?, ?)",
                        (category, title, body, url, now),
                    )
                    conn.commit()

    def list_notifications(self, limit: int = 30) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 100))
        with self._lock:
            if self._use_pg:
                with self._pg_conn() as conn:
                    with conn.cursor() as cur:
                        cur.execute(
                            "SELECT id, category, title, body, url, created_at FROM notifications ORDER BY id DESC LIMIT %s",
                            (limit,),
                        )
                        rows = cur.fetchall()
            else:
                with self._sqlite_conn() as conn:
                    rows = conn.execute(
                        "SELECT id, category, title, body, url, created_at FROM notifications ORDER BY id DESC LIMIT ?",
                        (limit,),
                    ).fetchall()
        return [
            {
                "id": r[0],
                "category": r[1],
                "title": r[2],
                "body": r[3],
                "url": r[4],
                "created_at": r[5],
            }
            for r in rows
        ]


store = Storage()
