"""Tests for the agent inside a project chat: its prompt, tools and files."""

import base64
import io
import json

import pypdf
import pytest
from anthropic.types import TextBlock, ToolUseBlock
from test_analysis import docker  # skips the test unless the sandbox image is built

from data_agent import agent, analysis, conversations, llm, projects, schedules, tools, workspace
from data_agent.conversations import Conversation


@pytest.fixture
def project(work):
    return projects.create("Deposits review")


@pytest.fixture
def chat(project, work):
    """A chat inside the project (its workspace is the `work` folder)."""
    return Conversation(id="test-conversation", workspace=work, project_id=project.id)


def project_folder(project):
    return projects.files_folder(project.id)


def make_pdf(pages: int) -> bytes:
    """A real PDF of blank pages (read_document counts and slices pages)."""
    writer = pypdf.PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=200, height=200)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def pages_in(block: dict) -> int:
    return len(pypdf.PdfReader(io.BytesIO(base64.b64decode(block["source"]["data"]))).pages)


def add_upload(project, name: str, data: bytes):
    (project_folder(project) / name).write_bytes(data)
    projects.add_file(project.id, name, "upload")


# ---- What Claude is told -----------------------------------------------------


def test_loose_chat_gets_the_usual_prompt_and_no_save_tool(conversation):
    assert agent.system_prompt(conversation) == agent.SYSTEM_PROMPT
    names = [t["name"] for t in tools.definitions_for(conversation)]
    assert "read_document" in names
    assert "save_to_project" not in names


def test_project_chat_gets_the_project_tools(chat):
    names = [t["name"] for t in tools.definitions_for(chat)]
    assert names[-5:] == [
        "read_document",
        "edit_document",
        "edit_sheet",
        "manage_schedule",
        "save_to_project",
    ]


def test_prompt_has_the_project_instructions_and_files(project, chat):
    projects.update(project.id, instructions="Amounts are in $ millions.")
    add_upload(project, "Q2 memo.pdf", b"%PDF-" + b"x" * 2000)
    (project_folder(project) / "deposits.png").write_bytes(b"png")
    projects.add_file(project.id, "deposits.png", "artifact", "Deposits 2010-2026", chat.id)
    (project_folder(project) / "old.csv").write_bytes(b"a")
    projects.add_file(project.id, "old.csv", "artifact", "", "another-chat")

    prompt = agent.system_prompt(chat)

    assert prompt.startswith(agent.SYSTEM_PROMPT)
    assert "# Project: Deposits review" in prompt
    assert "Amounts are in $ millions." in prompt
    assert "- project/Q2 memo.pdf (uploaded, 2 KB, " in prompt
    assert "- project/deposits.png (saved from this chat, 1 KB, " in prompt
    assert prompt.split("deposits.png")[1].split("\n")[0].endswith(": Deposits 2010-2026")
    assert "- project/old.csv (saved from another chat, " in prompt
    # Uploads and artifacts are listed in separate groups, uploads first.
    uploaded, generated = prompt.split("Uploaded by the user")[1].split("Artifacts generated")
    assert "Q2 memo.pdf" in uploaded and "deposits.png" not in uploaded
    assert "deposits.png" in generated and "old.csv" in generated and "memo" not in generated


def test_empty_project_says_so(chat):
    assert agent.system_prompt(chat).count("(none yet)") == 2  # no uploads, no artifacts


def test_long_file_lists_are_cut(project, chat, monkeypatch):
    monkeypatch.setattr(agent, "MAX_LISTED_FILES", 2)
    for i in range(3):
        add_upload(project, f"f{i}.csv", b"x")
    prompt = agent.system_prompt(chat)
    assert prompt.count("- project/f") == 2
    assert "... and 1 older files" in prompt


# ---- read_document -------------------------------------------------------------


def test_read_a_project_pdf(project, chat):
    pdf = make_pdf(2)
    add_upload(project, "memo.pdf", pdf)

    document, note = tools.run("read_document", {"path": "project/memo.pdf"}, chat)

    assert document == {
        "type": "document",
        "title": "memo.pdf",
        "source": {
            "type": "base64",
            "media_type": "application/pdf",
            "data": base64.standard_b64encode(pdf).decode("ascii"),
        },
    }
    assert note == {"type": "text", "text": "Opened project/memo.pdf: all 2 pages."}


