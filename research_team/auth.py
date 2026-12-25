"""Sign-in: one owner, one password, sessions in an HttpOnly cookie.

Everything needs a session except the page itself and the few calls that sign you in, so a new
endpoint is protected unless someone lists it in PUBLIC.
"""

import asyncio
import hashlib
import hmac
import secrets
import sqlite3
import time
from collections import defaultdict, deque
from contextlib import closing
from pathlib import Path

from starlette.requests import Request
from starlette.responses import JSONResponse

COOKIE = "session"
SESSION_SECONDS = 30 * 24 * 3600
MIN_PASSWORD = 12
MAX_ATTEMPTS, WINDOW = 5, 60  # wrong passwords per address, per this many seconds
LOCAL = ("localhost", "127.0.0.1")
PUBLIC = {("GET", "/"), ("GET", "/api/session"), ("POST", "/api/session"), ("POST", "/api/setup")}
MAX_PUBLIC_BODY = 4_000


def hash_password(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=2**26)


class Auth:
    def __init__(self, data_dir: Path):
        data_dir.mkdir(parents=True, exist_ok=True)
        self.path = data_dir / "auth.db"
        self.path.touch(mode=0o600)
        self.attempts: dict[str, deque] = defaultdict(deque)
        self.hashing = asyncio.Semaphore(2)  # each check takes 32 MB, so don't let them pile up
        with closing(self._db()) as db, db:
            db.executescript(
                """create table if not exists owner
                     (id integer primary key check (id = 1), salt blob, hash blob);
                   create table if not exists sessions (token text primary key, expires real);"""
            )

    def _db(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=5)

    def has_password(self) -> bool:
        with closing(self._db()) as db:
            return db.execute("select 1 from owner").fetchone() is not None

    def set_password(self, password: str, replace: bool = False) -> bool:
        """Save the password and sign out every browser. False if one exists already."""
        if len(password) < MIN_PASSWORD:
            raise ValueError(f"Use at least {MIN_PASSWORD} characters.")
        salt = secrets.token_bytes(16)
        row = (salt, hash_password(password, salt))
        verb = "replace" if replace else "ignore"
        with closing(self._db()) as db, db:
            changed = db.execute(f"insert or {verb} into owner values (1, ?, ?)", row).rowcount
            if changed > 0:
                db.execute("delete from sessions")
        return changed > 0

    def check_password(self, password: str) -> bool:
        with closing(self._db()) as db:
            row = db.execute("select salt, hash from owner").fetchone()
        return row is not None and hmac.compare_digest(hash_password(password, row[0]), row[1])

    def open_session(self) -> str:
        token, now = secrets.token_urlsafe(32), time.time()
        with closing(self._db()) as db, db:
            db.execute("delete from sessions where expires < ?", (now,))
            db.execute("insert into sessions values (?, ?)", (digest(token), now + SESSION_SECONDS))
        return token

    def valid_session(self, token: str | None) -> bool:
        if not token:
            return False
        with closing(self._db()) as db:
            found = db.execute(
                "select 1 from sessions where token = ? and expires > ?",
                (digest(token), time.time()),
            )
            return found.fetchone() is not None

    def close_session(self, token: str | None) -> None:
        with closing(self._db()) as db, db:
            db.execute("delete from sessions where token = ?", (digest(token or ""),))

    def allow_attempt(self, address: str) -> bool:
        """Count an attempt before checking it, so parallel guesses can't slip past the limit."""
        now = time.monotonic()
        for known in [a for a, times in self.attempts.items() if now - times[-1] > WINDOW]:
            del self.attempts[known]
        recent = self.attempts[address]
        while recent and now - recent[0] > WINDOW:
            recent.popleft()
        if len(recent) >= MAX_ATTEMPTS:
            return False
        recent.append(now)
        return True


def digest(token: str) -> str:
    """Sessions are stored hashed, so a leaked database can't be used to sign in."""
    return hashlib.sha256(token.encode()).hexdigest()


class RequireSession:
    """Plain ASGI middleware, so that live event streams pass through untouched."""

    def __init__(self, app, auth: Auth):
        self.app, self.auth = app, auth

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            if scope["type"] == "lifespan":
                await self.app(scope, receive, send)
            return  # there are no websockets
        request = Request(scope)
        if problem := self._problem(request):
            status, detail = problem
            await JSONResponse({"detail": detail}, status)(scope, receive, send)
        else:
            await self.app(scope, receive, send)

    def _problem(self, request: Request) -> tuple[int, str] | None:
        method, path = request.method, request.url.path
        # Browsers say where a request comes from. Other sites may not act through this one.
        site = request.headers.get("sec-fetch-site", "same-origin")
        if method not in ("GET", "HEAD") and site not in ("same-origin", "none"):
            return 403, "Requests from other websites are not accepted."
        if method == "GET" and path.startswith("/static/"):
            return None
        if (method, path) in PUBLIC:
            size = request.headers.get("content-length", "")
            if method == "POST" and not (size.isdecimal() and int(size) <= MAX_PUBLIC_BODY):
                return 413, "The request is too large."
            return None
        if not self.auth.valid_session(request.cookies.get(COOKIE)):
            return 401, "Sign in to continue."
        return None
