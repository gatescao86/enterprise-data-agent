"""The web API.

Run: uv run python -m data_agent.server

    POST /api/conversations                 -> {"id": "..."}
    GET  /api/conversations                 -> [{"id", "title"}], newest first
    GET  /api/conversations/{id}            -> {"id", "title", "busy", "turns", "workflow",
                                                "disabled_sources", ...}
    PATCH  /api/conversations/{id}          {"title"?, "disabled_sources"?}
                                            ("" restores the default title)
    DELETE /api/conversations/{id}          -> 409 while a turn is running
    PUT  /api/conversations/{id}/uploads/{name}  -> upload a file (the raw bytes)
    POST /api/conversations/{id}/messages   -> a stream of Server-Sent Events
                                               body: {"text", "files": [upload names],
                                                      "disabled_sources"?: [ids]}
    GET  /api/conversations/{id}/files/outputs/{path}  -> an artifact (chart, CSV, ...)

    POST   /api/projects                    {"name", "industry", "instructions"?} -> {"id"}
    GET    /api/projects                    -> [{"id", "name", "industry"}], newest first
    GET    /api/projects/{id}               -> {"id", "name", "instructions", "industry",
                                                "files", "conversations"}
                                            (conversations: [{"id", "title", "updated"}],
                                             the most recently used first)
    PATCH  /api/projects/{id}               {"name"?, "instructions"?}
    DELETE /api/projects/{id}               -> with its files, chats and schedules
    PUT    /api/projects/{id}/files/{name}  -> upload a document (the raw bytes)
    GET    /api/projects/{id}/files/{name}  -> download it
    DELETE /api/projects/{id}/files/{name}
    PATCH  /api/projects/{id}/files/{name}  {"name"} -> rename it (same type)
    (POST /api/conversations takes an optional {"project_id"} to start a chat in one.)
    POST   /api/conversations/{id}/save-to-project  {"path": "outputs/..."} -> {"name", "names"}
    POST   /api/conversations/{id}/unsave-from-project  {"names"} -> undo that save

    GET    /api/files                       -> every file in every project and chat
    GET    /api/conversations/{id}/files/uploads/{name}  -> download an upload
    DELETE /api/conversations/{id}/files/{uploads|outputs}/{path}

    GET    /api/industries                 -> industries.yaml: industries, each with its
                                               workflows (skills/<industry>/<name>/SKILL.md)
    POST   /api/industries/{id}/workflows/{workflow id}/start  {"inputs": {...}}
    GET    /api/lookups/{list}?q=&state=             -> {"built", "items": [{value, label, detail}]}
                                            -> {"project_id", "prompt"}: a new project
                                               with the workflow's playbook as instructions

    GET    /api/schedules                  -> every scheduled workflow, next to run first
    POST   /api/schedules                  {"industry", "workflow_id", "inputs", "frequency",
                                            "time", "timezone", "weekday"?, "day"?,
                                            "project_id"?} -> the schedule (a new project
                                            unless project_id is given)
    PATCH  /api/schedules/{id}             any of those timing fields, "inputs", "enabled"
    DELETE /api/schedules/{id}
    GET    /api/schedules/{id}/runs        -> its workflow's runs in its project, newest first
    POST   /api/schedules/{id}/run         -> run it now (in the background)
    POST   /api/schedules/tick             -> run what is due, for a cloud cron
                                               (Authorization: Bearer <SCHEDULER_TOKEN>)

    GET    /api/me                         -> {"signed_in", "user", "hosted", "live", ...}
    DELETE /api/me                         -> delete the account with all its data
    GET    /api/admin/usage                -> usage totals, limits and latest runs (owners)
    PATCH  /api/admin/limits               {"values": {key: number}} (owners)

A message is refused with 429 {"reason", "message"} when a usage limit is
reached (usage.py); everything else keeps working.

Hosted mode (AUTH=on, see auth.py): every route acts for the signed-in user,
who sees only their own chats, projects, files and schedules, plus demo projects
(read-only). Without it, every request acts as the one local user.

Each agent event is one SSE message:

    event: tool_start
    data: {"type": "tool_start", "id": "...", "name": "run_sql", ...}

agent.run_turn() is synchronous; StreamingResponse iterates it on a worker thread.
"""

import hmac
import json
import os
import threading
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, closing
from pathlib import Path

import uvicorn
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from data_agent import (
    agent,
    auth,
    config,
    conversations,
    datasources,
    documents,
    industries,
    lookups,
    projects,
    schedules,
    sheets,
    tools,
    usage,
    users,
    workspace,
)
from data_agent.conversations import Conversation