def test_a_long_pdf_opens_a_few_pages_at_a_time(project, chat):
    add_upload(project, "filing.pdf", make_pdf(tools.MAX_PDF_PAGES + 5))

    # Whole: no PDF for Claude, only how to open part of it.
    note = tools.read_document("project/filing.pdf", chat)
    assert note.startswith("project/filing.pdf has 25 pages, too many to open at once.")
    assert "pages='1-5'" in note

    document, note = tools.read_document("project/filing.pdf", chat, pages="3-4")
    assert pages_in(document) == 2
    assert note["text"] == "Opened project/filing.pdf: pages 3-4 of 25."

    document, _ = tools.read_document("project/filing.pdf", chat, pages=" 25 ")
    assert pages_in(document) == 1


@pytest.mark.parametrize(
    "pages, error",
    [
        ("0-2", "has pages 1-25"),
        ("5-3", "has pages 1-25"),
        ("24-26", "has pages 1-25"),
        ("one", "Give pages like"),
        ("1-21", "at most 20 pages"),
    ],
)
def test_bad_pdf_pages_are_refused(project, chat, pages, error):
    add_upload(project, "filing.pdf", make_pdf(25))
    with pytest.raises(ValueError, match=error):
        tools.read_document("project/filing.pdf", chat, pages=pages)


def test_pages_is_for_pdfs_and_a_broken_pdf_is_an_error(project, chat):
    add_upload(project, "notes.md", b"# Notes")
    add_upload(project, "broken.pdf", b"%PDF-1.4 not really")
    with pytest.raises(ValueError, match="pages only works for PDFs"):
        tools.read_document("project/notes.md", chat, pages="1")
    with pytest.raises(ValueError, match="Can't read project/broken.pdf as a PDF"):
        tools.read_document("project/broken.pdf", chat)


def test_read_an_image_from_outputs(chat):
    (chat.workspace / "outputs" / "chart.png").write_bytes(b"png")
    image, _ = tools.read_document("outputs/chart.png", chat)
    assert image["type"] == "image"
    assert image["source"]["media_type"] == "image/png"


def test_text_files_come_back_as_text_and_data_files_as_a_hint(project, chat):
    add_upload(project, "notes.md", b"# Notes\nhello")
    add_upload(project, "sales.xlsx", b"PK")
    assert tools.read_document("project/notes.md", chat) == "# Notes\nhello"
    assert "pd.read_excel('project/sales.xlsx')" in tools.read_document("project/sales.xlsx", chat)


@pytest.mark.parametrize(
    "path",
    [
        "project/missing.pdf",
        "project/../../../etc/passwd",
        "uploads/../../secret.pdf",
        "data/x.parquet",  # not one of the allowed folders
        "/etc/passwd",
    ],
)
def test_read_document_refuses_other_paths(chat, path):
    with pytest.raises(ValueError):
        tools.read_document(path, chat)


def test_read_document_refuses_a_symlink(project, chat, tmp_path):
    secret = tmp_path / "secret.pdf"
    secret.write_bytes(b"%PDF- secret")
    (project_folder(project) / "memo.pdf").symlink_to(secret)
    with pytest.raises(ValueError, match="No file"):
        tools.read_document("project/memo.pdf", chat)


def test_loose_chat_has_no_project_folder(conversation):
    with pytest.raises(ValueError, match="uploads/ or outputs/"):
        tools.read_document("project/memo.pdf", conversation)


# ---- save_to_project -----------------------------------------------------------


def make_output(chat, name="chart.png", data=b"png"):
    (chat.workspace / "outputs" / name).write_bytes(data)


def test_save_copies_the_file_and_records_it(project, chat):
    make_output(chat)

    result = tools.run(
        "save_to_project", {"path": "outputs/chart.png", "description": "Deposits"}, chat
    )

    assert result == "Saved to the project as project/chart.png."
    assert (project_folder(project) / "chart.png").read_bytes() == b"png"
    [saved] = projects.list_files(project.id)
    assert saved["kind"] == "artifact"
    assert saved["description"] == "Deposits"
    assert saved["source_conversation"] == chat.id


