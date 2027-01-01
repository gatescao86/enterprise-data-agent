"""Tests for the web API, with the agent replaced by a fake that yields events."""

import json
import time
from pathlib import Path
from types import SimpleNamespace

import anyio
import pytest
from fastapi.testclient import TestClient

from data_agent import agent, conversations, schedules, server, workspace
from data_agent.conversations import Conversation

# A project of the user's own, not made by a workflow.
PLAIN = {"workflow": False, "demo": False, "read_only": False}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(workspace, "ROOT", tmp_path)
    monkeypatch.setattr(server, "CONVERSATIONS", {})
    return TestClient(server.app)


@pytest.fixture
def fake_agent(monkeypatch):
    """Replace run_turn with a fake that records questions and yields two events."""
    questions = []

    def run_turn(conversation, text, files, document=None):
        questions.append(text)
        yield {"type": "tool_start", "id": "t1", "name": "run_sql", "input": {"sql": "SELECT 1"}}
        yield {"type": "answer", "text": f"You said: {text}"}

    monkeypatch.setattr(agent, "run_turn", run_turn)
    return questions


def parse_sse(body: str) -> list[dict]:
    """Turn 'event: x\\ndata: {...}\\n\\n' blocks back into event dicts."""
    events = []
    for block in body.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines())
        event = json.loads(lines["data"])
        assert lines["event"] == event["type"]
        events.append(event)
    return events


def new_conversation(client) -> str:
    response = client.post("/api/conversations", json={"industry": "banking"})
    assert response.status_code == 200
    return response.json()["id"]


def test_create_conversation_makes_a_workspace(client, tmp_path):
    conversation_id = new_conversation(client)
    assert (tmp_path / conversation_id / "outputs").is_dir()


def test_message_streams_events_then_done(client, fake_agent):
    conversation_id = new_conversation(client)
    response = client.post(f"/api/conversations/{conversation_id}/messages", json={"text": "hi"})

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert [e["type"] for e in parse_sse(response.text)] == ["tool_start", "answer", "done"]
    assert fake_agent == ["hi"]


def test_lock_is_released_after_a_turn(client, fake_agent):
    conversation_id = new_conversation(client)
    url = f"/api/conversations/{conversation_id}/messages"
    client.post(url, json={"text": "one"})
    client.post(url, json={"text": "two"})
    assert fake_agent == ["one", "two"]


def test_unknown_conversation_is_404(client):
    response = client.post("/api/conversations/nope/messages", json={"text": "hi"})
    assert response.status_code == 404


def test_busy_conversation_is_409(client, fake_agent):
    conversation_id = new_conversation(client)
    server.CONVERSATIONS[conversation_id].lock.acquire()  # pretend a turn is running

    response = client.post(f"/api/conversations/{conversation_id}/messages", json={"text": "hi"})
    assert response.status_code == 409
    assert fake_agent == []


@pytest.mark.parametrize("body", [{}, {"text": ""}, {"text": "x" * 10_001}])
def test_bad_message_is_422(client, body):
    conversation_id = new_conversation(client)
    response = client.post(f"/api/conversations/{conversation_id}/messages", json=body)
    assert response.status_code == 422


def test_real_disconnect_stops_the_turn_and_frees_the_lock(client, monkeypatch):
    """Play a disconnect through the ASGI protocol, the way uvicorn does.

    ClosingStreamingResponse must close the generator to release the lock.
    """
    closed = []

    def endless_turn(conversation, text, files, document=None):
        try:
            while True:  # runs until closed
                time.sleep(0.01)
                yield {"type": "text_delta", "text": "."}
        finally:
            closed.append(True)

    monkeypatch.setattr(agent, "run_turn", endless_turn)
    conversation_id = new_conversation(client)
    conversation = server.CONVERSATIONS[conversation_id]
    response = server.send_message(conversation_id, server.Message(text="hi"))

    async def browser_that_leaves_after_the_first_event():
        left = anyio.Event()

        async def receive():
            await left.wait()
            return {"type": "http.disconnect"}

        async def send(message):
            if message.get("body"):
                left.set()

        scope = {"type": "http", "asgi": {"spec_version": "2.3"}}
        with anyio.fail_after(5):
            await response(scope, receive, send)

    anyio.run(browser_that_leaves_after_the_first_event)

    assert closed == [True]
    assert not conversation.lock.locked()
    assert conversation.turns[0]["events"][-1]["message"] == "Stopped before finishing."


# --- Listing and reopening conversations -----------------------------------


def test_list_is_newest_first_with_titles(client, fake_agent):
    first = new_conversation(client)
    second = new_conversation(client)
    client.post(f"/api/conversations/{first}/messages", json={"text": "Top banks by deposits?"})
    client.post(f"/api/conversations/{second}/messages", json={"text": "x" * 100})

    listed = client.get("/api/conversations").json()

    assert [c["id"] for c in listed] == [second, first]
    assert listed[1]["title"] == "Top banks by deposits?"
    assert listed[0]["title"] == "x" * 57 + "..."  # long questions are shortened


def test_new_conversation_has_a_placeholder_title(client):
    new_conversation(client)
    assert client.get("/api/conversations").json()[0]["title"] == "New conversation"


def test_get_conversation_replays_the_turns(client, fake_agent):
    conversation_id = new_conversation(client)
    url = f"/api/conversations/{conversation_id}"
    client.post(f"{url}/messages", json={"text": "one"})
    client.post(f"{url}/messages", json={"text": "two"})

    body = client.get(url).json()

    assert body["busy"] is False
    assert [t["question"] for t in body["turns"]] == ["one", "two"]
    # The same events the live stream sent, ending with done.
    assert [e["type"] for e in body["turns"][1]["events"]] == ["tool_start", "answer", "done"]
    assert body["turns"][1]["events"][1]["text"] == "You said: two"


def test_get_conversation_shows_busy_while_a_turn_runs(client):
    conversation_id = new_conversation(client)
    server.CONVERSATIONS[conversation_id].lock.acquire()
    assert client.get(f"/api/conversations/{conversation_id}").json()["busy"] is True


def test_get_unknown_conversation_is_404(client):
    assert client.get("/api/conversations/nope").status_code == 404