# In memory for the process lifetime (locks, turns in progress); persisted to SQLite.
CONVERSATIONS: dict[str, Conversation] = {}
# Loaded at startup; an invalid file stops the server.
INDUSTRIES: list[dict] = industries.cached()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Load saved conversations and start the scheduler timer (unless SCHEDULER=off)."""
    industries.mark_workflow_projects()
    for conversation in conversations.load_all():
        CONVERSATIONS[conversation.id] = conversation
    stop = threading.Event()
    if os.environ.get("SCHEDULER", "on") != "off":
        threading.Thread(target=scheduler_timer, args=(stop,), daemon=True).start()
    yield
    stop.set()


app = FastAPI(title="Data Agent", lifespan=lifespan, dependencies=[Depends(auth.authenticate)])
app.include_router(auth.router)


class WorkflowRun(BaseModel):
    industry: str = Field(max_length=100)
    id: str = Field(max_length=100)
    title: str = Field(max_length=200)
    inputs: dict[str, str] = Field(default_factory=dict, max_length=10)


class Message(BaseModel):
    text: str = Field(min_length=1, max_length=10_000)
    # Names in this conversation's uploads/ to attach.
    files: list[str] = Field(default_factory=list, max_length=10)
    # The document open in the side pane (outputs/x.md or project/x.md).
    document: str | None = Field(default=None, max_length=300)
    # Stored on the turn for the page's run summary and rerun.
    workflow: WorkflowRun | None = None
    # IANA time zone from the browser.
    timezone: str | None = Field(default=None, max_length=64)
    # The data sources turned off (data_sources.yaml ids); None: unchanged.
    disabled_sources: list[str] | None = Field(default=None, max_length=50)


class NewConversation(BaseModel):
    project_id: str | None = None
    industry: str | None = None  # required without project_id; a project chat takes the project's


@app.post("/api/conversations")
def create_conversation(body: NewConversation) -> dict:
    project_id, industry = body.project_id, body.industry
    if project_id is not None:
        industry = find_project(project_id).industry
    elif industry is None:
        raise HTTPException(422, "Choose an industry for the chat.")
    elif industries.find(INDUSTRIES, industry) is None:
        raise HTTPException(422, "No such industry.")
    conversation = conversations.new(project_id, industry, owner_id=auth.user().id)
    conversations.save(conversation)
    CONVERSATIONS[conversation.id] = conversation
    return {"id": conversation.id}


@app.get("/api/conversations")
def list_conversations() -> list[dict]:
    newest_first = [c for c in reversed(list(CONVERSATIONS.values())) if owns(c.owner_id)]
    project_industries = {p.id: p.industry for p in projects.list_all()}
    return [
        {
            "id": c.id,
            "title": title(c),
            "project_id": c.project_id,
            "industry": c.industry or project_industries.get(c.project_id or ""),
        }
        for c in newest_first
    ]


@app.get("/api/conversations/{conversation_id}")
def get_conversation(conversation_id: str) -> dict:
    """Everything the page needs to show a conversation again."""
    conversation = find(conversation_id, write=False)
    return {
        "id": conversation.id,
        "title": title(conversation),
        # True while a turn is running.
        "busy": conversation.lock.locked(),
        "turns": conversation.turns,
        "project_id": conversation.project_id,
        "industry": industry_of(conversation),
        "workflow": datasources.is_workflow(conversation),
        "disabled_sources": conversation.disabled_sources,
        "read_only": not owns(conversation.owner_id),
    }


class ConversationChange(BaseModel):
    title: str | None = Field(default=None, max_length=120)
    disabled_sources: list[str] | None = Field(default=None, max_length=50)


@app.patch("/api/conversations/{conversation_id}")
def change_conversation(conversation_id: str, body: ConversationChange) -> dict:
    """Rename the chat, or change the data sources it has turned off."""
    conversation = find(conversation_id)
    if body.disabled_sources is not None:
        if conversation.lock.locked():
            raise HTTPException(409, "This conversation is still answering a question.")
        set_disabled_sources(conversation, body.disabled_sources)
    if body.title is not None:
        conversation.title = body.title.strip() or None
        conversations.set_title(conversation.id, conversation.title)
    return {"title": title(conversation), "disabled_sources": conversation.disabled_sources}


def set_disabled_sources(conversation: Conversation, disabled: list[str]) -> None:
    """Save the chat's data sources turned off. 422: a workflow chat (its data is
    predefined), or an id its industry doesn't offer."""
    if datasources.is_workflow(conversation):
        raise HTTPException(422, "Workflow chats and projects use the workflow's data sources.")
    industry = industries.find(INDUSTRIES, industry_of(conversation) or "")
    offered = industry["data_sources"] if industry else []
    unknown = [source for source in disabled if source not in offered]
    if unknown:
        raise HTTPException(422, f"No data source {unknown[0]!r} for this chat.")
    conversation.disabled_sources = sorted(set(disabled), key=offered.index)
    conversations.set_disabled_sources(conversation.id, conversation.disabled_sources)


@app.delete("/api/conversations/{conversation_id}")
def delete_conversation(conversation_id: str) -> dict:
    conversation = find(conversation_id)
    # Held until deletion: no turn can start meanwhile.
    if not conversation.lock.acquire(blocking=False):
        raise HTTPException(409, "This conversation is still answering a question.")
    CONVERSATIONS.pop(conversation.id, None)
    conversations.delete(conversation.id)
    return {"ok": True}


def industry_of(conversation: Conversation) -> str | None:
    """The chat's industry, else its project's."""
    if conversation.industry or not conversation.project_id:
        return conversation.industry
    project = projects.get(conversation.project_id)
    return project.industry if project else None


def owns(owner_id: str) -> bool:
    """Whether the request's user owns a row."""
    return owner_id == auth.user().id


def find(conversation_id: str, write: bool = True) -> Conversation:
    """The request user's chat. Reading also finds a chat in a demo project;
    404 for anyone else's, 403 for a change to a demo chat."""
    conversation = CONVERSATIONS.get(conversation_id)
    if conversation is None:
        raise HTTPException(404, "No such conversation.")
    if owns(conversation.owner_id):
        return conversation
    project = projects.get(conversation.project_id) if conversation.project_id else None
    if project is None or not project.demo:
        raise HTTPException(404, "No such conversation.")
    if write:
        raise HTTPException(403, "Demo projects are read-only.")
    return conversation


def last_active(conversation: Conversation) -> float:
    """When the last question was asked (epoch seconds); the creation time for
    turns saved without a time."""
    if conversation.turns and "at" in conversation.turns[-1]:
        return conversation.turns[-1]["at"]
    return conversation.created


def title(conversation: Conversation) -> str:
    """The renamed title, else the first question, shortened."""
    if conversation.title:
        return conversation.title
    if not conversation.turns:
        return "New conversation"
    first = conversation.turns[0]
    question = first["question"]
    if first.get("workflow"):  # "Treasury balance sheet benchmark – United Community Bank"
        run = first["workflow"]
        given = [v for v in run["inputs"].values() if v.strip()]
        question = run["title"] + (f" – {given[0]}" if given else "")
    return question if len(question) <= 60 else question[:57] + "..."


@app.post("/api/conversations/{conversation_id}/messages")
def send_message(conversation_id: str, message: Message) -> StreamingResponse:
    conversation = find(conversation_id)
    if conversation.lock.locked():
        raise HTTPException(409, "This conversation is still answering a question.")
    for name in message.files:
        if workspace.safe_file(conversation.workspace / "uploads", name) is None:
            raise HTTPException(400, f"No uploaded file named {name!r}.")
    if message.document and not (
        documents.in_chat(conversation, message.document)
        or sheets.in_chat(conversation, message.document)
    ):
        raise HTTPException(400, f"No document at {message.document!r}.")

    if message.disabled_sources is not None:
        if message.workflow:
            raise HTTPException(422, "A workflow run uses its workflow's data sources.")
        set_disabled_sources(conversation, message.disabled_sources)
    if message.timezone:
        conversation.timezone = message.timezone
    budget = reserve_or_429(conversation, "message")
    return ClosingStreamingResponse(
        stream_turn(
            conversation,
            message.text,
            message.files,
            message.document,
            message.workflow.model_dump() if message.workflow else None,
            budget=budget,
        ),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache"},
    )


