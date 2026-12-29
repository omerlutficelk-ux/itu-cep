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
    Ultra-fast write-through RAM-cached dual-backend store (PostgreSQL + SQLite).
    - All reads (get, get_encrypted, list_notifications) are served in <0.01ms from in-memory RAM cache.
    - All writes update RAM immediately and persist durably via a reused PostgreSQL connection (or SQLite WAL).
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._use_pg = config.DATABASE_URL.startswith(("postgres://", "postgresql://"))
        self._pg_cached_conn = None
        self._mem_kv: dict[str, Any] = {}
        self._mem_enc: dict[str, Any] = {}
        self._mem_notifs: list[dict[str, Any]] = []
        self._secret_bytes = b""
        self._fernet = self._build_fernet()
        self._init_db_and_preload()

    def _open_pg_conn(self):
        import psycopg
        conn_url = config.DATABASE_URL
        if conn_url.startswith("postgres://"):
            conn_url = "postgresql://" + conn_url[len("postgres://"):]
        return psycopg.connect(conn_url, autocommit=True)

    def _get_pg_conn(self):
        if self._pg_cached_conn is not None and not self._pg_cached_conn.closed:
            return self._pg_cached_conn
        self._pg_cached_conn = self._open_pg_conn()
        return self._pg_cached_conn

    def _exec_pg(self, fn):
        """Execute a DB callback on the persistent PG connection, auto-reconnecting once if stale."""
        for attempt in (1, 2):
            try:
                conn = self._get_pg_conn()
                with conn.cursor() as cur:
                    return fn(cur)
            except Exception:
                try:
                    if self._pg_cached_conn is not None:
                        self._pg_cached_conn.close()
                except Exception:
                    pass
                self._pg_cached_conn = None
                if attempt == 2:
                    raise

    def _sqlite_conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(config.SQLITE_PATH), timeout=15)
        conn.execute("PRAGMA journal_mode=WAL;")
        return conn

    def _build_fernet(self) -> Fernet:
        secret = config.APP_SECRET
        if not secret:
            secret_file = config.DATA_DIR / ".secret_key"
            if secret_file.exists():
                secret = secret_file.read_text(encoding="utf-8").strip()
            else:
                secret = secrets.token_urlsafe(32)
                secret_file.write_text(secret, encoding="utf-8")
        self._secret_bytes = hashlib.sha256(secret.encode("utf-8")).digest()
        return Fernet(base64.urlsafe_b64encode(self._secret_bytes))

    def get_secret_bytes(self) -> bytes:
        return self._secret_bytes

    def _init_db_and_preload(self) -> None:
        ddl_kv = """
        CREATE TABLE IF NOT EXISTS kv_store (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        """
        ddl_notif_sqlite = """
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
                def _boot(cur):
                    cur.execute(ddl_kv)
                    cur.execute(ddl_notif_pg)
                    cur.execute("SELECT key, value FROM kv_store")
                    kv_rows = cur.fetchall()
                    cur.execute(
                        "SELECT id, category, title, body, url, created_at FROM notifications ORDER BY id DESC LIMIT 100"
                    )
                    n_rows = cur.fetchall()
                    return kv_rows, n_rows

                kv_rows, n_rows = self._exec_pg(_boot)
                log.info("Storage initialized & preloaded %d keys from PostgreSQL into RAM.", len(kv_rows))
            else:
                with self._sqlite_conn() as conn:
                    conn.execute(ddl_kv)
                    conn.execute(ddl_notif_sqlite)
                    conn.commit()
                    kv_rows = conn.execute("SELECT key, value FROM kv_store").fetchall()
                    n_rows = conn.execute(
                        "SELECT id, category, title, body, url, created_at FROM notifications ORDER BY id DESC LIMIT 100"
                    ).fetchall()
                log.info("Storage initialized & preloaded %d keys from SQLite into RAM.", len(kv_rows))

            for k, raw_v in kv_rows:
                try:
                    self._mem_kv[k] = json.loads(raw_v)
                except json.JSONDecodeError:
                    pass

            self._mem_notifs = [
                {
                    "id": r[0],
                    "category": r[1],
                    "title": r[2],
                    "body": r[3],
                    "url": r[4],
                    "created_at": r[5],
                }
                for r in n_rows
            ]

    # ------------------------------------------------------------------ JSON KV (0ms RAM read)

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            return self._mem_kv.get(key, default)

    def set(self, key: str, value: Any) -> None:
        raw = json.dumps(value, ensure_ascii=False)
        now = utc_now_iso()
        with self._lock:
            self._mem_kv[key] = json.loads(raw)
            self._mem_enc.pop(key, None)
            if self._use_pg:
                self._exec_pg(
                    lambda cur: cur.execute(
                        """
                        INSERT INTO kv_store (key, value, updated_at)
                        VALUES (%s, %s, %s)
                        ON CONFLICT (key) DO UPDATE
                        SET value = EXCLUDED.value, updated_at = EXCLUDED.updated_at
                        """,
                        (key, raw, now),
                    )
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
            self._mem_kv.pop(key, None)
            self._mem_enc.pop(key, None)
            if self._use_pg:
                self._exec_pg(lambda cur: cur.execute("DELETE FROM kv_store WHERE key = %s", (key,)))
            else:
                with self._sqlite_conn() as conn:
                    conn.execute("DELETE FROM kv_store WHERE key = ?", (key,))
                    conn.commit()

    # ------------------------------------------------------------ Encrypted KV (0ms cached decrypt)

    def set_encrypted(self, key: str, value: Any) -> None:
        payload = json.dumps(value, ensure_ascii=False).encode("utf-8")
        token = self._fernet.encrypt(payload).decode("ascii")
        self.set(key, {"_enc": token})
        with self._lock:
            self._mem_enc[key] = value

    def get_encrypted(self, key: str, default: Any = None) -> Any:
        with self._lock:
            if key in self._mem_enc:
                return self._mem_enc[key]
            wrapped = self._mem_kv.get(key)
            if not isinstance(wrapped, dict) or "_enc" not in wrapped:
                return default
            try:
                raw = self._fernet.decrypt(wrapped["_enc"].encode("ascii"))
                parsed = json.loads(raw.decode("utf-8"))
                self._mem_enc[key] = parsed
                return parsed
            except (InvalidToken, json.JSONDecodeError, ValueError):
                log.warning("Could not decrypt key %s (APP_SECRET may have changed).", key)
                return default

    # ------------------------------------------------------- Notification logs (0ms RAM read)

    def log_notification(self, category: str, title: str, body: str, url: str = "/") -> None:
        now = utc_now_iso()
        with self._lock:
            new_id = (self._mem_notifs[0]["id"] + 1) if self._mem_notifs else 1
            if self._use_pg:
                def _ins(cur):
                    cur.execute(
                        "INSERT INTO notifications (category, title, body, url, created_at) VALUES (%s, %s, %s, %s, %s) RETURNING id",
                        (category, title, body, url, now),
                    )
                    row = cur.fetchone()
                    return row[0] if row else new_id

                new_id = self._exec_pg(_ins)
            else:
                with self._sqlite_conn() as conn:
                    cur = conn.execute(
                        "INSERT INTO notifications (category, title, body, url, created_at) VALUES (?, ?, ?, ?, ?)",
                        (category, title, body, url, now),
                    )
                    new_id = cur.lastrowid or new_id
                    conn.commit()

            self._mem_notifs.insert(
                0,
                {
                    "id": new_id,
                    "category": category,
                    "title": title,
                    "body": body,
                    "url": url,
                    "created_at": now,
                },
            )
            if len(self._mem_notifs) > 100:
                del self._mem_notifs[100:]

    def list_notifications(self, limit: int = 30) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 100))
        with self._lock:
            return list(self._mem_notifs[:limit])


store = Storage()