def test_failed_turn_keeps_its_error_in_the_transcript(client, monkeypatch):
    def run_turn(conversation, text, files, document=None):
        yield {"type": "error", "message": "APIError: overloaded"}

    monkeypatch.setattr(agent, "run_turn", run_turn)
    conversation_id = new_conversation(client)
    client.post(f"/api/conversations/{conversation_id}/messages", json={"text": "hi"})

    events = client.get(f"/api/conversations/{conversation_id}").json()["turns"][0]["events"]
    assert [e["type"] for e in events] == ["error", "done"]


def test_disconnect_mid_turn_is_recorded_as_stopped(client, fake_agent):
    """A disconnect is recorded in the transcript."""
    conversation_id = new_conversation(client)
    conversation = server.CONVERSATIONS[conversation_id]

    stream = server.stream_turn(conversation, "hi")
    next(stream)  # the first event (tool_start) was sent...
    stream.close()  # ...then the browser disconnected

    events = conversation.turns[0]["events"]
    assert [e["type"] for e in events] == ["tool_start", "error"]
    assert events[-1]["message"] == "Stopped before finishing."
    assert not conversation.lock.locked()


def test_conversations_survive_a_restart(client, fake_agent):
    conversation_id = new_conversation(client)
    client.post(f"/api/conversations/{conversation_id}/messages", json={"text": "hi"})

    server.CONVERSATIONS.clear()  # simulates a restart
    with TestClient(server.app) as restarted:  # `with` runs the lifespan startup
        assert restarted.get("/api/conversations").json() == [
            {"id": conversation_id, "title": "hi", "project_id": None, "industry": "banking"}
        ]
        replay = restarted.get(f"/api/conversations/{conversation_id}").json()

    assert replay["busy"] is False
    assert replay["turns"] == [
        {
            "question": "hi",
            "files": [],
            "events": [
                {"type": "tool_start", "id": "t1", "name": "run_sql", "input": {"sql": "SELECT 1"}},
                {"type": "answer", "text": "You said: hi"},
                {"type": "done"},
            ],
            "at": pytest.approx(time.time(), abs=60),  # when it was asked
        }
    ]


def test_a_stopped_turn_is_saved_as_stopped(client, fake_agent):
    conversation_id = new_conversation(client)
    stream = server.stream_turn(server.CONVERSATIONS[conversation_id], "hi")
    next(stream)
    stream.close()

    [saved] = conversations.load_all()
    assert saved.turns[0]["events"][-1]["message"] == "Stopped before finishing."


def test_transcript_joins_streamed_text(client, monkeypatch):
    """Many small text_deltas are stored as one; the answer replaces its copy."""

    def run_turn(conversation, text, files, document=None):
        yield {"type": "text_delta", "text": "Let me "}
        yield {"type": "text_delta", "text": "check."}
        yield {"type": "tool_start", "id": "t1", "name": "run_sql", "input": {}}
        yield {"type": "text_delta", "text": "It is "}
        yield {"type": "text_delta", "text": "42."}
        yield {"type": "answer", "text": "It is 42."}

    monkeypatch.setattr(agent, "run_turn", run_turn)
    conversation_id = new_conversation(client)
    response = client.post(f"/api/conversations/{conversation_id}/messages", json={"text": "q"})

    # The live stream sends every piece...
    assert len(parse_sse(response.text)) == 7
    # ...the transcript keeps what the page shows.
    events = client.get(f"/api/conversations/{conversation_id}").json()["turns"][0]["events"]
    assert events == [
        {"type": "text_delta", "text": "Let me check."},
        {"type": "tool_start", "id": "t1", "name": "run_sql", "input": {}},
        {"type": "answer", "text": "It is 42."},
        {"type": "done"},
    ]


# --- Artifact files ---------------------------------------------------------


@pytest.fixture
def outputs(client) -> tuple[str, Path]:
    """A conversation id and its outputs/ folder."""
    conversation_id = new_conversation(client)
    return conversation_id, server.CONVERSATIONS[conversation_id].workspace / "outputs"


def file_url(conversation_id: str, path: str) -> str:
    return f"/api/conversations/{conversation_id}/files/outputs/{path}"


def test_png_is_shown_inline_with_safety_headers(client, outputs):
    conversation_id, folder = outputs
    (folder / "chart.png").write_bytes(b"\x89PNG fake")

    response = client.get(file_url(conversation_id, "chart.png"))

    assert response.status_code == 200
    assert response.content == b"\x89PNG fake"
    assert response.headers["content-type"] == "image/png"
    assert response.headers["content-disposition"].startswith("inline")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["content-security-policy"] == "default-src 'none'"


@pytest.mark.parametrize("name", ["data.csv", "page.html", "image.svg", "notes.md"])
def test_other_files_are_downloaded_not_shown(client, outputs, name):
    conversation_id, folder = outputs
    (folder / name).write_text("<script>alert(1)</script>")

    response = client.get(file_url(conversation_id, name))

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/octet-stream"
    assert response.headers["content-disposition"].startswith("attachment")


def test_files_in_subfolders_are_served(client, outputs):
    conversation_id, folder = outputs
    (folder / "charts").mkdir()
    (folder / "charts" / "a.png").write_bytes(b"png")
    assert client.get(file_url(conversation_id, "charts/a.png")).status_code == 200


@pytest.mark.parametrize(
    "path",
    [
        "missing.png",
        "",  # the outputs folder itself
        "%2e%2e/data/secret.parquet",  # ../data: datasets are not served
        "%2e%2e/%2e%2e/%2e%2e/secret.txt",  # ../../..: outside the workspace
        "charts/%2e%2e/%2e%2e/data/secret.parquet",
        "%2Fetc%2Fpasswd",  # an absolute path
        "chart%00.png",  # a null byte
    ],
)
def test_paths_outside_outputs_are_refused(client, outputs, tmp_path, path):
    conversation_id, folder = outputs
    (folder.parent / "data" / "secret.parquet").write_text("dataset")
    (tmp_path / "secret.txt").write_text("host secret")

    response = client.get(file_url(conversation_id, path))

    assert response.status_code == 404
    assert "secret" not in response.text


def test_symlink_to_a_host_file_is_refused(client, outputs, tmp_path):
    """A sandbox-planted symlink to a host file is refused."""
    conversation_id, folder = outputs
    secret = tmp_path / "secret.txt"
    secret.write_text("host secret")
    (folder / "chart.png").symlink_to(secret)

    response = client.get(file_url(conversation_id, "chart.png"))

    assert response.status_code == 404
    assert "host secret" not in response.text


