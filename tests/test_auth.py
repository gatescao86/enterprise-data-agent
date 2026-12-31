"""Sign-in, sessions, CSRF, and who can see what in hosted mode (auth.py, server.py)."""

import time
from contextlib import closing
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from data_agent import auth, projects, schedules, server, usage, users, workspace
from data_agent import db as database


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(workspace, "ROOT", tmp_path)
    monkeypatch.setattr(server, "CONVERSATIONS", {})
    monkeypatch.setenv("AUTH", "on")
    monkeypatch.setenv("OWNER_EMAILS", "owner@example.com")
    monkeypatch.setenv("PUBLIC_URL", "https://demo.example.com")
    monkeypatch.setenv("GITHUB_CLIENT_ID", "id")
    monkeypatch.setenv("GITHUB_CLIENT_SECRET", "secret")
    auth.ATTEMPTS.clear()
    return TestClient(server.app, base_url="https://testserver", follow_redirects=False)


def as_user(client: TestClient, user: users.User) -> TestClient:
    client.cookies.set(auth.SESSION_COOKIE, users.new_session(user.id))
    client.headers["X-Requested-With"] = "fetch"
    return client


def sign_in_with_github(client, monkeypatch, email="t@example.com", account="42"):
    """The OAuth round trip with the provider's two calls faked."""
    monkeypatch.setattr(auth, "exchange", lambda provider, settings, code, verifier: "token")
    monkeypatch.setattr(auth, "identity", lambda provider, token: (account, email, "Tess"))
    start = client.get("/auth/github/login")
    assert start.status_code == 302
    state = parse_qs(urlparse(start.headers["location"]).query)["state"][0]
    return client.get(f"/auth/github/callback?code=abc&state={state}")


# ---- Sign-in -----------------------------------------------------------------------


def test_signed_out_requests_are_refused_except_public_ones(client):
    assert client.get("/api/conversations").status_code == 401
    assert client.get("/api/me").json() == {
        "signed_in": False,
        "hosted": True,
        "providers": ["github"],
    }
    assert client.get("/api/industries").status_code == 200


def test_the_oauth_round_trip_signs_in(client, monkeypatch):
    done = sign_in_with_github(client, monkeypatch)
    assert done.status_code == 302 and done.headers["location"] == "/"
    me = client.get("/api/me").json()
    assert me["signed_in"] and me["user"]["email"] == "t@example.com"
    assert me["user"]["role"] == "trial"
    assert me["live"]["available"]


def test_the_login_redirect_carries_state_and_pkce(client):
    start = client.get("/auth/github/login")
    query = parse_qs(urlparse(start.headers["location"]).query)
    assert query["redirect_uri"] == ["https://demo.example.com/auth/github/callback"]
    assert query["code_challenge_method"] == ["S256"]
    cookie = start.headers["set-cookie"]
    assert "HttpOnly" in cookie and "Secure" in cookie and "Path=/auth" in cookie


def test_owner_emails_make_owners(client, monkeypatch):
    sign_in_with_github(client, monkeypatch, email="owner@example.com")
    assert client.get("/api/me").json()["user"]["role"] == "owner"


def test_a_wrong_state_is_refused(client, monkeypatch):
    client.get("/auth/github/login")
    done = client.get("/auth/github/callback?code=abc&state=forged")
    assert done.headers["location"] == "/?signin=failed"
    assert not client.get("/api/me").json()["signed_in"]


def test_new_accounts_stop_at_the_daily_signup_limit(client, monkeypatch):
    usage.set_limit("daily.signups", 0)
    done = sign_in_with_github(client, monkeypatch)
    assert done.headers["location"] == "/?signin=full"


def test_unknown_providers_are_404(client):
    assert client.get("/auth/google/login").status_code == 404  # no GOOGLE_CLIENT_ID
    assert client.get("/auth/nope/login").status_code == 404


def test_logout_ends_the_session(client):
    as_user(client, users.sign_in("github", "1", "t@example.com", "T"))
    assert client.post("/auth/logout").status_code == 200
    assert client.get("/api/conversations").status_code == 401


def test_expired_sessions_are_refused(client):
    as_user(client, users.sign_in("github", "1", "t@example.com", "T"))
    with closing(database.connect()) as db, db:
        db.execute("UPDATE sessions SET expires = ?", (time.time() - 1,))
    assert client.get("/api/conversations").status_code == 401


def test_changes_need_the_csrf_header(client):
    as_user(client, users.sign_in("github", "1", "t@example.com", "T"))
    del client.headers["X-Requested-With"]
    refused = client.post("/api/conversations", json={"industry": "banking"})
    assert refused.status_code == 403
    client.headers["X-Requested-With"] = "fetch"
    assert client.post("/api/conversations", json={"industry": "banking"}).status_code == 200


def test_too_many_sign_in_attempts_are_refused(client):
    for _ in range(auth.ATTEMPTS_PER_MINUTE):
        client.get("/auth/github/login")
    assert client.get("/auth/github/login").status_code == 429


# ---- Who sees what ----------------------------------------------------------------------


