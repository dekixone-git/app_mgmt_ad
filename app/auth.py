import secrets
import threading
import time
from dataclasses import dataclass, field


@dataclass
class Session:
    local_admin: str
    ad_user: str
    ad_password: str = field(repr=False)
    last_active: float
    ad_ok: bool


class SessionStore:
    """In-memory session store with idle timeout that drops AD credentials.

    The local layer survives the idle timeout; only the AD layer
    (ad_user / ad_password / ad_ok) is wiped, so the admin can re-auth
    to AD without repeating the local login.
    """

    def __init__(self, timeout_min: int):
        self.timeout_min = timeout_min
        self.sessions: dict[str, Session] = {}
        self._lock = threading.Lock()

    def create_local(self, local_admin: str) -> str:
        token = secrets.token_urlsafe(32)
        with self._lock:
            self.sessions[token] = Session(
                local_admin=local_admin,
                ad_user="",
                ad_password="",
                last_active=time.time(),
                ad_ok=False,
            )
        return token

    def attach_ad(self, token: str, ad_user: str, ad_password: str) -> bool:
        with self._lock:
            session = self.sessions.get(token)
            if session is None:
                return False
            session.ad_user = ad_user
            session.ad_password = ad_password
            session.ad_ok = True
        return True

    def get(self, token: str) -> Session | None:
        with self._lock:
            session = self.sessions.get(token)
            if session is None:
                return None
            now = time.time()
            if now - session.last_active > self.timeout_min * 60:
                session.ad_user = ""
                session.ad_password = ""
                session.ad_ok = False
            session.last_active = now
            return session

    def touch(self, token: str) -> None:
        with self._lock:
            session = self.sessions.get(token)
            if session is not None:
                session.last_active = time.time()

    def drop_ad(self, token: str) -> None:
        with self._lock:
            session = self.sessions.get(token)
            if session is not None:
                session.ad_user = ""
                session.ad_password = ""
                session.ad_ok = False

    def destroy(self, token: str) -> None:
        with self._lock:
            self.sessions.pop(token, None)

    def ad_ok(self, token: str) -> bool:
        session = self.get(token)
        return session is not None and session.ad_ok


class RateLimiter:
    """Per-key failure counter with cooldown lockout."""

    def __init__(self, max_failures: int = 5, cooldown_s: int = 30):
        self.max_failures = max_failures
        self.cooldown_s = cooldown_s
        self._failures: dict[str, int] = {}
        self._blocked_until: dict[str, float] = {}
        self._lock = threading.Lock()

    def allowed(self, key: str) -> bool:
        with self._lock:
            blocked_until = self._blocked_until.get(key)
            if blocked_until is None:
                return True
            if time.time() >= blocked_until:
                del self._blocked_until[key]
                self._failures.pop(key, None)
                return True
            return False

    def record_failure(self, key: str) -> None:
        with self._lock:
            count = self._failures.get(key, 0) + 1
            self._failures[key] = count
            if count >= self.max_failures:
                self._blocked_until[key] = time.time() + self.cooldown_s

    def reset(self, key: str) -> None:
        with self._lock:
            self._failures.pop(key, None)
            self._blocked_until.pop(key, None)