def test_symlinked_folder_is_refused(client, outputs, tmp_path):
    conversation_id, folder = outputs
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "elsewhere" / "a.png").write_bytes(b"host file")
    (folder / "charts").symlink_to(tmp_path / "elsewhere")

    assert client.get(file_url(conversation_id, "charts/a.png")).status_code == 404


def test_symlink_inside_outputs_is_refused_too(client, outputs):
    """Symlinks are refused even when they point inside the workspace."""
    conversation_id, folder = outputs
    (folder / "real.png").write_bytes(b"png")
    (folder / "link.png").symlink_to(folder / "real.png")

    assert client.get(file_url(conversation_id, "link.png")).status_code == 404


def test_files_of_unknown_conversation_are_404(client):
    assert client.get(file_url("nope", "chart.png")).status_code == 404


# ---- Uploads -----------------------------------------------------------------


def upload(client, conversation_id: str, name: str, data: bytes):
    return client.put(f"/api/conversations/{conversation_id}/uploads/{name}", content=data)


def test_upload_is_saved_in_uploads(client, tmp_path):
    conversation_id = new_conversation(client)
    response = upload(client, conversation_id, "Q1 sales (final).csv", b"a,b\n1,2\n")

    assert response.json() == {"name": "Q1 sales (final).csv", "size": 8}
    uploads = tmp_path / conversation_id / "uploads"
    assert (uploads / "Q1 sales (final).csv").read_bytes() == b"a,b\n1,2\n"
    assert [p.name for p in uploads.iterdir()] == ["Q1 sales (final).csv"]  # no temp file left


def test_uploading_the_same_name_replaces_it(client, tmp_path):
    conversation_id = new_conversation(client)
    upload(client, conversation_id, "a.csv", b"old")
    upload(client, conversation_id, "a.csv", b"new")
    assert (tmp_path / conversation_id / "uploads" / "a.csv").read_bytes() == b"new"


@pytest.mark.parametrize("name", ["notes.txt", "run.exe", ".env.csv", "no_extension", "a%5Cb.csv"])
def test_other_names_and_types_are_refused(client, name):
    conversation_id = new_conversation(client)
    assert upload(client, conversation_id, name, b"x").status_code == 400


def test_upload_path_cannot_leave_uploads(client, tmp_path):
    conversation_id = new_conversation(client)
    response = upload(client, conversation_id, "..%2F..%2Fevil.csv", b"x")
    assert response.status_code in (400, 404)
    assert not list(tmp_path.rglob("evil.csv"))


def test_a_pdf_must_be_a_pdf(client):
    conversation_id = new_conversation(client)
    assert upload(client, conversation_id, "report.pdf", b"<html>").status_code == 400
    assert upload(client, conversation_id, "report.pdf", b"%PDF-1.7 ...").status_code == 200


def test_too_big_is_413(client, monkeypatch):
    monkeypatch.setattr(server, "MAX_UPLOAD_BYTES", 10)
    conversation_id = new_conversation(client)
    assert upload(client, conversation_id, "big.csv", b"x" * 11).status_code == 413
    assert upload(client, conversation_id, "ok.csv", b"x" * 10).status_code == 200


def test_upload_replaces_a_symlink_instead_of_writing_through_it(client, tmp_path):
    """Code in an old workspace could have planted uploads/a.csv -> a host file."""
    conversation_id = new_conversation(client)
    host_file = tmp_path / "host_secret.txt"
    host_file.write_text("secret")
    (tmp_path / conversation_id / "uploads" / "a.csv").symlink_to(host_file)

    upload(client, conversation_id, "a.csv", b"mine")

    assert host_file.read_text() == "secret"
    assert not (tmp_path / conversation_id / "uploads" / "a.csv").is_symlink()


def test_upload_to_unknown_conversation_is_404(client):
    assert upload(client, "nope", "a.csv", b"x").status_code == 404


def test_message_passes_attached_files_to_the_agent(client, monkeypatch):
    received = []

    def run_turn(conversation, text, files, document=None):
        received.append(files)
        yield {"type": "answer", "text": "ok"}

    monkeypatch.setattr(agent, "run_turn", run_turn)
    conversation_id = new_conversation(client)
    upload(client, conversation_id, "a.csv", b"x")

    client.post(
        f"/api/conversations/{conversation_id}/messages", json={"text": "hi", "files": ["a.csv"]}
    )

    assert received == [["a.csv"]]
    turns = client.get(f"/api/conversations/{conversation_id}").json()["turns"]
    assert turns[0]["files"] == ["a.csv"]


def test_attaching_a_file_that_was_not_uploaded_is_400(client, fake_agent):
    conversation_id = new_conversation(client)
    response = client.post(
        f"/api/conversations/{conversation_id}/messages",
        json={"text": "hi", "files": ["../../.env"]},
    )
    assert response.status_code == 400
    assert fake_agent == []


# ---- Projects ----------------------------------------------------------------


def new_project(client, name="Deposits review") -> str:
    response = client.post("/api/projects", json={"name": name, "industry": "banking"})
    assert response.status_code == 200
    return response.json()["id"]


def test_create_list_and_open_a_project(client, tmp_path):
    older = new_project(client, "Older")
    newer = new_project(client, "Newer")

    assert client.get("/api/projects").json() == [
        {"id": newer, "name": "Newer", "industry": "banking", **PLAIN},
        {"id": older, "name": "Older", "industry": "banking", **PLAIN},
    ]
    assert client.get(f"/api/projects/{newer}").json() == {
        "id": newer,
        "name": "Newer",
        "instructions": "",
        "industry": "banking",
        "demo": False,
        "read_only": False,
        "files": [],
        "conversations": [],
    }
    assert (tmp_path / "projects" / newer / "files").is_dir()


def test_a_chat_or_project_needs_an_industry(client):
    assert client.post("/api/conversations").status_code == 422
    assert client.post("/api/conversations", json={}).status_code == 422
    assert client.post("/api/conversations", json={"industry": "nope"}).status_code == 422
    assert client.post("/api/projects", json={"name": "P"}).status_code == 422
    assert client.post("/api/projects", json={"name": "P", "industry": "nope"}).status_code == 422
    assert client.get("/api/conversations").json() == []
    assert client.get("/api/projects").json() == []


@pytest.mark.parametrize("body", [{}, {"name": ""}, {"name": "x" * 81}])
def test_bad_project_name_is_422(client, body):
    assert client.post("/api/projects", json=body).status_code == 422