class ClosingStreamingResponse(StreamingResponse):
    """A StreamingResponse that always closes its generator when it ends.

    On disconnect Starlette stops iterating without closing the generator.
    Closing it here runs stream_turn's `finally` (rollback, lock release)
    immediately. The generator is suspended at this point.
    """

    def __init__(self, generator, **kwargs):
        super().__init__(generator, **kwargs)
        self.generator = generator

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.generator.close()


def reserve_or_429(conversation: Conversation, kind: str) -> usage.RunBudget:
    """Reserve a run for the request's user; 429 with the reason when a limit is reached."""
    try:
        return usage.reserve(auth.user(), conversation.id, kind)
    except usage.LimitReached as error:
        raise HTTPException(429, {"reason": error.reason, "message": str(error)}) from None


def stream_turn(
    conversation: Conversation,
    text: str,
    files: list[str] | None = None,
    document: str | None = None,
    workflow: dict | None = None,
    budget: usage.RunBudget | None = None,
):
    """Run one agent turn, record its events, and send each as an SSE message.

    `budget`: the run reserved for it (usage.reserve), closed when the turn ends."""
    # Acquired inside the generator: the `finally` below releases it.
    if not conversation.lock.acquire(blocking=False):
        if budget:
            usage.finish(budget, ok=False)
        yield sse({"type": "error", "message": "This conversation is busy."})
        return
    conversation.budget = budget
    # Recorded live: a reopened conversation shows the turn in progress.
    events: list[dict] = []
    turn = {"question": text, "files": files or [], "events": events, "at": time.time()}
    if workflow:
        turn["workflow"] = workflow
    conversation.turns.append(turn)
    try:
        # closing(): run_turn's rollback completes before the `finally` below saves.
        with closing(agent.run_turn(conversation, text, files or [], document)) as turn:
            for event in turn:
                if budget and event["type"] in ("text_delta", "answer"):
                    budget.wrote_text = True
                record(events, event)
                yield sse(event)
        events.append({"type": "done"})
        yield sse({"type": "done"})
    finally:
        # Runs on finish, failure or disconnect (GeneratorExit rolls back run_turn).
        if not events or events[-1]["type"] not in ("done", "error"):
            # Disconnected mid-turn: recorded for the replayed transcript.
            events.append({"type": "error", "message": "Stopped before finishing."})
        conversation.budget = None
        try:
            if budget:
                usage.finish(budget, ok=events[-1]["type"] == "done")
            # Saved once per turn: the stored history contains only complete turns.
            conversations.save(conversation)
        finally:
            conversation.lock.release()


# Uploads: the name and size come from the client and are validated.

MAX_UPLOAD_BYTES = 25_000_000
# PDFs are sent base64-encoded in the request (32 MB request limit).
MAX_PDF_BYTES = 10_000_000


@app.put("/api/conversations/{conversation_id}/uploads/{name}")
async def upload_file(conversation_id: str, name: str, request: Request) -> dict:
    """Save the request body as uploads/<name>. Same name again: replaced."""
    conversation = find(conversation_id)
    size = await receive_upload(conversation.workspace / "uploads", name, request)
    return {"name": name, "size": size}


async def receive_upload(folder: Path, name: str, request: Request) -> int:
    """Check the name, type and size of an upload, and save it as folder/<name>.

    Shared by chat uploads and project documents. Returns the size in bytes.
    """
    if not workspace.valid_upload_name(name):
        raise HTTPException(400, "Upload a PDF, CSV or Excel file (.pdf .csv .xlsx .xls).")
    is_pdf = name.lower().endswith(".pdf")
    limit = MAX_PDF_BYTES if is_pdf else MAX_UPLOAD_BYTES

    # Read in chunks, stopping at the size limit.
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > limit:
            raise HTTPException(413, f"The file is over {limit // 1_000_000} MB.")
    if is_pdf and not data.startswith(b"%PDF-"):
        raise HTTPException(400, "That file is not a PDF.")

    if folder.resolve() != folder.parent.resolve() / folder.name:
        raise HTTPException(400, "The upload folder is not usable.")  # a planted symlink
    # Atomic replace: replaces a symlink at the target instead of writing through it.
    temporary = folder / f".{uuid.uuid4().hex}.part"
    temporary.write_bytes(data)
    os.replace(temporary, folder / name)
    return len(data)


# Artifact files are written by untrusted sandbox code and served from the host.

# Served inline; everything else is sent as an attachment (HTML/SVG could run scripts).
INLINE_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}

FILE_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'",
    # artifacts can be overwritten by later turns
    "Cache-Control": "no-cache",
}


@app.get("/api/conversations/{conversation_id}/files/outputs/{path:path}")
def get_output_file(conversation_id: str, path: str) -> FileResponse:
    conversation = find(conversation_id, write=False)
    return file_response(safe_output_path(conversation.workspace, path))


def file_response(file: Path | None) -> FileResponse:
    """Send a file with the safety headers: images inline, the rest downloaded."""
    if file is None:
        # Same response for missing and disallowed paths.
        raise HTTPException(404, "No such file.")
    media_type = INLINE_TYPES.get(file.suffix.lower())
    return FileResponse(
        file,
        media_type=media_type or "application/octet-stream",
        filename=file.name,
        content_disposition_type="inline" if media_type else "attachment",
        headers=FILE_HEADERS,
    )


def safe_output_path(work: Path, path: str) -> Path | None:
    """The file at outputs/<path>, or None (see workspace.safe_file)."""
    return workspace.safe_file(work / "outputs", path)


# ---- Projects ----------------------------------------------------------------