def test_save_never_overwrites(project, chat):
    make_output(chat)
    add_upload(project, "chart.png", b"the user's own")

    assert tools.save_to_project("outputs/chart.png", "a", chat) == (
        "The name chart.png was taken, so it was saved as project/chart (2).png."
    )
    assert tools.save_output(chat, "outputs/chart.png", "b") == "chart (3).png"
    assert (project_folder(project) / "chart.png").read_bytes() == b"the user's own"


def test_a_chart_is_saved_with_its_picture(project, chat):
    make_output(chat, "rates.vl.json", b"{}")
    make_output(chat, "rates.png", b"png")
    add_upload(project, "rates.vl.json", b"{}")  # name taken: both get " (2)"

    assert tools.save_output(chat, "outputs/rates.vl.json", "Rates") == "rates (2).vl.json"
    names = {f["name"] for f in projects.list_files(project.id)}
    assert {"rates (2).vl.json", "rates (2).png"} <= names


def test_save_under_a_new_name(project, chat):
    make_output(chat)
    assert tools.save_output(chat, "outputs/chart.png", "", name="deposits by year.png") == (
        "deposits by year.png"
    )


@pytest.mark.parametrize("name", ["run.py", "evil.exe", "../escape.png", ".hidden.png"])
def test_save_refuses_bad_names(chat, name):
    make_output(chat)
    with pytest.raises(ValueError, match="Can't save"):
        tools.save_output(chat, "outputs/chart.png", "", name=name)


@pytest.mark.parametrize(
    "path", ["uploads/sales.csv", "outputs/../uploads/sales.csv", "data/x.parquet", "chart.png"]
)
def test_save_only_takes_files_from_outputs(chat, path):
    (chat.workspace / "uploads" / "sales.csv").write_text("a")
    with pytest.raises(ValueError, match="No file"):
        tools.save_output(chat, path, "")