def test_rename_and_set_instructions(client):
    project_id = new_project(client)
    client.patch(f"/api/projects/{project_id}", json={"instructions": "Amounts in $ millions"})
    client.patch(f"/api/projects/{project_id}", json={"name": "  Q2 review  "})

    project = client.get(f"/api/projects/{project_id}").json()
    assert project["name"] == "Q2 review"
    assert project["instructions"] == "Amounts in $ millions"  # not cleared by the rename


def test_unknown_project_is_404(client):
    assert client.get("/api/projects/nope").status_code == 404
    assert client.patch("/api/projects/nope", json={"name": "x"}).status_code == 404
    assert client.post("/api/conversations", json={"project_id": "nope"}).status_code == 404


def test_chats_started_in_a_project_are_listed_there(client, fake_agent):
    project_id = new_project(client)
    in_project = client.post("/api/conversations", json={"project_id": project_id}).json()["id"]
    loose = new_conversation(client)
    client.post(f"/api/conversations/{in_project}/messages", json={"text": "hi"})

    project = client.get(f"/api/projects/{project_id}").json()
    assert [(c["id"], c["title"]) for c in project["conversations"]] == [(in_project, "hi")]
    listed = {c["id"]: c["project_id"] for c in client.get("/api/conversations").json()}
    assert listed == {in_project: project_id, loose: None}
    assert client.get(f"/api/conversations/{in_project}").json()["project_id"] == project_id


def test_project_chats_are_ordered_by_last_activity(client, fake_agent, monkeypatch):
    project_id = new_project(client)
    clock = iter([100.0, 200.0, 300.0])
    # Patches only server.time; conversations use the global clock.
    monkeypatch.setattr(server, "time", SimpleNamespace(time=lambda: next(clock)))
    older = client.post("/api/conversations", json={"project_id": project_id}).json()["id"]
    newer = client.post("/api/conversations", json={"project_id": project_id}).json()["id"]
    client.post(f"/api/conversations/{older}/messages", json={"text": "first"})  # at 100
    client.post(f"/api/conversations/{newer}/messages", json={"text": "second"})  # at 200
    listed = client.get(f"/api/projects/{project_id}").json()["conversations"]
    assert [(c["id"], c["updated"]) for c in listed] == [(newer, 200.0), (older, 100.0)]

    client.post(f"/api/conversations/{older}/messages", json={"text": "again"})  # at 300
    listed = client.get(f"/api/projects/{project_id}").json()["conversations"]
    assert [(c["id"], c["updated"]) for c in listed] == [(older, 300.0), (newer, 200.0)]


def test_last_active_falls_back_to_created():
    conversation = Conversation(id="x", workspace=Path("."), created=50.0)
    assert server.last_active(conversation) == 50.0  # no turns yet
    conversation.turns = [{"question": "old turn, saved before turns had a time", "events": []}]
    assert server.last_active(conversation) == 50.0
    conversation.turns.append({"question": "new", "events": [], "at": 70.0})
    assert server.last_active(conversation) == 70.0


def project_file_url(project_id: str, name: str) -> str:
    return f"/api/projects/{project_id}/files/{name}"


def test_upload_download_and_delete_a_project_file(client, tmp_path):
    project_id = new_project(client)
    url = project_file_url(project_id, "Q2 memo.pdf")

    assert client.put(url, content=b"%PDF-1.7 memo").json() == {"name": "Q2 memo.pdf", "size": 13}
    [listed] = client.get(f"/api/projects/{project_id}").json()["files"]
    assert listed["name"] == "Q2 memo.pdf"
    assert listed["kind"] == "upload"
    assert listed["size"] == 13

    download = client.get(url)
    assert download.content == b"%PDF-1.7 memo"
    assert download.headers["content-disposition"].startswith("attachment")
    assert download.headers["x-content-type-options"] == "nosniff"

    assert client.delete(url).status_code == 200
    assert client.get(url).status_code == 404
    assert client.delete(url).status_code == 404
    assert client.get(f"/api/projects/{project_id}").json()["files"] == []
    assert not (tmp_path / "projects" / project_id / "files" / "Q2 memo.pdf").exists()


def test_project_uploads_have_the_same_checks(client, monkeypatch):
    monkeypatch.setattr(server, "MAX_UPLOAD_BYTES", 10)
    project_id = new_project(client)
    assert client.put(project_file_url(project_id, "run.exe"), content=b"x").status_code == 400
    assert client.put(project_file_url(project_id, "a.pdf"), content=b"<html>").status_code == 400
    assert client.put(project_file_url(project_id, "big.csv"), content=b"x" * 11).status_code == 413
    assert client.get(f"/api/projects/{project_id}").json()["files"] == []


def test_project_file_paths_cannot_leave_the_folder(client, tmp_path):
    project_id = new_project(client)
    secret = tmp_path / "secret.csv"
    secret.write_text("secret")
    # (The client may normalize a bare ".." into another route.)
    for name in ["..%2F..%2F..%2Fsecret.csv", "..%2Fsecret.csv", "..", "%2E%2E"]:
        assert "secret" not in client.get(project_file_url(project_id, name)).text
        client.delete(project_file_url(project_id, name))
    assert secret.read_text() == "secret"


def test_symlinked_project_file_is_not_served_and_delete_removes_only_the_link(client, tmp_path):
    project_id = new_project(client)
    secret = tmp_path / "secret.csv"
    secret.write_text("secret")
    link = tmp_path / "projects" / project_id / "files" / "data.csv"
    link.symlink_to(secret)

    assert client.get(project_file_url(project_id, "data.csv")).status_code == 404
    client.delete(project_file_url(project_id, "data.csv"))
    assert secret.read_text() == "secret"
    assert not link.is_symlink()


def test_projects_and_their_chats_survive_a_restart(client, fake_agent):
    project_id = new_project(client)
    client.patch(f"/api/projects/{project_id}", json={"instructions": "Be brief"})
    client.put(project_file_url(project_id, "a.csv"), content=b"x,y\n")
    chat = client.post("/api/conversations", json={"project_id": project_id}).json()["id"]
    client.post(f"/api/conversations/{chat}/messages", json={"text": "hi"})

    server.CONVERSATIONS.clear()
    with TestClient(server.app) as restarted:
        project = restarted.get(f"/api/projects/{project_id}").json()

    assert project["instructions"] == "Be brief"
    assert [f["name"] for f in project["files"]] == ["a.csv"]
    assert [(c["id"], c["title"]) for c in project["conversations"]] == [(chat, "hi")]


