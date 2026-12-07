import pytest
from fastapi.testclient import TestClient

from bookr_analyst import api, auth
from bookr_analyst.auth import AdminAuth, BackendUnreachable, check_config


class FakeBackend:
    """Stands in for Bookkr's admin API; records every call."""

    def __init__(self, login_ok=True, me_status=200, refresh_ok=True, down=False):
        self.login_ok, self.me_status, self.refresh_ok, self.down = login_ok, me_status, refresh_ok, down
        self.me_statuses = None  # optional list of successive /me answers
        self.calls = []

    def post(self, path, body):
        self.calls.append(("POST", path))
        if self.down:
            raise BackendUnreachable("down")
        if path == "/v1/admin/auth/login":
            ok = self.login_ok
        elif path == "/v1/admin/auth/refresh":
            ok = self.refresh_ok
        else:
            return 200, {}
        return (200, {"data": {"accessToken": "A2", "refreshToken": "R2"}}) if ok else (401, {})

    def get(self, path, bearer):
        self.calls.append(("GET", path, bearer))
        if self.down:
            raise BackendUnreachable("down")
        if self.me_statuses:
            return self.me_statuses.pop(0)
        return self.me_status


def login(a, ip="1.2.3.4", now=1000.0):
    return a.login("a@b.c", "pw", ip, now)


def test_login_then_valid():
    a = AdminAuth(FakeBackend())
    r = login(a)
    assert len(r["id"]) >= 43
    assert a.is_valid(r["id"], 1001.0)


def test_wrong_password_invalid():
    assert login(AdminAuth(FakeBackend(login_ok=False))) == {"error": "invalid"}


def test_locks_after_ten_failures_for_15_minutes():
    b = FakeBackend(login_ok=False)
    a = AdminAuth(b)
    for _ in range(10):
        assert login(a) == {"error": "invalid"}
    b.login_ok = True
    assert login(a, now=1000.0) == {"error": "locked"}
    assert "id" in login(a, now=1000.0 + 901)


def test_lockout_is_per_ip():
    b = FakeBackend(login_ok=False)
    a = AdminAuth(b)
    for _ in range(10):
        login(a)
    b.login_ok = True
    assert "id" in login(a, ip="9.9.9.9")


def test_verifies_at_most_once_a_minute():
    b = FakeBackend(me_status=401, refresh_ok=False)
    a = AdminAuth(b)
    sid = login(a)["id"]
    assert a.is_valid(sid, 1030.0)
    assert not any(c[0] == "GET" for c in b.calls)
    assert not a.is_valid(sid, 1061.0)


def test_refreshes_token_on_401():
    b = FakeBackend()
    b.me_statuses = [401, 200]
    a = AdminAuth(b)
    sid = login(a)["id"]
    assert a.is_valid(sid, 1061.0)
    assert b.calls[-1][2] == "A2"
    assert a._sessions[sid]["accessToken"] == "A2"
    assert a._sessions[sid]["refreshToken"] == "R2"


def test_backend_down_keeps_session():
    b = FakeBackend()
    a = AdminAuth(b)
    sid = login(a)["id"]
    b.down = True
    assert a.is_valid(sid, 1061.0)


def test_backend_down_backs_off_verification():
    """One failed verification against an unreachable backend is trusted for VERIFY_S: the next requests make no
    call, so a hanging backend doesn't make every request wait out its own TIMEOUT_S."""
    b = FakeBackend()
    a = AdminAuth(b)
    sid = login(a)["id"]
    b.down = True
    assert a.is_valid(sid, 1061.0)
    tried = len(b.calls)
    assert a.is_valid(sid, 1062.0) and a.is_valid(sid, 1061.0 + 59)
    assert len(b.calls) == tried
    assert a.is_valid(sid, 1061.0 + 61) and len(b.calls) == tried + 1  # then asks again


