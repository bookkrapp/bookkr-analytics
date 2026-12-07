"""Login with the Bookkr admin account, as on the Bookkr Ops board.

This service keeps no passwords. It forwards the login to Bookkr's backend, keeps the resulting tokens on the server
against a random session cookie, and asks the backend whether they are still good. The browser only ever sees the
random cookie value, never a token. Sessions live in memory, so a restart logs everyone out.
"""
from __future__ import annotations

import json
import os
import secrets
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Mapping

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from .config import settings

COOKIE = "ba_session"
SESSION_S = 7 * 86400
# How long a successful /me is trusted, so a page refresh doesn't hammer the backend.
VERIFY_S = 60
MAX_FAILURES = 10
FAILURE_WINDOW_S = 900
TIMEOUT_S = 15
OPEN_PATHS = ("/api/health", "/api/auth/login")


def _ok(status: int) -> bool:
    return 200 <= status < 300


class BackendUnreachable(RuntimeError):
    """Bookkr's backend could not be reached (connection error or timeout)."""


class UrllibHttp:
    """Minimal JSON client for the Bookkr backend, standard library only."""

    def __init__(self, base_url: str):
        self.base = base_url.rstrip("/")

    def _send(self, req: urllib.request.Request) -> tuple[int, dict]:
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT_S) as res:
                status, raw = res.status, res.read()
        except urllib.error.HTTPError as e:  # an answer, just not a good one
            status, raw = e.code, e.read()
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise BackendUnreachable(type(e).__name__) from None
        try:
            body = json.loads(raw)
        except ValueError:
            body = {}
        return status, body if isinstance(body, dict) else {}

    def post(self, path: str, body: dict) -> tuple[int, dict]:
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json"})
        return self._send(req)

    def get(self, path: str, bearer: str) -> int:
        req = urllib.request.Request(self.base + path, headers={"Authorization": f"Bearer {bearer}"})
        return self._send(req)[0]


class AdminAuth:
    def __init__(self, http):
        self._http = http
        self._lock = threading.Lock()
        self._sessions: dict[str, dict] = {}
        self._failures: dict[str, dict] = {}

    def _locked_out(self, ip: str, now: float) -> bool:
        seen = self._failures.get(ip)
        if not seen or now - seen["since"] > FAILURE_WINDOW_S:
            return False
        return seen["count"] >= MAX_FAILURES

    def _note_failure(self, ip: str, now: float) -> None:
        seen = self._failures.get(ip)
        if not seen or now - seen["since"] > FAILURE_WINDOW_S:
            self._failures[ip] = {"count": 1, "since": now}
        else:
            seen["count"] += 1

    def login(self, email: str, password: str, ip: str, now: float) -> dict:
        """{"id": ...} on success, {"error": "invalid" | "locked"}. Raises BackendUnreachable if the backend is down."""
        with self._lock:
            if self._locked_out(ip, now):
                return {"error": "locked"}
        status, body = self._http.post("/v1/admin/auth/login", {"email": email, "password": password})
        if status >= 500:  # behind a proxy "backend down" arrives as 502/503: not a wrong password
            raise BackendUnreachable(f"HTTP {status}")
        data = body.get("data") if _ok(status) else None
        if not isinstance(data, dict) or not data.get("accessToken"):
            with self._lock:
                self._note_failure(ip, now)
            return {"error": "invalid"}
        sid = secrets.token_urlsafe(32)
        with self._lock:
            self._failures.pop(ip, None)
            self._sessions[sid] = {"accessToken": data["accessToken"], "refreshToken": data.get("refreshToken"),
                                   "expiresAt": now + SESSION_S, "verifiedAt": now,
                                   "verify": threading.Lock()}
        return {"id": sid}

    def _refresh(self, session: dict) -> bool:
        status, body = self._http.post("/v1/admin/auth/refresh", {"refreshToken": session["refreshToken"]})
        data = body.get("data") if _ok(status) else None
        if not isinstance(data, dict) or not data.get("accessToken"):
            return False
        session["accessToken"], session["refreshToken"] = data["accessToken"], data.get("refreshToken")
        return True

    def is_valid(self, sid: str | None, now: float) -> bool:
        """True while the session is live and the backend still accepts its admin."""
        with self._lock:
            session = self._sessions.get(sid) if sid else None
            if session is None:
                return False
            if now > session["expiresAt"]:
                del self._sessions[sid]
                return False
            if now - session["verifiedAt"] < VERIFY_S:
                return True
            verify = session["verify"]
        # One verification per session at a time: parallel requests wait, then see the fresh verifiedAt.
        # (Several refreshes with one rotating refresh token would log the user out.)
        with verify:
            with self._lock:
                if self._sessions.get(sid) is not session:
                    return False
                if now - session["verifiedAt"] < VERIFY_S:
                    return True
                token = session["accessToken"]
            try:
                status = self._http.get("/v1/admin/auth/me", token)
                if status == 401 and self._refresh(session):
                    status = self._http.get("/v1/admin/auth/me", session["accessToken"])
            except BackendUnreachable:
                # A backend outage must not lock you out of the page that reports it. Back off for VERIFY_S, so
                # the requests queued on `verify` don't each wait out their own TIMEOUT_S call to a hanging backend.
                with self._lock:
                    session["verifiedAt"] = now
                return True
            with self._lock:
                if status in (401, 403):
                    self._sessions.pop(sid, None)
                    return False
                if _ok(status):
                    session["verifiedAt"] = now
            return True

    def logout(self, sid: str | None) -> None:
        with self._lock:
            session = self._sessions.pop(sid, None) if sid else None
        if session:
            try:
                self._http.post("/v1/admin/auth/logout", {"refreshToken": session["refreshToken"]})
            except BackendUnreachable:
                pass