def test_save_to_project_button(client, fake_agent):
    project_id = new_project(client)
    chat = client.post("/api/conversations", json={"project_id": project_id}).json()["id"]
    client.post(f"/api/conversations/{chat}/messages", json={"text": "Chart deposits"})
    (server.CONVERSATIONS[chat].workspace / "outputs" / "chart.png").write_bytes(b"png")
    url = f"/api/conversations/{chat}/save-to-project"

    assert client.post(url, json={"path": "outputs/chart.png"}).json()["name"] == "chart.png"
    assert client.post(url, json={"path": "outputs/chart.png"}).json()["name"] == "chart (2).png"
    files = client.get(f"/api/projects/{project_id}").json()["files"]
    assert {f["name"]: f["description"] for f in files} == {
        "chart.png": "Chart deposits",  # the chat's title
        "chart (2).png": "Chart deposits",
    }
    assert {f["source_conversation"] for f in files} == {chat}


def test_unsave_deletes_what_the_save_copied(client, fake_agent):
    project_id = new_project(client)
    chat = client.post("/api/conversations", json={"project_id": project_id}).json()["id"]
    outputs = server.CONVERSATIONS[chat].workspace / "outputs"
    (outputs / "rates.vl.json").write_text("{}")
    (outputs / "rates.png").write_bytes(b"png")
    client.put(f"/api/projects/{project_id}/files/rates.csv", content=b"a,b\n1,2\n")

    url = f"/api/conversations/{chat}/save-to-project"
    saved = client.post(url, json={"path": "outputs/rates.vl.json"}).json()
    assert saved == {"name": "rates.vl.json", "names": ["rates.vl.json", "rates.png"]}

    def names():
        return {f["name"] for f in client.get(f"/api/projects/{project_id}").json()["files"]}

    assert names() == {"rates.csv", "rates.vl.json", "rates.png"}
    # The user's upload is left alone even if named.
    body = {"names": [*saved["names"], "rates.csv"]}
    response = client.post(f"/api/conversations/{chat}/unsave-from-project", json=body)
    assert response.status_code == 200
    assert names() == {"rates.csv"}