class NewProject(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    industry: str
    instructions: str = Field(default="", max_length=4000)


class ProjectChange(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    instructions: str | None = Field(default=None, max_length=4000)
    demo: bool | None = None  # owners only: show it to every user, read-only


def find_project(project_id: str, write: bool = True) -> projects.Project:
    """The request user's project, or (reading) a demo project; 404 for anyone
    else's, 403 for a change to a demo project."""
    project = projects.get(project_id)
    if project is None or not (owns(project.owner_id) or project.demo):
        raise HTTPException(404, "No such project.")
    if write and not owns(project.owner_id):
        raise HTTPException(403, "Demo projects are read-only.")
    return project


@app.post("/api/projects")
def create_project(body: NewProject) -> dict:
    if industries.find(INDUSTRIES, body.industry) is None:
        raise HTTPException(422, "No such industry.")
    name = body.name.strip() or "Untitled project"
    project = projects.create(
        name, body.industry, body.instructions.strip(), owner_id=auth.user().id
    )
    return {"id": project.id}


@app.get("/api/projects")
def list_projects() -> list[dict]:
    """The user's projects, then the demo projects of others (read-only).

    workflow: made by a prebuilt workflow (its chats have no data sources setting)."""
    own = [p for p in projects.list_all() if owns(p.owner_id)]
    demos = [p for p in projects.list_all() if p.demo and not owns(p.owner_id)]
    return [
        {
            "id": p.id,
            "name": p.name,
            "industry": p.industry,
            "workflow": p.workflow is not None,
            "demo": p.demo,
            "read_only": not owns(p.owner_id),
        }
        for p in own + demos
    ]


@app.get("/api/projects/{project_id}")
def get_project(project_id: str) -> dict:
    """Everything the project page shows."""
    project = find_project(project_id, write=False)
    chats = [c for c in CONVERSATIONS.values() if c.project_id == project.id]
    chats.sort(key=last_active, reverse=True)
    return {
        "id": project.id,
        "name": project.name,
        "instructions": project.instructions,
        "industry": project.industry,
        "demo": project.demo,
        "read_only": not owns(project.owner_id),
        "files": projects.list_files(project.id),
        "conversations": [
            {"id": c.id, "title": title(c), "updated": last_active(c)} for c in chats
        ],
    }


@app.patch("/api/projects/{project_id}")
def change_project(project_id: str, body: ProjectChange) -> dict:
    find_project(project_id)
    if body.demo is not None:
        if not auth.user().is_owner:
            raise HTTPException(403, "Only owners can show projects as demos.")
        projects.set_demo(project_id, body.demo)
    name = body.name.strip() if body.name is not None else None
    projects.update(project_id, name=name or None, instructions=body.instructions)
    return {"ok": True}


@app.delete("/api/projects/{project_id}")
def delete_project(project_id: str) -> dict:
    """Delete the project with its files, chats and schedules. 409 while any of
    its chats is running a turn."""
    find_project(project_id)
    remove_project(project_id)
    return {"ok": True}


def remove_project(project_id: str) -> None:
    """Delete a project with its files, chats and schedules. 409 while any of its
    chats is running a turn."""
    chats = [c for c in CONVERSATIONS.values() if c.project_id == project_id]
    # Held until deletion: no turn can start meanwhile.
    held = []
    for chat in chats:
        if not chat.lock.acquire(blocking=False):
            for other in held:
                other.lock.release()
            raise HTTPException(409, "A chat in this project is still answering a question.")
        held.append(chat)
    for schedule in schedules.list_all():
        if schedule.project_id == project_id:
            schedules.delete(schedule.id)
    for chat in chats:
        CONVERSATIONS.pop(chat.id, None)
        conversations.delete(chat.id)
    projects.delete(project_id)


@app.put("/api/projects/{project_id}/files/{name}")
async def upload_project_file(project_id: str, name: str, request: Request) -> dict:
    """Upload a document to the project. Same name again: replaced."""
    find_project(project_id)
    size = await receive_upload(projects.files_folder(project_id), name, request)
    projects.add_file(project_id, name, kind="upload")
    return {"name": name, "size": size}


@app.get("/api/projects/{project_id}/files/{name}")
def get_project_file(project_id: str, name: str) -> FileResponse:
    find_project(project_id, write=False)
    return file_response(workspace.safe_file(projects.files_folder(project_id), name))


class SaveRequest(BaseModel):
    path: str = Field(min_length=1, max_length=300)


@app.post("/api/conversations/{conversation_id}/save-to-project")
def save_to_project(conversation_id: str, body: SaveRequest) -> dict:
    """The "Save to project" button: tools.save_to_project, described by the chat's title."""
    conversation = find(conversation_id)
    try:
        description = title(conversation) if conversation.turns else ""
        copied: list[str] = []
        name = tools.save_output(conversation, body.path, description, copied=copied)
        return {"name": name, "names": copied}
    except ValueError as e:
        raise HTTPException(400, str(e)) from None


class UnsaveRequest(BaseModel):
    names: list[str] = Field(min_length=1, max_length=5)


@app.post("/api/conversations/{conversation_id}/unsave-from-project")
def unsave_from_project(conversation_id: str, body: UnsaveRequest) -> dict:
    """Undo a save: delete the project files this chat saved under these names
    (the `names` save-to-project returned). Other files are left alone."""
    conversation = find(conversation_id)
    if not conversation.project_id:
        raise HTTPException(400, "This chat is not in a project.")
    for name in body.names:
        projects.delete_artifact_of(conversation.project_id, name, conversation.id)
    return {"ok": True}


@app.delete("/api/projects/{project_id}/files/{name}")
def delete_project_file(project_id: str, name: str) -> dict:
    find_project(project_id)
    if not projects.delete_file(project_id, name):
        raise HTTPException(404, "No such file.")
    return {"ok": True}


class FileRename(BaseModel):
    name: str = Field(min_length=1, max_length=100)


@app.patch("/api/projects/{project_id}/files/{name}")
def rename_project_file(project_id: str, name: str, body: FileRename) -> dict:
    find_project(project_id)
    try:
        return {"name": projects.rename_file(project_id, name, body.name.strip())}
    except FileNotFoundError:
        raise HTTPException(404, "No such file.") from None
    except ValueError as e:
        raise HTTPException(400, str(e)) from None


# ---- All files -------------------------------------------------------------------
# The Files page: every upload and artifact across projects and chats.


@app.get("/api/files")
def list_all_files() -> list[dict]:
    """Every file, newest first. `path` is what the other routes take: the
    name in a project's files/, or uploads/<name> / outputs/<path> in a chat."""
    names = {}
    project_industries = {}
    files = []
    for project in projects.list_all():
        if not owns(project.owner_id):
            continue
        names[project.id] = project.name
        project_industries[project.id] = project.industry
        folder = projects.files_folder(project.id)
        for f in projects.list_files(project.id):
            files.append(
                {
                    "name": f["name"],
                    "path": f["name"],
                    "origin": "upload" if f["kind"] == "upload" else "generated",
                    "project_id": project.id,
                    "project_name": project.name,
                    "conversation_id": None,
                    "conversation_title": None,
                    "source_conversation": f["source_conversation"],
                    "description": f["description"],
                    "size": f["size"],
                    "created": f["created"],
                    "modified": (folder / f["name"]).stat().st_mtime,
                    "industry": project.industry,
                }
            )
    for conversation in CONVERSATIONS.values():
        if not owns(conversation.owner_id):
            continue
        industry = conversation.industry or project_industries.get(conversation.project_id or "")
        for origin, top in (("upload", "uploads"), ("generated", "outputs")):
            folder = conversation.workspace / top
            for path in sorted(folder.rglob("*")):
                relative = path.relative_to(folder).as_posix()
                # Skip half-written uploads (.x.part), hidden files and links.
                if any(part.startswith(".") for part in relative.split("/")):
                    continue
                if workspace.safe_file(folder, relative) is None:
                    continue
                stat = path.stat()
                files.append(
                    {
                        "name": path.name,
                        "path": f"{top}/{relative}",
                        "origin": origin,
                        "project_id": conversation.project_id,
                        "project_name": names.get(conversation.project_id or ""),
                        "conversation_id": conversation.id,
                        "conversation_title": title(conversation),
                        "source_conversation": None,
                        "description": "",
                        "size": stat.st_size,
                        # st_birthtime where available (macOS), else mtime.
                        "created": getattr(stat, "st_birthtime", stat.st_mtime),
                        "modified": stat.st_mtime,
                        "industry": industry,
                    }
                )
    files.sort(key=lambda f: f["modified"], reverse=True)
    return files


@app.get("/api/conversations/{conversation_id}/files/uploads/{name}")
def get_upload_file(conversation_id: str, name: str) -> FileResponse:
    conversation = find(conversation_id, write=False)
    return file_response(workspace.safe_file(conversation.workspace / "uploads", name))


@app.delete("/api/conversations/{conversation_id}/files/{path:path}")
def delete_chat_file(conversation_id: str, path: str) -> dict:
    """Delete one of a chat's uploads or outputs. The history is left unchanged."""
    conversation = find(conversation_id)
    if conversation.lock.locked():
        raise HTTPException(423, "The agent is still answering: delete it when it has finished.")
    top, _, rest = path.partition("/")
    file = None
    if top in ("uploads", "outputs"):
        file = workspace.safe_file(conversation.workspace / top, rest)
    if file is None:
        raise HTTPException(404, "No such file.")
    file.unlink()
    return {"ok": True}


# ---- Documents in the side pane ------------------------------------------------
# Markdown and text files (documents.py). A save names its base version;
# a newer file wins (409).


class DocumentSave(BaseModel):
    text: str = Field(max_length=documents.MAX_CHARS)
    base_version: str = Field(min_length=1, max_length=64)


def document_or_404(file: Path | None) -> Path:
    if file is None:
        raise HTTPException(404, "No such document.")
    return file


def save_document(file: Path, body: DocumentSave) -> dict:
    try:
        return {"version": documents.write(file, body.text, body.base_version)}
    except documents.Changed:
        raise HTTPException(409, "The document changed since you opened it.") from None


@app.get("/api/conversations/{conversation_id}/documents/{path:path}")
def get_chat_document(conversation_id: str, path: str) -> dict:
    return documents.read(
        document_or_404(documents.in_chat(find(conversation_id, write=False), path))
    )


@app.put("/api/conversations/{conversation_id}/documents/{path:path}")
def put_chat_document(conversation_id: str, path: str, body: DocumentSave) -> dict:
    conversation = find(conversation_id)
    if conversation.lock.locked():
        # 423: busy; the page retries.
        raise HTTPException(423, "The agent is still answering: save when it has finished.")
    return save_document(document_or_404(documents.in_chat(conversation, path)), body)


@app.get("/api/projects/{project_id}/documents/{name}")
def get_project_document(project_id: str, name: str) -> dict:
    find_project(project_id, write=False)
    file = documents.locate(projects.files_folder(project_id), name)
    return documents.read(document_or_404(file))


@app.put("/api/projects/{project_id}/documents/{name}")
def put_project_document(project_id: str, name: str, body: DocumentSave) -> dict:
    find_project(project_id)
    file = documents.locate(projects.files_folder(project_id), name)
    return save_document(document_or_404(file), body)


# Spreadsheets: saves are lists of operations (sheets.py).


class SheetSave(BaseModel):
    ops: list[dict] = Field(min_length=1, max_length=sheets.MAX_OPS)
    base_version: str = Field(min_length=1, max_length=64)


def save_sheet(file: Path, body: SheetSave) -> dict:
    try:
        return {"version": sheets.save(file, body.ops, body.base_version)}
    except documents.Changed:
        raise HTTPException(409, "The file changed since you opened it.") from None
    except ValueError as e:
        raise HTTPException(400, str(e)) from None


def sheet_or_404(file: Path | None) -> Path:
    if file is None:
        raise HTTPException(404, "No such spreadsheet.")
    return file


@app.get("/api/conversations/{conversation_id}/sheets/{path:path}")
def get_chat_sheet(conversation_id: str, path: str) -> dict:
    return sheets.read(sheet_or_404(sheets.in_chat(find(conversation_id, write=False), path)))


@app.post("/api/conversations/{conversation_id}/sheets/{path:path}")
def post_chat_sheet(conversation_id: str, path: str, body: SheetSave) -> dict:
    conversation = find(conversation_id)
    if conversation.lock.locked():
        raise HTTPException(423, "The agent is still answering: save when it has finished.")
    return save_sheet(sheet_or_404(sheets.in_chat(conversation, path)), body)


@app.get("/api/projects/{project_id}/sheets/{name}")
def get_project_sheet(project_id: str, name: str) -> dict:
    find_project(project_id, write=False)
    return sheets.read(sheet_or_404(sheets.locate(projects.files_folder(project_id), name)))


@app.post("/api/projects/{project_id}/sheets/{name}")
def post_project_sheet(project_id: str, name: str, body: SheetSave) -> dict:
    find_project(project_id)
    return save_sheet(sheet_or_404(sheets.locate(projects.files_folder(project_id), name)), body)


@app.get("/api/conversations/{conversation_id}/proposals")
def list_proposals(conversation_id: str) -> list[dict]:
    """The agent's changes still waiting for review, one per file. A
    spreadsheet's come with the review (each change in words, and a preview)."""
    conversation = find(conversation_id, write=False)
    result = []
    for p in documents.pending(conversation_id):
        if p.kind == "sheet":
            try:
                review = sheets.review(conversation, p)
            except ValueError:
                documents.set_status(p.id, "discarded")  # the file is gone or no longer editable
                continue
            result.append({"id": p.id, "path": p.path, "kind": "sheet", **review})
        else:
            result.append(
                {
                    "id": p.id,
                    "path": p.path,
                    "kind": "document",
                    "base_text": p.base_text,
                    "proposed_text": p.proposed_text,
                }
            )
    return result


class Resolution(BaseModel):
    # A document: the text the user accepted, or null if they rejected every change.
    text: str | None = Field(default=None, max_length=documents.MAX_CHARS)
    # A spreadsheet: the positions (from 0) of the changes the user accepted.
    accepted: list[int] = Field(default_factory=list, max_length=sheets.MAX_OPS)


@app.post("/api/conversations/{conversation_id}/proposals/{proposal_id}/resolve")
def resolve_proposal(conversation_id: str, proposal_id: str, body: Resolution) -> dict:
    conversation = find(conversation_id)
    proposal = documents.get(proposal_id)
    if proposal is None or proposal.conversation_id != conversation_id:
        raise HTTPException(404, "No such proposal.")
    if proposal.status != "pending":
        raise HTTPException(409, "These changes were already reviewed.")
    if conversation.lock.locked():
        raise HTTPException(423, "The agent is still answering: review when it has finished.")
    try:
        if proposal.kind == "sheet":
            return {"version": sheets.resolve(conversation, proposal, body.accepted)}
        return {"version": documents.resolve(conversation, proposal, body.text)}
    except documents.Changed:
        raise HTTPException(
            409, "The document changed after these changes were proposed, so they were dropped."
        ) from None
    except ValueError as e:
        raise HTTPException(404, str(e)) from None


@app.get("/api/lookups/{name}")
def search_lookup(name: str, q: str = "", state: str | None = None, limit: int = 20) -> dict:
    """Search a workflow input's pick list (lookups.py)."""
    if name not in lookups.names():
        raise HTTPException(404, f"No list named {name}")
    return {"built": lookups.load()["built"], "items": lookups.search(name, q[:100], state, limit)}


@app.get("/api/industries")
def list_industries() -> list[dict]:
    # reference.md is omitted: only the agent reads it.
    sources = datasources.by_id()
    unavailable = datasources.unavailable()
    shown = ("id", "name", "icon")
    return [
        {**industry, "workflows": [
            {k: v for k, v in w.items() if k != "reference"} for w in industry["workflows"]
        ], "data_sources": [
            {k: sources[s][k] for k in shown}
            for s in industry["data_sources"] if s not in unavailable
        ]}
        for industry in INDUSTRIES
    ]  # fmt: skip


class WorkflowStart(BaseModel):
    inputs: dict[str, str] = Field(default_factory=dict, max_length=10)
    # A rerun: refill this project's instructions.
    project_id: str | None = Field(default=None, max_length=100)


@app.post("/api/industries/{industry_id}/workflows/{workflow_id}/start")
def start_workflow(industry_id: str, workflow_id: str, body: WorkflowStart) -> dict:
    """A new project for the workflow (or, for a rerun, the project given, its
    instructions refilled), and the first question to ask in it.

    The browser then starts a chat in the project and sends the question.
    Pick-list inputs must hold values from their lists.
    """
    if body.project_id is not None:
        find_project(body.project_id)
    workflow = industries.find(industries.cached(), industry_id, workflow_id)
    if workflow is not None:
        try:
            industries.check_picks(workflow, body.inputs)
        except ValueError as error:
            raise HTTPException(422, str(error)) from None
    _, filled, project = start_or_raise(industry_id, workflow_id, body.inputs, body.project_id)
    return {"project_id": project.id, "prompt": filled["prompt"]}


def start_or_raise(
    industry_id: str, workflow_id: str, inputs: dict[str, str], project_id: str | None
) -> tuple[dict, dict[str, str], projects.Project]:
    """industries.start() for the request's user, with its errors as HTTP errors.
    A given project must be the user's."""
    if project_id is not None:
        find_project(project_id)
    try:
        return industries.start(
            industry_id, workflow_id, inputs, project_id, owner_id=auth.user().id
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from None
    except ValueError as error:
        raise HTTPException(422, str(error)) from None


def record(events: list[dict], event: dict) -> None:
    """Add an event to a turn's transcript, keeping it the size of what it shows.

    Consecutive text_deltas are merged; the final answer replaces the streamed
    copy. Must match the client's reducer in web/src/App.tsx.
    """
    last = events[-1] if events else None
    if event["type"] == "text_delta" and last and last["type"] == "text_delta":
        events[-1] = {**last, "text": last["text"] + event["text"]}
    elif event["type"] == "answer" and last and last["type"] == "text_delta":
        events[-1] = event
    else:
        events.append(event)


def sse(event: dict) -> str:
    return f"event: {event['type']}\ndata: {json.dumps(event)}\n\n"


# ---- Schedules ---------------------------------------------------------------
# A scheduled run is a server-side rerun: refill the project's instructions,
# start a chat and run the turn with no browser attached (via stream_turn).
#
# tick() is called by a timer thread and by POST /api/schedules/tick (for a
# cloud cron with scale-to-zero: SCHEDULER=off, SCHEDULER_TOKEN set).

TICK_SECONDS = 30
TICKING = threading.Lock()  # one tick at a time in this process

# Appended to a scheduled run's question.
SCHEDULED_NOTE = (
    "\n\n(This is a scheduled run: no one is watching. Don't stop to ask: make the "
    "reasonable choice and say which in one clause. If you can't go on, stop and say why.)"
)


def scheduler_timer(stop: threading.Event) -> None:
    while not stop.wait(TICK_SECONDS):
        try:
            tick()
        except Exception as error:  # keep the timer alive whatever happens
            print(f"scheduler: {type(error).__name__}: {error}", flush=True)


def tick() -> int:
    """Run the due schedules, one after another. Returns how many ran.

    claim() ensures each due schedule runs once across instances."""
    if not TICKING.acquire(blocking=False):
        return 0  # a tick is already running in this process
    try:
        purge_inactive_trials()
        ran = 0
        schedules.fail_stuck(time.time())
        for schedule in schedules.due(time.time()):
            if schedules.claim(schedule, time.time()):
                run_scheduled(schedule)
                ran += 1
        return ran
    finally:
        TICKING.release()


def run_scheduled(schedule: schedules.Schedule) -> None:
    """One run of a schedule: a new chat in its project. Records 'ok' or 'failed'."""
    conversation_id = None
    status = "failed"
    try:
        workflow, filled, project = industries.start(
            schedule.industry, schedule.workflow_id, schedule.inputs, schedule.project_id
        )
        owner = users.get(project.owner_id)
        if owner is None:
            raise LookupError("The project's owner no longer exists.")
        conversation = conversations.new(project.id, schedule.industry, project.owner_id)
        budget = usage.reserve(owner, conversation.id, "scheduled")  # LimitReached: failed
        conversations.save(conversation)
        CONVERSATIONS[conversation.id] = conversation
        conversation_id = conversation.id
        run = {
            "industry": schedule.industry,
            "id": schedule.workflow_id,
            "title": workflow["title"],
            "inputs": schedule.inputs,
            "scheduled": schedule.id,
        }
        prompt = filled["prompt"] + SCHEDULED_NOTE
        for _ in stream_turn(conversation, prompt, workflow=run, budget=budget):
            pass
        events = conversation.turns[-1]["events"] if conversation.turns else []
        if events and not any(event["type"] == "error" for event in events):
            status = "ok"
    except Exception as error:
        print(f"scheduled run {schedule.id}: {type(error).__name__}: {error}", flush=True)
    finally:
        schedules.finish(schedule.id, status, conversation_id)


def schedule_json(schedule: schedules.Schedule) -> dict:
    workflow = industries.find(INDUSTRIES, schedule.industry, schedule.workflow_id)
    given = [v for v in schedule.inputs.values() if str(v).strip()]
    return {
        "id": schedule.id,
        "project_id": schedule.project_id,
        "industry": schedule.industry,
        "workflow_id": schedule.workflow_id,
        "title": workflow["title"] if workflow else schedule.workflow_id,
        "label": given[0] if given else "",
        "inputs": schedule.inputs,
        "repeat": schedule.repeat,
        "description": schedules.describe(schedule.repeat),
        "enabled": schedule.enabled,
        "next_run": schedule.next_run,
        "last_run": schedule.last_run,
        "last_status": schedule.last_status,
        "last_conversation": schedule.last_conversation,
    }


class Repeat(BaseModel):
    frequency: str = Field(max_length=20)
    time: str = Field(max_length=5)
    timezone: str = Field(max_length=64)
    weekday: int | None = None
    day: int | None = None


class ScheduleCreate(Repeat):
    industry: str = Field(max_length=100)
    workflow_id: str = Field(max_length=100)
    inputs: dict[str, str] = Field(default_factory=dict, max_length=10)
    project_id: str | None = Field(default=None, max_length=100)  # else a new project


class ScheduleUpdate(BaseModel):
    frequency: str | None = Field(default=None, max_length=20)
    time: str | None = Field(default=None, max_length=5)
    timezone: str | None = Field(default=None, max_length=64)
    weekday: int | None = None
    day: int | None = None
    inputs: dict[str, str] | None = Field(default=None, max_length=10)
    enabled: bool | None = None


def checked_repeat(**fields) -> dict:
    try:
        return schedules.check(**fields)
    except ValueError as error:
        raise HTTPException(422, str(error)) from None


def find_schedule(schedule_id: str) -> schedules.Schedule:
    """The request user's schedule (one in their project); 404 for anyone else's."""
    schedule = schedules.get(schedule_id)
    if schedule is None or not owns_project(schedule.project_id):
        raise HTTPException(404, "No such schedule.")
    return schedule


def owns_project(project_id: str) -> bool:
    project = projects.get(project_id)
    return bool(project and owns(project.owner_id))


def check_can_schedule() -> None:
    """In the hosted demo, only owners schedule runs (each run costs a question)."""
    if config.hosted() and not auth.user().is_owner:
        raise HTTPException(403, "Scheduling is not available in the demo.")


@app.get("/api/schedules")
def list_schedules() -> list[dict]:
    return [schedule_json(s) for s in schedules.list_all() if owns_project(s.project_id)]


@app.post("/api/schedules")
def create_schedule(body: ScheduleCreate) -> dict:
    """Schedule a workflow in the given project, or in a new one."""
    check_can_schedule()
    repeat = checked_repeat(
        frequency=body.frequency,
        time=body.time,
        timezone=body.timezone,
        weekday=body.weekday,
        day=body.day,
    )
    if body.project_id and schedules.find_for(body.project_id, body.workflow_id):
        raise HTTPException(409, "This workflow is already scheduled in that project.")
    _, _, project = start_or_raise(body.industry, body.workflow_id, body.inputs, body.project_id)
    schedule = schedules.create(project.id, body.industry, body.workflow_id, body.inputs, repeat)
    return schedule_json(schedule)


@app.patch("/api/schedules/{schedule_id}")
def update_schedule(schedule_id: str, body: ScheduleUpdate) -> dict:
    """Change when it runs, its inputs, or pause (enabled: false) / resume it."""
    schedule = find_schedule(schedule_id)
    check_can_schedule()
    changes = body.model_dump(include={"frequency", "time", "timezone", "weekday", "day"})
    try:
        repeat = schedules.change(schedule.repeat, **changes)
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    if body.inputs is not None:
        workflow = industries.find(INDUSTRIES, schedule.industry, schedule.workflow_id)
        try:
            industries.fill(workflow or {}, body.inputs)
        except (ValueError, KeyError) as error:
            raise HTTPException(422, str(error)) from None
    updated = schedules.update(schedule.id, repeat, body.inputs, body.enabled)
    return schedule_json(updated)


@app.get("/api/schedules/{schedule_id}/runs")
def schedule_runs(schedule_id: str) -> list[dict]:
    """The runs of the schedule's workflow in its project (manual runs
    included), newest first."""
    schedule = find_schedule(schedule_id)
    return conversations.runs_of(schedule.project_id, schedule.workflow_id)


@app.delete("/api/schedules/{schedule_id}")
def delete_schedule(schedule_id: str) -> dict:
    find_schedule(schedule_id)
    schedules.delete(schedule_id)
    return {"ok": True}


@app.post("/api/schedules/{schedule_id}/run")
def run_schedule_now(schedule_id: str) -> dict:
    """Make it due and tick in the background. The regular next run time is kept."""
    find_schedule(schedule_id)
    check_can_schedule()
    schedules.run_soon(schedule_id)
    threading.Thread(target=tick, daemon=True).start()
    return {"ok": True}


@app.post("/api/schedules/tick")
def tick_endpoint(authorization: str | None = Header(default=None)) -> dict:
    """For a cloud cron (e.g. every 5 minutes) when the server scales to zero.

    Runs due schedules before responding: a scale-to-zero host may suspend
    work after the response. Disabled unless SCHEDULER_TOKEN is set; send it
    as 'Authorization: Bearer <token>'."""
    token = os.environ.get("SCHEDULER_TOKEN", "")
    if not token:
        raise HTTPException(403, "The tick endpoint is off: set SCHEDULER_TOKEN to use it.")
    if not hmac.compare_digest((authorization or "").encode(), f"Bearer {token}".encode()):
        raise HTTPException(401, "Wrong or missing token.")
    return {"ran": tick()}


# ---- The signed-in user ---------------------------------------------------------


@app.get("/api/me")
def me() -> dict:
    """Who is signed in. Open without sign-in: the page shows its sign-in screen
    when signed_in is false."""
    current = auth.CURRENT.get()
    providers = [p for p in auth.PROVIDERS if os.environ.get(f"{p.upper()}_CLIENT_ID")]
    if current is None:
        return {"signed_in": False, "hosted": config.hosted(), "providers": providers}
    return {
        "signed_in": True,
        "hosted": config.hosted(),
        "user": {"name": current.name, "email": current.email, "role": current.role},
        # Whether a question can be asked now; why not otherwise.
        "live": usage.availability(current),
    }


# ---- Usage and limits (owners) ---------------------------------------------------


def check_owner() -> None:
    if not auth.user().is_owner:
        raise HTTPException(403, "Only owners can see usage and change limits.")


@app.get("/api/admin/usage")
def usage_report() -> dict:
    """Totals today and ever, every limit, the latest runs."""
    check_owner()
    return usage.report()


class LimitChanges(BaseModel):
    values: dict[str, float] = Field(min_length=1, max_length=50)


@app.patch("/api/admin/limits")
def change_limits(body: LimitChanges) -> dict:
    """Change limits; each applies from the next run (no redeploy)."""
    check_owner()
    unknown = [key for key in body.values if key not in usage.LIMITS]
    if unknown:
        raise HTTPException(422, f"No limit named {unknown[0]!r}.")
    try:
        for key, value in body.values.items():
            usage.set_limit(key, value)
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    return usage.report(recent=0)


@app.delete("/api/me")
def delete_me() -> dict:
    """Delete the signed-in account with its projects, chats and files."""
    current = auth.user()
    if current.id == users.LOCAL.id:
        raise HTTPException(400, "There is no account to delete without sign-in.")
    remove_user(current.id)
    return {"ok": True}


def remove_user(user_id: str) -> None:
    """Delete a user with their projects, chats and files. 409 while one of
    their chats is running a turn. Their usage rows stay, for the totals."""
    for project in projects.list_all():
        if project.owner_id == user_id:
            remove_project(project.id)
    for conversation in list(CONVERSATIONS.values()):
        if conversation.owner_id == user_id:
            CONVERSATIONS.pop(conversation.id, None)
            conversations.delete(conversation.id)
    users.delete(user_id)


# Hosted demo: trial accounts unused this long are deleted with their data.
TRIAL_RETENTION_DAYS = 30


def purge_inactive_trials() -> int:
    """Delete trial accounts not seen for TRIAL_RETENTION_DAYS (hosted mode, at
    most once a UTC day; called by tick()). Returns how many were deleted."""
    if not config.hosted() or not usage.claim_daily("purge_inactive_trials"):
        return 0
    deleted = 0
    for user in users.inactive_trials(time.time() - TRIAL_RETENTION_DAYS * 86400):
        try:
            remove_user(user.id)
            deleted += 1
        except HTTPException:
            pass  # a chat is running: next time
    return deleted


# The built web app (cd web && npm run build), served last so /api routes win.
# In development, Vite serves it on :5173 instead.
WEB_DIST = Path(__file__).resolve().parents[2] / "web" / "dist"


@app.api_route("/api/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
def no_such_route(path: str) -> None:
    raise HTTPException(404, "No such API route.")


if WEB_DIST.is_dir():
    app.mount("/", StaticFiles(directory=WEB_DIST, html=True), name="web")


if __name__ == "__main__":
    # Loopback only: the API has no authentication.
    uvicorn.run("data_agent.server:app", host="127.0.0.1", port=8000, reload=True)
