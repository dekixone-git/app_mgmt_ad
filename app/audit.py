import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from app import config

ACTION_RESET_PASSWORD = "reset_password"
ACTION_ENABLE = "enable"
ACTION_DISABLE = "disable"
ACTION_LOGIN_LOCAL = "login_local"
ACTION_LOGIN_AD = "login_ad"
ACTION_REAUTH_AD = "reauth_ad"
ACTION_LOGOUT = "logout"
ACTION_SETTINGS = "settings_update"
ACTION_SETUP = "setup_complete"

_db_override: Path | None = None


def db_path() -> Path:
    if _db_override is not None:
        return Path(_db_override)
    return config.data_dir() / "admins.db"


def _connect() -> sqlite3.Connection:
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS audit_log"
        " (id INTEGER PRIMARY KEY, ts TEXT, local_admin TEXT, ad_user TEXT,"
        " action TEXT, target TEXT, detail TEXT, status TEXT)"
    )
    return conn


def record(
    action: str,
    local_admin: str,
    ad_user: str,
    target: str,
    detail: str,
    status: str,
) -> None:
    ts = datetime.now(timezone.utc).isoformat()
    with closing(_connect()) as conn, conn:
        conn.execute(
            "INSERT INTO audit_log"
            " (ts, local_admin, ad_user, action, target, detail, status)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (ts, local_admin, ad_user, action, target, detail, status),
        )


def recent(limit: int = 50) -> list[dict]:
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        limit = 50
    if limit <= 0:
        return []
    with closing(_connect()) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT ts, local_admin, ad_user, action, target, detail, status"
            " FROM audit_log ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [dict(row) for row in rows]