def test_hanging_backend_is_asked_once_by_queued_requests():
    import threading
    import time

    class Hanging(FakeBackend):
        def get(self, path, bearer):
            self.calls.append(("GET", path, bearer))
            time.sleep(0.05)  # stands in for the 15 s timeout
            raise BackendUnreachable("timed out")

    b = Hanging()
    a = AdminAuth(b)
    sid = login(a)["id"]
    results = []
    threads = [threading.Thread(target=lambda: results.append(a.is_valid(sid, 1061.0))) for _ in range(5)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert results == [True] * 5
    assert sum(c[0] == "GET" for c in b.calls) == 1


def test_backend_down_at_login_raises():
    with pytest.raises(BackendUnreachable):
        login(AdminAuth(FakeBackend(down=True)))


def test_session_expires_after_7_days():
    a = AdminAuth(FakeBackend())
    sid = login(a)["id"]
    assert a.is_valid(sid, 1000.0 + 7 * 86400 - 1)
    assert not a.is_valid(sid, 1000.0 + 7 * 86400 + 1)


def test_logout_ends_session():
    b = FakeBackend()
    a = AdminAuth(b)
    sid = login(a)["id"]
    a.logout(sid)
    assert not a.is_valid(sid, 1001.0)
    assert ("POST", "/v1/admin/auth/logout") in b.calls
    a.logout(None)  # no session: nothing to do


def test_unknown_or_missing_session_invalid():
    a = AdminAuth(FakeBackend())
    assert not a.is_valid(None, 1.0)
    assert not a.is_valid("nope", 1.0)


def test_check_config():
    with pytest.raises(RuntimeError, match="BACKEND_URL is required on Render"):
        check_config({"RENDER": "true"}, "")
    check_config({}, "")
    check_config({"RENDER": "true"}, "https://api.example")


# Endpoints ----------------------------------------------------------------


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(auth, "_auth", AdminAuth(FakeBackend()))
    return TestClient(api.app)


def test_api_needs_login(client):
    r = client.get("/api/home")
    assert r.status_code == 401 and r.json() == {"detail": "Log in"}


def test_api_docs_are_off(client):
    assert (api.app.docs_url, api.app.redoc_url, api.app.openapi_url) == (None, None, None)
    for url in ("/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"):
        r = client.get(url)
        assert "swagger" not in r.text.lower() and "redoc" not in r.text.lower() and '"openapi"' not in r.text, url


def test_health_is_open(client):
    assert client.get("/api/health").status_code == 200


def test_login_sets_cookie_and_unlocks_me(client):
    r = client.post("/api/auth/login", json={"email": "a@b.c", "password": "pw"})
    assert r.status_code == 200 and r.json() == {"ok": True}
    cookie = r.headers["set-cookie"]
    assert "ba_session=" in cookie and "HttpOnly" in cookie
    assert "SameSite=lax" in cookie and "Path=/" in cookie and "Max-Age=604800" in cookie
    assert "Secure" not in cookie
    me = client.get("/api/auth/me")
    assert me.status_code == 200 and me.json() == {"ok": True, "login": True}


def test_login_cookie_is_secure_on_https(client):
    r = TestClient(api.app, base_url="https://testserver").post(
        "/api/auth/login", json={"email": "a@b.c", "password": "pw"})
    assert "Secure" in r.headers["set-cookie"]


def test_logout_clears_session(client):
    client.post("/api/auth/login", json={"email": "a@b.c", "password": "pw"})
    assert client.post("/api/auth/logout").status_code == 200
    assert client.get("/api/auth/me").status_code == 401


def test_bad_login(monkeypatch):
    monkeypatch.setattr(auth, "_auth", AdminAuth(FakeBackend(login_ok=False)))
    r = TestClient(api.app).post("/api/auth/login", json={"email": "a@b.c", "password": "x"})
    assert r.status_code == 401 and r.json() == {"detail": "Wrong email or password"}


def test_bad_body_is_400(client):
    assert client.post("/api/auth/login", json={"email": 1}).status_code == 400
    assert client.post("/api/auth/login", content=b"nope").status_code == 400


def test_lockout_is_429(monkeypatch):
    monkeypatch.setattr(auth, "_auth", AdminAuth(FakeBackend(login_ok=False)))
    c = TestClient(api.app)
    for _ in range(10):
        c.post("/api/auth/login", json={"email": "a@b.c", "password": "x"})
    r = c.post("/api/auth/login", json={"email": "a@b.c", "password": "x"})
    assert r.status_code == 429
    assert r.json() == {"detail": "Too many attempts. Try again in 15 minutes."}


def test_backend_down_is_503(monkeypatch):
    monkeypatch.setattr(auth, "_auth", AdminAuth(FakeBackend(down=True)))
    r = TestClient(api.app).post("/api/auth/login", json={"email": "a@b.c", "password": "pw"})
    assert r.status_code == 503
    assert r.json() == {"detail": "Couldn't reach Bookkr to check the login"}


def test_login_off(monkeypatch):
    monkeypatch.setattr(auth, "_auth", None)
    r = TestClient(api.app).get("/api/auth/me")
    assert r.json() == {"ok": True, "login": False}


# The real HTTP client, against a throwaway local server ---------------------


def test_urllib_http_round_trip_and_errors():
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body):
            raw = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_POST(self):
            n = int(self.headers["Content-Length"])
            got = json.loads(self.rfile.read(n))
            self._send(200 if got.get("ok") else 401, {"echo": got})

        def do_GET(self):
            self._send(200 if self.headers.get("Authorization") == "Bearer T" else 403, {})

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        http = auth.UrllibHttp(f"http://127.0.0.1:{srv.server_port}/")
        assert http.post("/x", {"ok": 1}) == (200, {"echo": {"ok": 1}})
        assert http.post("/x", {}) == (401, {"echo": {}})
        assert http.get("/me", "T") == 200 and http.get("/me", "bad") == 403
    finally:
        srv.shutdown()
    with pytest.raises(BackendUnreachable):
        auth.UrllibHttp("http://127.0.0.1:1").post("/x", {})


