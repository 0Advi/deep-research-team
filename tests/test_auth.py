import io
import re

import pytest
from fastapi.testclient import TestClient

from research_team import auth as auth_module
from research_team import password as password_command
from research_team.auth import COOKIE, Auth
from research_team.server import create_app

PASSWORD = {"password": "correct horse battery"}


@pytest.fixture
def visitor(deps):
    """A browser that has not signed in, on a server without a password."""
    app = create_app(deps.settings, deps)
    with TestClient(app, base_url="http://localhost", client=("1.1.1.1", 1)) as client:
        yield client


def test_everything_but_the_sign_in_page_needs_a_session(visitor):
    paths = visitor.app.openapi()["paths"]
    calls = [(m, re.sub(r"{\w+}", "x", p)) for p, methods in paths.items() for m in methods]
    calls += [("get", "/docs"), ("get", "/openapi.json"), ("get", "/nothing")]
    open_calls = set()
    for method, path in calls:
        visitor.cookies.clear()  # the set-up call signs in
        if visitor.request(method, path, json=PASSWORD).status_code != 401:
            open_calls.add((method, path))
    # Signing in answers 401 or 204, depending on whether set-up came first.
    allowed = {("get", "/"), ("get", "/api/session"), ("post", "/api/setup")}
    allowed.add(("get", "/.well-known/agent-card.json"))
    assert open_calls - {("post", "/api/session")} == allowed
    visitor.cookies.clear()
    assert visitor.get("/api/runs").status_code == 401
    assert visitor.get("/static/app.js").status_code == 200
    assert visitor.get("/static/../api/runs").status_code == 401


def test_set_up_sign_out_and_sign_in(visitor):
    assert visitor.get("/api/session").json()["can_set_up"]
    assert visitor.post("/api/setup", json={"password": "short"}).status_code == 422
    first = visitor.post("/api/setup", json=PASSWORD)
    assert first.status_code == 204 and visitor.get("/api/runs").status_code == 200
    cookie = first.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie and "secure" not in cookie
    assert visitor.post("/api/setup", json=PASSWORD).status_code == 409

    stolen = visitor.cookies[COOKIE]
    assert visitor.delete("/api/session").status_code == 204
    visitor.cookies.set(COOKIE, stolen)
    assert visitor.get("/api/runs").status_code == 401  # ended on the server, not just forgotten
    visitor.cookies.clear()
    assert visitor.post("/api/session", json={"password": "wrong"}).status_code == 401
    assert visitor.post("/api/session", json=PASSWORD).status_code == 204
    assert visitor.get("/api/runs").status_code == 200


def test_guessing_is_limited(visitor, monkeypatch):
    visitor.post("/api/setup", json=PASSWORD)
    visitor.cookies.clear()
    codes = [visitor.post("/api/session", json={"password": "x"}).status_code for _ in range(6)]
    assert codes == [401] * 5 + [429]
    assert visitor.post("/api/session", json=PASSWORD).status_code == 429
    monkeypatch.setattr(auth_module, "WINDOW", -1)
    assert visitor.post("/api/session", json=PASSWORD).status_code == 204


def test_other_websites_and_large_bodies_are_refused(visitor):
    cross = {"sec-fetch-site": "cross-site"}
    assert visitor.post("/api/setup", json=PASSWORD, headers=cross).status_code == 403
    assert visitor.post("/api/setup", content=b"x" * 5000).status_code == 413
    assert visitor.post("/api/setup", content=iter([b"x"])).status_code == 413  # no length given
    assert visitor.get("/api/session").json()["can_set_up"]


def test_online_the_password_is_set_on_the_server_and_cookies_need_https(deps):
    deps.settings.bind_host, deps.settings.allowed_hosts = "0.0.0.0", "research.example"
    app = create_app(deps.settings, deps)
    with TestClient(app, base_url="https://research.example") as client:
        assert client.get("/api/session").json()["can_set_up"] is False
        assert client.post("/api/setup", json=PASSWORD).status_code == 403
        Auth(deps.settings.data_dir).set_password(PASSWORD["password"])
        reply = client.post("/api/session", json=PASSWORD)
        assert reply.status_code == 204 and "secure" in reply.headers["set-cookie"].lower()
        assert client.get("/api/runs").status_code == 200


def test_expired_sessions_end(tmp_path, monkeypatch):
    auth = Auth(tmp_path)
    monkeypatch.setattr(auth_module, "SESSION_SECONDS", -1)
    assert not auth.valid_session(auth.open_session())
    assert auth.path.stat().st_mode & 0o077 == 0  # only this user can read the file


def test_password_command_replaces_the_password_and_signs_out(deps, monkeypatch):
    auth = Auth(deps.settings.data_dir)
    auth.set_password("the old password")
    token = auth.open_session()
    monkeypatch.setattr(password_command, "load_settings", lambda: deps.settings)
    monkeypatch.setattr("sys.stdin", io.StringIO("short\n"))
    with pytest.raises(SystemExit):
        password_command.main()
    assert auth.valid_session(token)
    monkeypatch.setattr("sys.stdin", io.StringIO("the new password\n"))
    password_command.main()
    assert auth.check_password("the new password") and not auth.check_password("the old password")
    assert not auth.valid_session(token)