@pytest.fixture
def two_users(client):
    """An owner with a chat, a project (with a chat, a file and a schedule), and a
    trial user. Returns (ids, owner, trial)."""
    owner = users.sign_in("google", "o", "owner@example.com", "Owner")
    trial = users.sign_in("github", "t", "t@example.com", "Trial")
    as_user(client, owner)
    chat = client.post("/api/conversations", json={"industry": "banking"}).json()["id"]
    project = client.post("/api/projects", json={"name": "P", "industry": "banking"}).json()["id"]
    project_chat = client.post("/api/conversations", json={"project_id": project}).json()["id"]
    client.put(f"/api/projects/{project}/files/notes.csv", content=b"a,b\n1,2\n")
    repeat = schedules.check("daily", "09:00", "UTC")
    schedule = schedules.create(project, "banking", "x", {}, repeat).id
    ids = {
        "conversation_id": chat,
        "project_id": project,
        "schedule_id": schedule,
        "project_chat": project_chat,
    }
    return ids, owner, trial


# Enough fields for every request body to pass validation, so a refusal is the
# route's own check.
ANY_BODY = {
    "text": "x",
    "path": "outputs/a.md",
    "names": ["notes.csv"],
    "name": "other.csv",
    "base_version": "v",
    "ops": [{"op": "set"}],
    "values": {"daily.runs": 1},
}
OWNED = {"conversation_id", "project_id", "schedule_id"}


def test_no_route_reaches_another_users_data(client, two_users):
    ids, _, trial = two_users
    as_user(client, trial)
    checked = 0
    for route in server.app.routes:
        if not isinstance(route, APIRoute) or not OWNED & set(route.param_convertors):
            continue
        values = {**ids, "proposal_id": "p", "name": "notes.csv", "path": "outputs/a.md"}
        url = route.path.replace(":path}", "}").format(
            **{k: values.get(k, "x") for k in route.param_convertors}
        )
        for method in route.methods:
            response = client.request(method, url, json=ANY_BODY)
            assert response.status_code in (403, 404), (method, url, response.status_code)
            checked += 1
    assert checked >= 31  # every route with an owned id in its path


def test_lists_show_only_the_users_own_data(client, two_users):
    _, _, trial = two_users
    as_user(client, trial)
    assert client.get("/api/conversations").json() == []
    assert client.get("/api/projects").json() == []
    assert client.get("/api/files").json() == []
    assert client.get("/api/schedules").json() == []


def test_demo_projects_are_readable_by_everyone_but_read_only(client, two_users):
    ids, owner, trial = two_users
    as_user(client, owner)
    assert (
        client.patch(f"/api/projects/{ids['project_id']}", json={"demo": True}).status_code == 200
    )
    as_user(client, trial)
    listed = client.get("/api/projects").json()
    assert [(p["id"], p["demo"], p["read_only"]) for p in listed] == [
        (ids["project_id"], True, True)
    ]
    project = client.get(f"/api/projects/{ids['project_id']}").json()
    assert project["read_only"] and project["conversations"]
    assert client.get(f"/api/projects/{ids['project_id']}/files/notes.csv").status_code == 200
    chat = client.get(f"/api/conversations/{ids['project_chat']}")
    assert chat.status_code == 200 and chat.json()["read_only"]
    message = client.post(f"/api/conversations/{ids['project_chat']}/messages", json={"text": "x"})
    assert message.status_code == 403
    assert (
        client.patch(f"/api/projects/{ids['project_id']}", json={"name": "Mine"}).status_code == 403
    )
    new_chat = client.post("/api/conversations", json={"project_id": ids["project_id"]})
    assert new_chat.status_code == 403
    assert client.get(f"/api/conversations/{ids['conversation_id']}").status_code == 404


def test_only_owners_mark_demos_and_schedule(client, two_users):
    _, _, trial = two_users
    as_user(client, trial)
    mine = client.post("/api/projects", json={"name": "Mine", "industry": "banking"}).json()["id"]
    assert client.patch(f"/api/projects/{mine}", json={"demo": True}).status_code == 403
    body = {"industry": "banking", "workflow_id": "x", "frequency": "daily", "time": "09:00"}
    assert client.post("/api/schedules", json={**body, "timezone": "UTC"}).status_code == 403


def test_deleting_the_account_deletes_its_data(client, two_users):
    ids, owner, _ = two_users
    as_user(client, owner)
    assert client.delete("/api/me").status_code == 200
    assert projects.get(ids["project_id"]) is None
    assert ids["conversation_id"] not in server.CONVERSATIONS
    assert users.get(owner.id) is None
    assert client.get("/api/conversations").status_code == 401


def test_inactive_trial_accounts_are_purged_once_a_day(client, two_users):
    ids, owner, trial = two_users
    as_user(client, trial)
    mine = client.post("/api/conversations", json={"industry": "banking"}).json()["id"]
    with closing(database.connect()) as db, db:
        db.execute("UPDATE users SET last_seen = 0")  # everyone, long ago
    assert server.purge_inactive_trials() == 1  # owners are kept
    assert users.get(trial.id) is None and mine not in server.CONVERSATIONS
    assert users.get(owner.id) is not None and projects.get(ids["project_id"])
    assert server.purge_inactive_trials() == 0  # already ran today
    assert usage.claim_daily("other job")