# Review fixes -----------------------------------------------------------------


def test_parallel_verification_refreshes_once():
    import threading
    import time

    class Rotating(FakeBackend):
        def __init__(self):
            super().__init__()
            self.good, self.refreshes = "A1", 0

        def post(self, path, body):
            if path == "/v1/admin/auth/refresh":
                time.sleep(0.05)
                self.refreshes += 1
                if body["refreshToken"] != "R1" or self.refreshes > 1:
                    return 401, {}  # a rotated refresh token cannot be used twice
                self.good = "A2"
                return 200, {"data": {"accessToken": "A2", "refreshToken": "R2"}}
            if path == "/v1/admin/auth/login":
                return 200, {"data": {"accessToken": "A1", "refreshToken": "R1"}}
            return 200, {}

        def get(self, path, bearer):
            time.sleep(0.02)
            return 200 if bearer == self.good else 401

    b = Rotating()
    a = AdminAuth(b)
    sid = login(a)["id"]
    b.good = "A2"  # the access token expired
    results = []
    threads = [threading.Thread(target=lambda: results.append(a.is_valid(sid, 1100.0))) for _ in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert results == [True] * 6
    assert b.refreshes == 1


def test_5xx_at_login_is_backend_down_and_not_a_failure():
    class Five(FakeBackend):
        def post(self, path, body):
            return (503, {}) if self.login_ok is False else super().post(path, body)

    b = Five(login_ok=False)
    a = AdminAuth(b)
    for _ in range(10):
        with pytest.raises(BackendUnreachable):
            login(a)
    b.login_ok = True
    assert "id" in login(a)


def test_5xx_endpoint_is_503(monkeypatch):
    class Five(FakeBackend):
        def post(self, path, body):
            return 502, {}

    monkeypatch.setattr(auth, "_auth", AdminAuth(Five()))
    r = TestClient(api.app).post("/api/auth/login", json={"email": "a@b.c", "password": "pw"})
    assert r.status_code == 503


def test_any_2xx_counts_as_success():
    class Created(FakeBackend):
        def post(self, path, body):
            status, data = super().post(path, body)
            return (201, data) if status == 200 else (status, data)

        def get(self, path, bearer):
            return 204 if bearer == "A2" else 401

    a = AdminAuth(Created())
    sid = login(a)["id"]
    assert a.is_valid(sid, 1061.0)  # 401 -> refresh answers 201 -> /me answers 204
    assert a._sessions[sid]["verifiedAt"] == 1061.0


def test_spa_never_serves_files_outside_dist(tmp_path):
    from fastapi import FastAPI

    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("SHELL")
    (dist / "app.js").write_text("ASSET")
    (tmp_path / "secret.txt").write_text("SECRET")
    mini = FastAPI()
    mini.add_api_route("/{path:path}", lambda path: api.serve_spa(dist, path))
    c = TestClient(mini)
    for url in ("/..%2Fsecret.txt", "/%2e%2e/secret.txt", "/..%2F..%2Fsecret.txt"):
        r = c.get(url)
        assert "SECRET" not in r.text, url
    assert c.get("/app.js").text == "ASSET"
    assert c.get("/nope").text == "SHELL"
    assert c.get("/").text == "SHELL"


def test_spa_serves_the_shell_for_a_nul_byte(tmp_path):
    from pathlib import Path

    from fastapi import FastAPI

    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("SHELL")
    assert Path(api.serve_spa(dist, "a\x00b").path) == (dist / "index.html").resolve()
    mini = FastAPI()
    mini.add_api_route("/{path:path}", lambda path: api.serve_spa(dist, path))
    r = TestClient(mini).get("/a%00b")
    assert r.status_code == 200 and r.text == "SHELL"
