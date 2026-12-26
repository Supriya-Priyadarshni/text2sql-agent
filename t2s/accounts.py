"""Local account store and owner-scoped history. Never stores database passwords or query rows."""
from __future__ import annotations
import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

_ITERATIONS = 600_000
_USERNAME = re.compile(r"^[a-z0-9_.-]{3,40}$")
MAX_DATASETS = 5

class AccountError(ValueError):
    pass

def _hash(password: str, salt: bytes) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _ITERATIONS)

class Store:
    def __init__(self, root: str | Path):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path = self.root / "workspace.sqlite"
        self.datasets_root = self.root / "datasets"
        self.datasets_root.mkdir(exist_ok=True, mode=0o700)
        with self.connect() as cx:
            cx.executescript("""
                CREATE TABLE IF NOT EXISTS users(
                    id TEXT PRIMARY KEY, username TEXT UNIQUE NOT NULL,
                    salt BLOB NOT NULL, password_hash BLOB NOT NULL,
                    failed INTEGER NOT NULL DEFAULT 0, locked_until REAL NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS datasets(
                    id TEXT PRIMARY KEY, owner TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    label TEXT NOT NULL, summary TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS audit(
                    id INTEGER PRIMARY KEY AUTOINCREMENT, owner TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, source TEXT NOT NULL,
                    model TEXT NOT NULL, question TEXT NOT NULL, status TEXT NOT NULL,
                    sql TEXT NOT NULL, attempts TEXT NOT NULL, seconds REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS audit_owner ON audit(owner,id DESC);
            """)

    @contextmanager
    def connect(self):
        cx = sqlite3.connect(self.path, timeout=10)
        cx.row_factory = sqlite3.Row
        cx.execute("PRAGMA foreign_keys=ON")
        try:
            with cx:
                yield cx
        finally:
            cx.close()

    def register(self, username: str, password: str) -> str:
        user = username.strip().lower()
        if not _USERNAME.fullmatch(user):
            raise AccountError("Choose 3–40 letters, digits, dots, underscores or hyphens.")
        if not 12 <= len(password) <= 128:
            raise AccountError("Choose a password with 12–128 characters.")
        uid, salt = uuid.uuid4().hex, secrets.token_bytes(32)
        try:
            with self.connect() as cx:
                cx.execute("INSERT INTO users(id,username,salt,password_hash) VALUES(?,?,?,?)",
                           (uid, user, salt, _hash(password, salt)))
        except sqlite3.IntegrityError as exc:
            raise AccountError("That username is unavailable.") from exc
        return uid

    def authenticate(self, username: str, password: str) -> str | None:
        if len(password) > 128 or len(username) > 128:
            return None
        username = username.strip().lower()
        with self.connect() as cx:
            row = cx.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
        # Comparable hash work for unknown usernames.
        hashed = _hash(password, row["salt"] if row else b"\0" * 32)
        if row is None or row["locked_until"] > time.time():
            return None
        correct = hmac.compare_digest(hashed, row["password_hash"])
        with self.connect() as cx:
            if correct:
                cx.execute("UPDATE users SET failed=0,locked_until=0 WHERE id=?", (row["id"],))
                return row["id"]
            cx.execute("""UPDATE users SET locked_until=CASE WHEN failed>=4 THEN ? ELSE locked_until END,
                          failed=CASE WHEN failed>=4 THEN 0 ELSE failed+1 END WHERE id=?""",
                       (time.time() + 60, row["id"]))
        return None

    def has_users(self) -> bool:
        with self.connect() as cx:
            return bool(cx.execute("SELECT 1 FROM users LIMIT 1").fetchone())

    def add_dataset(self, owner: str, dataset_id: str, label: str, summary: list[dict]) -> None:
        if not re.fullmatch(r"[0-9a-f]{32}", dataset_id):
            raise AccountError("Invalid dataset identifier.")
        with self.connect() as cx:
            cx.execute("BEGIN IMMEDIATE")
            if cx.execute("SELECT COUNT(*) FROM datasets WHERE owner=?", (owner,)).fetchone()[0] >= MAX_DATASETS:
                raise AccountError(f"Keep at most {MAX_DATASETS} datasets. Delete one first.")
            cx.execute("INSERT INTO datasets(id,owner,label,summary) VALUES(?,?,?,?)",
                       (dataset_id, owner, label[:100], json.dumps(summary)))

    def datasets(self, owner: str) -> list[dict]:
        with self.connect() as cx:
            return [dict(r) | {"summary": json.loads(r["summary"])} for r in cx.execute(
                "SELECT id,label,summary,created_at FROM datasets WHERE owner=? ORDER BY created_at DESC,id", (owner,))]

    def dataset_path(self, owner: str, dataset_id: str) -> Path:
        with self.connect() as cx:
            row = cx.execute("SELECT id FROM datasets WHERE owner=? AND id=?", (owner, dataset_id)).fetchone()
        if row is None:
            raise AccountError("Dataset not found.")
        return self.datasets_root / (row["id"] + ".sqlite")

    def delete_dataset(self, owner: str, dataset_id: str) -> None:
        path = self.dataset_path(owner, dataset_id)
        # Delete file before the metadata so an open Windows file does not orphan private data.
        path.unlink(missing_ok=True)
        with self.connect() as cx:
            cx.execute("DELETE FROM datasets WHERE owner=? AND id=?", (owner, dataset_id))

    def log(self, owner: str, source: str, model: str, question: str, status: str,
            sql: str = "", attempts: list[dict] | None = None, seconds: float = 0) -> None:
        # Bound records and retain the most recent 500 per account to avoid unbounded growth.
        attempts = [{k: (str(x.get(k, ""))[:4000] if k != "index" else x.get(k))
                     for k in ("index", "sql", "status", "error")} for x in (attempts or [])[:6]]
        with self.connect() as cx:
            cx.execute("""INSERT INTO audit(owner,source,model,question,status,sql,attempts,seconds)
                          VALUES(?,?,?,?,?,?,?,?)""",
                       (owner, source[:150], model[:100], question[:2000], status[:30], sql[:8000],
                        json.dumps(attempts, ensure_ascii=False), float(seconds)))
            cx.execute("""DELETE FROM audit WHERE owner=? AND id NOT IN
                            (SELECT id FROM audit WHERE owner=? ORDER BY id DESC LIMIT 500)""", (owner, owner))

    def history(self, owner: str, limit: int = 100) -> list[dict]:
        with self.connect() as cx:
            return [dict(r) | {"attempts": json.loads(r["attempts"])} for r in cx.execute(
                """SELECT id,created_at,source,model,question,status,sql,attempts,seconds
                   FROM audit WHERE owner=? ORDER BY id DESC LIMIT ?""",
                (owner, min(max(limit, 1), 500)))]

    def clear_history(self, owner: str) -> None:
        with self.connect() as cx:
            cx.execute("DELETE FROM audit WHERE owner=?", (owner,))