def test_save_to_project_button_refusals(client):
    loose = new_conversation(client)
    (server.CONVERSATIONS[loose].workspace / "outputs" / "chart.png").write_bytes(b"png")
    response = client.post(
        f"/api/conversations/{loose}/save-to-project", json={"path": "outputs/chart.png"}
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "This chat is not in a project."

    chat = client.post("/api/conversations", json={"project_id": new_project(client)}).json()["id"]
    for path in ["outputs/missing.png", "../../.env", "uploads/a.csv"]:
        response = client.post(f"/api/conversations/{chat}/save-to-project", json={"path": path})
        assert response.status_code == 400


def test_save_button_in_a_chat_without_questions_has_no_description(client):
    chat = client.post("/api/conversations", json={"project_id": new_project(client)}).json()["id"]
    (server.CONVERSATIONS[chat].workspace / "outputs" / "chart.png").write_bytes(b"png")
    client.post(f"/api/conversations/{chat}/save-to-project", json={"path": "outputs/chart.png"})
    project_id = server.CONVERSATIONS[chat].project_id
    [saved] = client.get(f"/api/projects/{project_id}").json()["files"]
    assert saved["description"] == ""


# ---- industries and workflows ----


def test_industries_are_listed(client):
    industries = client.get("/api/industries").json()
    names = [i["name"] for i in industries]
    assert names == ["Asset & Wealth Management", "Banking", "Healthcare & Life Sciences"]
    assert "branch-network-review" in [w["id"] for w in industries[1]["workflows"]]
    [funds] = industries[0]["workflows"]
    assert funds["id"] == "fund-ownership-analysis"
    # reference.md is not sent to the browser.
    assert all("reference" not in w for i in industries for w in i["workflows"])


def test_a_project_can_belong_to_an_industry(client):
    response = client.post("/api/projects", json={"name": "Deposits", "industry": "banking"})
    project_id = response.json()["id"]

    assert client.get(f"/api/projects/{project_id}").json()["industry"] == "banking"
    listed = client.get("/api/projects").json()
    assert listed == [{"id": project_id, "name": "Deposits", "industry": "banking", **PLAIN}]
    assert client.post("/api/projects", json={"name": "x", "industry": "nope"}).status_code == 422


def test_starting_a_workflow_makes_a_project_with_its_playbook(client):
    url = "/api/industries/banking/workflows/branch-network-review/start"
    response = client.post(url, json={"inputs": {"bank": "United Community Bank"}})

    assert response.status_code == 200
    started = response.json()
    assert started["prompt"] == (
        "Review the branch network of United Community Bank. State: (not given)."
    )
    project = client.get(f"/api/projects/{started['project_id']}").json()
    assert project["name"] == "Branch review – United Community Bank"
    assert project["industry"] == "banking"
    assert project["instructions"].startswith("Branch network review workflow.")
    assert "every state where the bank has branches" in project["instructions"]


def test_starting_a_workflow_checks_its_inputs(client):
    for url in [
        "/api/industries/banking/workflows/nope/start",
        "/api/industries/nope/workflows/branch-network-review/start",
    ]:
        assert client.post(url, json={}).status_code == 404
    url = "/api/industries/banking/workflows/branch-network-review/start"
    response = client.post(url, json={"inputs": {"state": "Georgia"}})
    assert response.status_code == 422
    assert response.json()["detail"] == "Bank is required"
    assert client.get("/api/projects").json() == []  # nothing was created


def test_a_rerun_refills_the_projects_instructions(client):
    url = "/api/industries/banking/workflows/branch-network-review/start"
    first = client.post(url, json={"inputs": {"bank": "United Community Bank"}}).json()
    rerun = client.post(
        url,
        json={"inputs": {"bank": "Synovus", "state": "Georgia"}, "project_id": first["project_id"]},
    )

    assert rerun.status_code == 200
    assert rerun.json()["project_id"] == first["project_id"]
    assert len(client.get("/api/projects").json()) == 1  # no new project
    project = client.get(f"/api/projects/{first['project_id']}").json()
    assert "the state given (Georgia)" in project["instructions"]  # was "((not given))" at first
    assert project["name"] == "Branch review – United Community Bank"  # kept
    assert client.post(url, json={"inputs": {"bank": "x"}, "project_id": "nope"}).status_code == 404
    other = "/api/industries/asset-wealth-management/workflows/fund-ownership-analysis/start"
    body = {"inputs": {"ticker": "TWLO"}, "project_id": first["project_id"]}
    assert client.post(other, json=body).status_code == 422


def test_a_workflow_runs_parameters_are_kept_on_its_turn(client, fake_agent):
    conversation_id = new_conversation(client)
    run = {
        "industry": "banking",
        "id": "branch-network-review",
        "title": "Branch network review",
        "inputs": {"bank": "United Community Bank", "state": ""},
    }
    client.post(
        f"/api/conversations/{conversation_id}/messages",
        json={"text": "Review the branch network of United Community Bank.", "workflow": run},
    )

    turn = client.get(f"/api/conversations/{conversation_id}").json()["turns"][0]
    assert turn["workflow"] == run
    listed = {c["id"]: c["title"] for c in client.get("/api/conversations").json()}
    assert listed[conversation_id] == "Branch network review – United Community Bank"


# ---- The Files page ------------------------------------------------------------


def test_all_files_lists_project_files_and_chat_uploads_and_outputs(client, tmp_path):
    project_id = new_project(client)
    client.put(project_file_url(project_id, "memo.pdf"), content=b"%PDF-1.7 memo")
    chat = client.post("/api/conversations", json={"project_id": project_id}).json()["id"]
    loose = new_conversation(client)
    client.put(f"/api/conversations/{loose}/uploads/sales.csv", content=b"a,b\n1,2\n")
    (tmp_path / chat / "outputs" / "sub").mkdir()
    (tmp_path / chat / "outputs" / "sub" / "report.md").write_text("# Hi")
    (tmp_path / chat / "outputs" / ".hidden").write_text("x")
    (tmp_path / loose / "outputs" / "link.md").symlink_to(
        tmp_path / chat / "outputs" / "sub" / "report.md"
    )

    files = {f["path"]: f for f in client.get("/api/files").json()}

    assert set(files) == {"memo.pdf", "uploads/sales.csv", "outputs/sub/report.md"}
    assert files["memo.pdf"]["origin"] == "upload"
    assert files["memo.pdf"]["project_id"] == project_id
    assert files["memo.pdf"]["conversation_id"] is None
    assert files["uploads/sales.csv"]["conversation_id"] == loose
    assert files["uploads/sales.csv"]["project_id"] is None
    report = files["outputs/sub/report.md"]
    assert report["origin"] == "generated"
    assert report["name"] == "report.md"
    assert (report["conversation_id"], report["project_id"]) == (chat, project_id)
    assert report["project_name"] == "Deposits review"
    assert report["size"] == 4
    assert report["created"] <= report["modified"] + 1
    assert files["memo.pdf"]["created"] > 0
    assert report["industry"] == "banking"  # the project's


def test_download_and_delete_chat_files(client, tmp_path):
    conversation_id = new_conversation(client)
    base = f"/api/conversations/{conversation_id}"
    client.put(f"{base}/uploads/sales.csv", content=b"a,b\n")
    (tmp_path / conversation_id / "outputs" / "chart.png").write_bytes(b"png")

    assert client.get(f"{base}/files/uploads/sales.csv").content == b"a,b\n"
    assert client.delete(f"{base}/files/uploads/sales.csv").status_code == 200
    assert client.get(f"{base}/files/uploads/sales.csv").status_code == 404
    assert client.delete(f"{base}/files/outputs/chart.png").status_code == 200
    assert not (tmp_path / conversation_id / "outputs" / "chart.png").exists()
    assert client.delete(f"{base}/files/outputs/chart.png").status_code == 404
    # Only uploads/ and outputs/.
    (tmp_path / conversation_id / "data" / "x.parquet").write_bytes(b"x")
    assert client.delete(f"{base}/files/data/x.parquet").status_code == 404
    assert client.delete(f"{base}/files/outputs/../data/x.parquet").status_code == 404
    assert (tmp_path / conversation_id / "data" / "x.parquet").exists()


def test_chat_files_cannot_be_deleted_mid_turn(client, tmp_path):
    conversation_id = new_conversation(client)
    (tmp_path / conversation_id / "outputs" / "a.md").write_text("x")
    server.CONVERSATIONS[conversation_id].lock.acquire()
    try:
        response = client.delete(f"/api/conversations/{conversation_id}/files/outputs/a.md")
    finally:
        server.CONVERSATIONS[conversation_id].lock.release()
    assert response.status_code == 423


def test_rename_a_project_file(client, tmp_path):
    project_id = new_project(client)
    client.put(project_file_url(project_id, "old.csv"), content=b"a\n")
    client.put(project_file_url(project_id, "taken.csv"), content=b"b\n")
    url = project_file_url(project_id, "old.csv")

    assert client.patch(url, json={"name": "new.xlsx"}).status_code == 400  # type change
    assert client.patch(url, json={"name": "taken.csv"}).status_code == 400  # no overwrite
    assert client.patch(url, json={"name": "../x.csv"}).status_code == 400
    assert (
        client.patch(project_file_url(project_id, "nope.csv"), json={"name": "a.csv"}).status_code
        == 404
    )

    assert client.patch(url, json={"name": "new.csv"}).json() == {"name": "new.csv"}
    names = {f["name"] for f in client.get(f"/api/projects/{project_id}").json()["files"]}
    assert names == {"new.csv", "taken.csv"}
    assert client.get(project_file_url(project_id, "new.csv")).content == b"a\n"


def test_renaming_a_chart_renames_its_picture(client, tmp_path):
    from data_agent import projects

    project_id = new_project(client)
    folder = projects.files_folder(project_id)
    (folder / "map.vl.json").write_text("{}")
    (folder / "map.png").write_bytes(b"png")
    projects.add_file(project_id, "map.vl.json", "artifact")
    projects.add_file(project_id, "map.png", "artifact")

    response = client.patch(
        project_file_url(project_id, "map.vl.json"), json={"name": "deposits.vl.json"}
    )

    assert response.json() == {"name": "deposits.vl.json"}
    names = {f["name"] for f in client.get(f"/api/projects/{project_id}").json()["files"]}
    assert names == {"deposits.vl.json", "deposits.png"}


# ---- Industries on chats ---------------------------------------------------------


def test_a_chat_keeps_its_industry_across_a_restart(client):
    chat = client.post("/api/conversations", json={"industry": "banking"}).json()["id"]
    assert client.get(f"/api/conversations/{chat}").json()["industry"] == "banking"
    assert client.get("/api/conversations").json()[0]["industry"] == "banking"

    server.CONVERSATIONS.clear()
    with TestClient(server.app) as restarted:
        assert restarted.get(f"/api/conversations/{chat}").json()["industry"] == "banking"


def test_a_project_chat_takes_the_projects_industry(client):
    project_id = client.post(
        "/api/projects", json={"name": "Trials", "industry": "healthcare-life-sciences"}
    ).json()["id"]
    body = {"project_id": project_id, "industry": "banking"}
    chat = client.post("/api/conversations", json=body).json()["id"]
    assert client.get(f"/api/conversations/{chat}").json()["industry"] == "healthcare-life-sciences"


def test_an_unknown_industry_is_422(client):
    assert client.post("/api/conversations", json={"industry": "nope"}).status_code == 422


def test_an_older_project_chat_reports_its_projects_industry(client):
    project_id = client.post("/api/projects", json={"name": "B", "industry": "banking"}).json()[
        "id"
    ]
    chat = client.post("/api/conversations", json={"project_id": project_id}).json()["id"]
    server.CONVERSATIONS[chat].industry = None  # saved before chats had an industry
    assert client.get(f"/api/conversations/{chat}").json()["industry"] == "banking"
    assert client.get("/api/conversations").json()[0]["industry"] == "banking"


def test_all_files_carry_their_industry(client):
    project_id = client.post("/api/projects", json={"name": "B", "industry": "banking"}).json()[
        "id"
    ]
    client.put(project_file_url(project_id, "a.csv"), content=b"x\n")
    chat = client.post("/api/conversations", json={"industry": "healthcare-life-sciences"}).json()[
        "id"
    ]
    client.put(f"/api/conversations/{chat}/uploads/b.csv", content=b"y\n")
    industries = {f["path"]: f["industry"] for f in client.get("/api/files").json()}
    assert industries == {"a.csv": "banking", "uploads/b.csv": "healthcare-life-sciences"}


# ---- Schedules -------------------------------------------------------------------

GEORGIA = {
    "industry": "banking",
    "workflow_id": "deposit-market-share",
    "inputs": {"state": "Georgia"},
    "frequency": "weekly",
    "weekday": 2,
    "time": "08:30",
    "timezone": "America/New_York",
}


def test_schedule_a_workflow_in_a_new_project(client):
    response = client.post("/api/schedules", json=GEORGIA)

    assert response.status_code == 200
    schedule = response.json()
    assert schedule["title"] == "Deposit market share" and schedule["label"] == "Georgia"
    assert schedule["description"] == "Weekly on Wednesday at 8:30"
    assert schedule["enabled"] and schedule["next_run"] > time.time()
    assert schedule["last_status"] is None
    project = client.get(f"/api/projects/{schedule['project_id']}").json()
    assert project["industry"] == "banking" and "Georgia" in project["instructions"]
    assert client.get("/api/schedules").json() == [schedule]


def test_schedule_the_project_a_run_was_in(client):
    url = "/api/industries/banking/workflows/deposit-market-share/start"
    started = client.post(url, json={"inputs": {"state": "Georgia"}}).json()
    body = {**GEORGIA, "project_id": started["project_id"]}

    assert client.post("/api/schedules", json=body).json()["project_id"] == started["project_id"]
    assert len(client.get("/api/projects").json()) == 1  # no new project
    assert client.post("/api/schedules", json=body).status_code == 409  # already scheduled there
    assert client.post("/api/schedules", json={**GEORGIA, "project_id": "nope"}).status_code == 404
    fund = {
        **GEORGIA,
        "workflow_id": "fund-ownership-analysis",
        "industry": "asset-wealth-management",
    }
    body = {**fund, "inputs": {"ticker": "TWLO"}, "project_id": started["project_id"]}
    assert client.post("/api/schedules", json=body).status_code == 422  # another industry


@pytest.mark.parametrize(
    "change, detail",
    [
        ({"frequency": "hourly"}, "frequency must be one of"),
        ({"time": "25:00"}, "time must be HH:MM"),
        ({"timezone": "Nowhere/Land"}, "Unknown time zone"),
        ({"inputs": {}}, "State is required"),
        ({"workflow_id": "nope"}, "No such workflow."),
    ],
)
def test_a_bad_schedule_is_refused_and_makes_nothing(client, change, detail):
    response = client.post("/api/schedules", json={**GEORGIA, **change})
    assert response.status_code in (404, 422)
    assert detail in response.json()["detail"]
    assert client.get("/api/schedules").json() == []
    assert client.get("/api/projects").json() == []


def test_change_pause_resume_and_delete_a_schedule(client):
    schedule = client.post("/api/schedules", json=GEORGIA).json()
    url = f"/api/schedules/{schedule['id']}"

    changed = client.patch(url, json={"frequency": "quarterly", "day": 15, "time": "07:00"}).json()
    assert changed["description"] == "Quarterly (Jan, Apr, Jul, Oct) on day 15 at 7:00"
    assert changed["repeat"]["weekday"] is None and changed["next_run"] != schedule["next_run"]
    assert client.patch(url, json={"inputs": {"state": "Florida"}}).json()["label"] == "Florida"
    assert client.patch(url, json={"inputs": {}}).status_code == 422
    assert client.patch(url, json={"day": 32}).status_code == 422
    assert client.patch(url, json={"enabled": False}).json()["enabled"] is False
    assert client.patch(url, json={"enabled": True}).json()["enabled"] is True

    assert client.delete(url).json() == {"ok": True}
    assert client.delete(url).status_code == 404
    assert client.patch(url, json={"enabled": False}).status_code == 404


def test_a_scheduled_run_is_a_new_chat_in_the_project(client, fake_agent):
    schedule = client.post("/api/schedules", json=GEORGIA).json()
    schedules.run_soon(schedule["id"])

    assert server.tick() == 1
    assert server.tick() == 0  # ran: not due again until its next time

    after = client.get("/api/schedules").json()[0]
    assert after["last_status"] == "ok" and after["next_run"] > time.time()
    chat = client.get(f"/api/conversations/{after['last_conversation']}").json()
    assert chat["project_id"] == schedule["project_id"]
    assert chat["title"] == "Deposit market share – Georgia"
    [turn] = chat["turns"]
    assert turn["workflow"]["scheduled"] == schedule["id"]
    assert turn["workflow"]["inputs"] == {"state": "Georgia"}
    assert [e["type"] for e in turn["events"]] == ["tool_start", "answer", "done"]
    assert "This is a scheduled run: no one is watching" in fake_agent[0]


def test_a_schedules_runs_newest_first(client, fake_agent, monkeypatch):
    schedule = client.post("/api/schedules", json=GEORGIA).json()
    url = f"/api/schedules/{schedule['id']}/runs"
    assert client.get(url).json() == []

    for _ in range(2):
        schedules.run_soon(schedule["id"])
        assert server.tick() == 1
    first, second = sorted(c["id"] for c in client.get("/api/conversations").json())
    runs = client.get(url).json()
    assert len(runs) == 2 and runs[0]["at"] >= runs[1]["at"]
    assert {r["conversation_id"] for r in runs} == {first, second}
    assert all(r["status"] == "ok" and r["scheduled"] and r["answer"] for r in runs)

    def run_turn(conversation, text, files, document=None):
        yield {"type": "error", "message": "RateLimitError: slow down"}

    monkeypatch.setattr(agent, "run_turn", run_turn)
    schedules.run_soon(schedule["id"])
    server.tick()
    assert client.get(url).json()[0]["status"] == "failed"
    assert client.get("/api/schedules/nope/runs").status_code == 404


def test_a_failed_scheduled_run_is_recorded(client, monkeypatch):
    def run_turn(conversation, text, files, document=None):
        yield {"type": "error", "message": "RateLimitError: slow down"}

    monkeypatch.setattr(agent, "run_turn", run_turn)
    schedule = client.post("/api/schedules", json=GEORGIA).json()
    schedules.run_soon(schedule["id"])

    assert server.tick() == 1
    assert client.get("/api/schedules").json()[0]["last_status"] == "failed"


def test_run_now_makes_it_due(client, monkeypatch):
    monkeypatch.setattr(server, "tick", lambda: 0)  # no background run in this test
    schedule = client.post("/api/schedules", json=GEORGIA).json()
    assert client.post(f"/api/schedules/{schedule['id']}/run").json() == {"ok": True}
    assert [s.id for s in schedules.due(time.time())] == [schedule["id"]]
    assert client.post("/api/schedules/nope/run").status_code == 404


def test_the_tick_endpoint_needs_its_token(client, monkeypatch, fake_agent):
    monkeypatch.delenv("SCHEDULER_TOKEN", raising=False)
    assert client.post("/api/schedules/tick").status_code == 403  # off by default

    monkeypatch.setenv("SCHEDULER_TOKEN", "s3cret")
    assert client.post("/api/schedules/tick").status_code == 401
    wrong = {"Authorization": "Bearer nope"}
    assert client.post("/api/schedules/tick", headers=wrong).status_code == 401

    schedule = client.post("/api/schedules", json=GEORGIA).json()
    schedules.run_soon(schedule["id"])
    right = {"Authorization": "Bearer s3cret"}
    assert client.post("/api/schedules/tick", headers=right).json() == {"ran": 1}
    assert client.post("/api/schedules/tick", headers=right).json() == {"ran": 0}


# ---- Managing chats and projects from the sidebar ---------------------------------


def test_rename_a_chat_and_restore_its_title(client, fake_agent):
    conversation_id = new_conversation(client)
    client.post(f"/api/conversations/{conversation_id}/messages", json={"text": "hello there"})
    url = f"/api/conversations/{conversation_id}"

    assert client.patch(url, json={"title": "  Deposit notes "}).json()["title"] == "Deposit notes"
    assert client.get(url).json()["title"] == "Deposit notes"
    # persisted
    assert conversations.load_all()[0].title == "Deposit notes"

    assert client.patch(url, json={"title": ""}).json()["title"] == "hello there"
    assert client.patch("/api/conversations/nope", json={"title": "x"}).status_code == 404


def test_delete_a_chat(client, fake_agent, tmp_path):
    conversation_id = new_conversation(client)
    client.post(f"/api/conversations/{conversation_id}/messages", json={"text": "hi"})

    assert client.delete(f"/api/conversations/{conversation_id}").status_code == 200
    assert client.get(f"/api/conversations/{conversation_id}").status_code == 404
    assert client.get("/api/conversations").json() == []
    assert conversations.load_all() == []
    assert not (tmp_path / conversation_id).exists()
    assert client.delete(f"/api/conversations/{conversation_id}").status_code == 404


def test_a_running_chat_cannot_be_deleted(client):
    conversation_id = new_conversation(client)
    server.CONVERSATIONS[conversation_id].lock.acquire()
    assert client.delete(f"/api/conversations/{conversation_id}").status_code == 409
    assert conversation_id in server.CONVERSATIONS


def test_create_a_project_with_instructions(client):
    body = {"name": "Q3 review", "industry": "banking", "instructions": " Use thousands. "}
    project_id = client.post("/api/projects", json=body).json()["id"]
    assert client.get(f"/api/projects/{project_id}").json()["instructions"] == "Use thousands."


def test_delete_a_project_with_its_chats_files_and_schedules(client, fake_agent, tmp_path):
    schedule = client.post("/api/schedules", json=GEORGIA).json()
    project_id = schedule["project_id"]
    chat = client.post("/api/conversations", json={"project_id": project_id}).json()["id"]
    client.put(project_file_url(project_id, "notes.csv"), content=b"a,b\n1,2\n")
    other = new_conversation(client)

    assert client.delete(f"/api/projects/{project_id}").status_code == 200
    assert client.get(f"/api/projects/{project_id}").status_code == 404
    assert [c["id"] for c in client.get("/api/conversations").json()] == [other]
    assert not (tmp_path / chat).exists()
    assert not (tmp_path / "projects" / project_id).exists()
    assert client.get("/api/schedules").json() == []
    assert client.delete(f"/api/projects/{project_id}").status_code == 404


def test_a_project_with_a_running_chat_cannot_be_deleted(client):
    project_id = new_project(client)
    idle = client.post("/api/conversations", json={"project_id": project_id}).json()["id"]
    busy = client.post("/api/conversations", json={"project_id": project_id}).json()["id"]
    server.CONVERSATIONS[busy].lock.acquire()

    assert client.delete(f"/api/projects/{project_id}").status_code == 409
    assert client.get(f"/api/projects/{project_id}").status_code == 200
    # locks taken before the refusal are released
    assert not server.CONVERSATIONS[idle].lock.locked()