def test_save_refuses_a_symlink_planted_in_outputs(chat, tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("secret")
    (chat.workspace / "outputs" / "notes.txt").symlink_to(secret)
    with pytest.raises(ValueError, match="No file"):
        tools.save_output(chat, "outputs/notes.txt", "")


def test_save_needs_a_project(conversation):
    make_output(conversation)
    with pytest.raises(ValueError, match="not in a project"):
        tools.save_output(conversation, "outputs/chart.png", "")


# ---- In the agent loop -----------------------------------------------------------


def test_a_pdf_goes_to_claude_as_a_block_and_to_the_screen_as_text(monkeypatch, project, chat):
    add_upload(project, "memo.pdf", make_pdf(1))
    replies = [
        type("R", (), {"stop_reason": "tool_use", "content": [
            ToolUseBlock(type="tool_use", id="t1", name="read_document",
                         input={"path": "project/memo.pdf"})
        ]}),
        type("R", (), {"stop_reason": "end_turn", "content": [
            TextBlock(type="text", text="ok [1]\n\n**Sources**\n1. memo.pdf, p. 1")
        ]}),
    ]  # fmt: skip
    seen = []

    def stream(messages, system, tool_definitions, max_tokens=16000):
        seen.append((system, [t["name"] for t in tool_definitions]))
        return replies.pop(0)
        yield  # makes this a generator, like llm.stream

    monkeypatch.setattr(llm, "stream", stream)
    events = list(agent.run_turn(chat, "What does the memo say?"))

    tool_end = next(e for e in events if e["type"] == "tool_end")
    assert tool_end["output"] == "Opened project/memo.pdf: its 1 page."
    result = chat.history[2]["content"][0]
    assert result["content"][0] == {"type": "text", "text": "Ref Q1."}
    assert result["content"][1]["type"] == "document"
    assert json.loads(json.dumps(chat.history)) == chat.history  # still saveable
    assert "# Project: Deposits review" in seen[0][0]
    assert "save_to_project" in seen[0][1]


# ---- The sandbox ---------------------------------------------------------------


def test_project_files_are_mounted_read_only_only_in_project_chats(tmp_path):
    files = tmp_path / "projects" / "p" / "files"
    with_project = " ".join(analysis.docker_command("x", tmp_path, files))
    assert f"-v {files}:/workspace/project:ro" in with_project
    assert "/workspace/project" not in " ".join(analysis.docker_command("x", tmp_path))


def test_run_python_gets_the_project_folder(monkeypatch, project, chat):
    seen = []
    monkeypatch.setattr(analysis, "run_python", lambda code, work, files=None: seen.append(files))
    tools.run("run_python", {"code": "1"}, chat)
    assert seen == [project_folder(project)]


@docker
def test_sandbox_reads_project_files_but_cannot_change_them(project, chat):
    add_upload(project, "sales.csv", b"amount\n2\n3\n")
    output = tools.run_python(
        "import pandas as pd\nprint(pd.read_csv('project/sales.csv').amount.sum())", chat
    )
    assert output.strip() == "5"
    with pytest.raises(RuntimeError, match="Read-only file system"):
        tools.run_python("open('project/sales.csv', 'w')", chat)
    assert workspace.safe_file(project_folder(project), "sales.csv").read_bytes() == (
        b"amount\n2\n3\n"
    )


def test_every_tool_but_the_plan_takes_an_optional_step(chat):
    definitions = tools.definitions_for(chat)
    assert definitions[0]["name"] == "plan_steps"
    assert "step" not in definitions[0]["input_schema"]["properties"]
    for tool in definitions[1:]:
        schema = tool["input_schema"]
        assert schema["properties"]["step"]["type"] == "integer", tool["name"]
        assert "step" not in schema.get("required", []), tool["name"]
    # The shared definitions themselves are left unchanged.
    assert all("step" not in t["input_schema"]["properties"] for t in tools.TOOL_DEFINITIONS)


def test_step_and_old_status_are_not_passed_to_the_tool(monkeypatch, chat):
    seen = {}
    fake = lambda **kwargs: seen.update(kwargs) or "ok"  # noqa: E731
    monkeypatch.setitem(tools.FUNCTIONS, "list_tables", fake)
    assert tools.run("list_tables", {"step": 2, "status": "Looking around"}, chat) == "ok"
    assert seen == {"access": None}  # only what the server supplies


def test_plan_steps_just_confirms(chat):
    steps = {"steps": ["Scope the topic", "Write the summary"]}
    assert tools.run("plan_steps", steps, chat) == "Plan shown to the user."


def test_a_chat_in_an_industry_is_told_so(conversation):
    conversation.industry = "banking"
    prompt = agent.system_prompt(conversation)
    assert prompt.startswith(agent.SYSTEM_PROMPT)
    assert "# Industry: Banking" in prompt
    conversation.industry = "no-such-industry"
    assert agent.system_prompt(conversation) == agent.SYSTEM_PROMPT


def test_a_project_chat_gets_its_projects_industry(work):
    project = projects.create("Trials", industry="healthcare-life-sciences")
    chat = Conversation(id="test-conversation", workspace=work, project_id=project.id)
    prompt = agent.system_prompt(chat)
    assert "# Industry: Healthcare & Life Sciences" in prompt
    assert prompt.index("# Industry") < prompt.index("# Project: Trials")


# ---- Guides --------------------------------------------------------------------


def test_the_visualization_guide_loads_on_demand():
    guide = tools.run("read_guide", {"name": "visualization"}, None)
    assert "save_chart(chart, " in guide and "geo/us-counties.json" in guide
    # The system prompt names the guide; its contents are loaded on demand.
    assert 'read_guide("visualization")' in agent.SYSTEM_PROMPT
    assert "mark_geoshape" not in agent.SYSTEM_PROMPT
    with pytest.raises(ValueError, match="No guide named 'maps'"):
        tools.read_guide("maps")


# ---- manage_schedule --------------------------------------------------------------


def test_schedule_the_workflow_this_chat_ran(work):
    project = projects.create("Deposit market share – Georgia", industry="banking")
    chat = Conversation(id="run-chat", workspace=work, project_id=project.id)
    chat.timezone = "America/Chicago"
    chat.turns = [{"question": "...", "workflow": {"id": "deposit-market-share",
                   "industry": "banking", "title": "Deposit market share",
                   "inputs": {"state": "Georgia", "county": ""}}}]  # fmt: skip
    projects.update(project.id, instructions="old")

    result = tools.run(
        "manage_schedule",
        {"action": "create", "workflow": "deposit-market-share", "frequency": "monthly",
         "day": 15, "time": "8:00"},
        chat,
    )  # fmt: skip

    [schedule] = schedules.list_all()
    assert schedule.project_id == project.id  # this chat's project
    assert schedule.inputs == {"state": "Georgia", "county": ""}  # this run's inputs
    assert (schedule.timezone, schedule.time, schedule.day) == ("America/Chicago", "08:00", 15)
    assert result.startswith(f"Scheduled: {schedule.id}: Deposit market share – Georgia, ")
    assert "Monthly on day 15 at 8:00 (America/Chicago), next run " in result
    assert "Georgia" in projects.get(project.id).instructions  # refilled


def test_schedule_another_workflow_makes_its_own_project(chat):
    tools.manage_schedule(
        "create", chat, workflow="treasury-balance-sheet-benchmark",
        inputs={"bank": "Synovus"}, frequency="quarterly", time="07:00",
    )  # fmt: skip
    [schedule] = schedules.list_all()
    assert schedule.project_id != chat.project_id
    assert projects.get(schedule.project_id).name == "Balance sheet benchmark – Synovus"
    assert schedule.timezone == "UTC"  # no time zone from the browser


def test_list_change_pause_resume_delete(chat):
    tools.manage_schedule(
        "create", chat, workflow="deposit-market-share", inputs={"state": "Ohio"},
        frequency="daily", time="06:00",
    )  # fmt: skip
    [schedule] = schedules.list_all()
    sid = schedule.id

    assert tools.manage_schedule("list", chat).startswith(f"{sid}: Deposit market share – Ohio")
    assert "Weekly on Friday at 6:00" in tools.manage_schedule(
        "update", chat, schedule_id=sid, frequency="weekly", weekday=4
    )
    assert "– Iowa" in tools.manage_schedule(
        "update", chat, schedule_id=sid, inputs={"state": "Iowa"}
    )
    assert tools.manage_schedule("pause", chat, schedule_id=sid).endswith(", paused.")
    assert ", next run " in tools.manage_schedule("resume", chat, schedule_id=sid)
    assert tools.manage_schedule("delete", chat, schedule_id=sid).startswith("Deleted")
    assert tools.manage_schedule("list", chat) == "No scheduled workflows yet."


@pytest.mark.parametrize(
    "arguments, error",
    [
        ({"action": "create", "workflow": "deposit-market-share"}, "needs workflow, frequency"),
        ({"action": "create", "workflow": "deposit-market-share", "frequency": "daily",
          "time": "09:00"}, "State is required"),
        ({"action": "pause"}, "needs schedule_id"),
        ({"action": "delete", "schedule_id": "nope"}, "No schedule 'nope'"),
        ({"action": "explode", "schedule_id": "x"}, "No schedule"),
    ],
)  # fmt: skip
def test_manage_schedule_explains_mistakes(chat, arguments, error):
    with pytest.raises(ValueError, match=error):
        tools.run("manage_schedule", arguments, chat)
    assert schedules.list_all() == []


def test_a_follow_up_chat_schedules_in_the_workflow_project_once(work):
    project = projects.create("Deposit market share – Ohio", industry="banking")
    run_chat = Conversation(id="run-chat", workspace=work, project_id=project.id)
    run_chat.turns = [{"question": "...", "events": [], "workflow": {"id": "deposit-market-share",
                       "industry": "banking", "title": "Deposit market share",
                       "inputs": {"state": "Ohio"}}}]  # fmt: skip
    conversations.save(run_chat)
    follow_up = Conversation(id="follow-up", workspace=work, project_id=project.id)

    tools.manage_schedule(
        "create", follow_up, workflow="deposit-market-share", frequency="daily", time="07:00"
    )
    [schedule] = schedules.list_all()
    assert (schedule.project_id, schedule.inputs) == (project.id, {"state": "Ohio"})

    # A second request updates the existing schedule.
    with pytest.raises(ValueError, match="already has this schedule: .*action 'update'"):
        tools.manage_schedule(
            "create",
            follow_up,
            workflow="deposit-market-share",
            frequency="quarterly",
            time="07:00",
        )
    assert len(schedules.list_all()) == 1