def check_config(env: Mapping[str, str], backend_url: str) -> None:
    if env.get("RENDER") and not backend_url:
        raise RuntimeError("BACKEND_URL is required on Render: people sign in with their Bookkr admin account")


check_config(os.environ, settings.backend_url)
_auth: AdminAuth | None = AdminAuth(UrllibHttp(settings.backend_url)) if settings.backend_url else None


def _clock() -> float:
    return time.time()


def _set_cookie(response: JSONResponse, request: Request, sid: str, max_age: int) -> None:
    response.set_cookie(COOKIE, sid, max_age=max_age, path="/", httponly=True, samesite="lax",
                        secure=request.url.scheme == "https")


def install(app: FastAPI) -> None:
    @app.middleware("http")
    async def _login_required(request: Request, call_next):
        a = _auth
        path = request.url.path
        if a is not None and path.startswith("/api/") and path not in OPEN_PATHS:
            if not await run_in_threadpool(a.is_valid, request.cookies.get(COOKIE), _clock()):
                return JSONResponse({"detail": "Log in"}, status_code=401)
        return await call_next(request)

    @app.post("/api/auth/login")
    async def login(request: Request):
        try:
            body = await request.json()
        except ValueError:
            body = None
        email = body.get("email") if isinstance(body, dict) else None
        password = body.get("password") if isinstance(body, dict) else None
        if not isinstance(email, str) or not isinstance(password, str):
            return JSONResponse({"detail": "Bad request"}, status_code=400)
        a = _auth
        if a is None:
            return JSONResponse({"detail": "Login is not set up"}, status_code=404)
        ip = request.client.host if request.client else ""
        try:
            result = await run_in_threadpool(a.login, email, password, ip, _clock())
        except BackendUnreachable:
            return JSONResponse({"detail": "Couldn't reach Bookkr to check the login"}, status_code=503)
        if result.get("error") == "locked":
            return JSONResponse({"detail": "Too many attempts. Try again in 15 minutes."}, status_code=429)
        if "error" in result:
            return JSONResponse({"detail": "Wrong email or password"}, status_code=401)
        response = JSONResponse({"ok": True})
        _set_cookie(response, request, result["id"], SESSION_S)
        return response

    @app.post("/api/auth/logout")
    async def logout(request: Request):
        if _auth is not None:
            await run_in_threadpool(_auth.logout, request.cookies.get(COOKIE))
        response = JSONResponse({"ok": True})
        response.delete_cookie(COOKIE, path="/")
        return response

    @app.get("/api/auth/me")
    def me():
        return {"ok": True, "login": _auth is not None}
