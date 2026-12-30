import sqlite3
from contextlib import closing
from pathlib import Path

import bcrypt

from app import config

_db_override: Path | None = None


def db_path() -> Path:
    if _db_override is not None:
        return Path(_db_override)
    return config.data_dir() / "admins.db"


def _connect() -> sqlite3.Connection:
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    return sqlite3.connect(path, timeout=10)


def _hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(rounds=12)).decode("utf-8")


def _check_password(password: str, pw_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), pw_hash.encode("utf-8"))
    except ValueError:
        # >72-byte passwords and malformed stored hashes land here: treat as failure.
        return False


def init_db() -> None:
    with closing(_connect()) as conn, conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS admins"
            " (username TEXT PRIMARY KEY, pw_hash TEXT NOT NULL)"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS audit_log"
            " (id INTEGER PRIMARY KEY, ts TEXT, local_admin TEXT, ad_user TEXT,"
            " action TEXT, target TEXT, detail TEXT, status TEXT)"
        )


def create_admins(admins: list[tuple[str, str]]) -> None:
    if len(admins) != 2:
        raise ValueError("exactly 2 admins are required")
    usernames = [username for username, _ in admins]
    if len(set(usernames)) != len(usernames):
        raise ValueError("duplicate admin usernames are not allowed")
    init_db()
    rows = [(username, _hash_password(password)) for username, password in admins]
    with closing(_connect()) as conn:
        with conn:
            conn.execute("DELETE FROM admins")
            conn.executemany(
                "INSERT INTO admins (username, pw_hash) VALUES (?, ?)", rows
            )


def count_admins() -> int:
    init_db()
    with closing(_connect()) as conn:
        (count,) = conn.execute("SELECT COUNT(*) FROM admins").fetchone()
        return count


def verify_admin(username: str, password: str) -> bool:
    init_db()
    with closing(_connect()) as conn:
        row = conn.execute(
            "SELECT pw_hash FROM admins WHERE username = ?", (username,)
        ).fetchone()
    if row is None:
        return False
    return _check_password(password, row[0])


def change_own_password(username: str, old: str, new: str) -> bool:
    init_db()
    with closing(_connect()) as conn:
        row = conn.execute(
            "SELECT pw_hash FROM admins WHERE username = ?", (username,)
        ).fetchone()
        if row is None or not _check_password(old, row[0]):
            return False
        try:
            new_hash = _hash_password(new)
        except ValueError:
            # bcrypt rejects >72-byte passwords; treat as failure instead of raising.
            return False
        with conn:
            conn.execute(
                "UPDATE admins SET pw_hash = ? WHERE username = ?",
                (new_hash, username),
            )
    return True
