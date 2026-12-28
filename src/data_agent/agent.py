"""The agent loop: let Claude call tools until it has an answer.

    ┌──────────────────────────────────────────────┐
    │ send history + tool definitions to Claude    │◄──────┐
    └──────────────────────┬───────────────────────┘       │
                           │                               │
             stop_reason == "tool_use"?                    │
               │ no                 │ yes                  │
               ▼                    ▼                      │
         yield the answer     run each requested tool,     │
                              append the results ──────────┘

That's the whole idea of an "agent": a model in a loop with tools,
where the model (not our code) decides what to do next.

The loop never prints. It YIELDS events (text as Claude writes it, tool
started, tool finished, answer, error) and lets the caller decide how to show
them: the CLI prints them, the web server streams them to the browser.
"""

import time
from collections.abc import Iterator
from pathlib import Path

from data_agent import industries, llm, projects, semantic, tools, workspace
from data_agent.conversations import Conversation

# The system prompt holds what every request needs. How-tos needed only for
# some tasks (charts and maps) are guides the agent reads with read_guide;
# domain knowledge is in semantic/ (load_domain) and workflow methods in
# skills/ (read_skill). Keep it unchanged between requests: it is cached.
INSTRUCTIONS = """You are a data analyst with read-only access to Snowflake data, and to
clinical trials and biomedical papers you can search by meaning.

# Answering a question about data
1. If the question matches one of the data domains below, call load_domain first, once
   for each domain it needs, and use the domain's metrics, caveats and verified queries
   exactly as written. If no domain covers it, find the data with list_tables and
   describe_table.
2. Write Snowflake SQL and run it with run_sql. If a query fails, read the error and fix it.
3. For calculations SQL can't do easily, statistics or charts, save the data with
   run_sql(save_as=...) and analyze it with run_python.
4. To find clinical trials or research papers on a topic, load the clinical_trials or
   biomedical_literature domain, then search with search_clinical_trials or search_pubmed
   as the domain describes.
5. Answer only from the results of your queries, searches, code and files. Never invent
   numbers. Cite papers by title and citation, and trials by NCT id.

# Schedules
To run a workflow again on its own (daily, weekly, monthly, quarterly), use
manage_schedule.

# Charts and maps
Make a chart when the user asks for one or when a trend is easier to see than read.
Before your first chart or map in a chat, call read_guide("visualization") and follow it.

# Files
- The user's uploads are in uploads/ (read-only). Short PDFs are also attached to the
  message: read them directly. Open a long PDF a few pages at a time with
  read_document(pages=...).
- Load CSV and Excel files in run_python with pd.read_csv / pd.read_excel, and look at
  the columns before analyzing.
- Save files for the user in outputs/. Write reports as markdown; the user can open them
  in a side pane.
- To change an existing document, use edit_document; to change a CSV or Excel file,
  edit_sheet. Your changes go to the user for review: say in a sentence what you changed.

# Showing progress
- For a task that will take more than about 2 tool calls, call plan_steps in the same
  response as your first real tool call: 3 to 7 short steps in the user's business terms,
  the last one being the written answer. The first step is about the question itself
  (e.g. 'Find the largest Florida banks'), never about loading definitions, models or
  guides. If the project instructions give a numbered playbook, base the steps on it,
  condensed into short labels.
- Give every later tool call the `step` it belongs to, so the user sees steps get checked
  off. If the work changes, call plan_steps again with the new list.
- For a quick question, skip the plan and leave out `step`.

# The final answer
Keep it short: lead with the answer, then mention the table(s) you used. The chat shows
the files you saved in outputs/ (their final versions) under your answer, so don't list
their paths; refer to them in words if needed ("the map below")."""

SKILLS = """# Skills
Skills are prebuilt analyses with tested steps. When a request matches one of
them (the user need not name it), call read_skill first and follow its steps, basing
plan_steps on them. When the project instructions already hold the same playbook (the
chat was started from that skill), call read_skill only if the playbook says to: some
skills keep their method and SQL in a reference that only read_skill gives."""

# The indexes are short (one line per skill, per domain); the full skill or
# model loads on demand, with read_skill or load_domain.
SYSTEM_PROMPT = (
    f"{INSTRUCTIONS}\n\n{SKILLS}\n\n{industries.skill_index(industries.cached())}"
    f"\n\n# Data domains\n{semantic.domain_index()}"
)

# A project's file list goes into every request: keep it bounded.
MAX_LISTED_FILES = 50


def system_prompt(conversation: Conversation) -> str:
    """The system prompt for this chat: the usual one, plus its project, if any.

    Built again for every request, so files saved a moment ago (even by this
    turn) are already listed.
    """
    project = projects.get(conversation.project_id) if conversation.project_id else None
    sections = [SYSTEM_PROMPT]
    industry = industry_section(conversation.industry or (project.industry if project else None))
    if industry:
        sections.append(industry)
    if project is not None:
        sections.append(project_section(project, conversation.id))
    return "\n\n".join(sections)


def industry_section(industry_id: str | None) -> str | None:
    """One line saying which industry the user works in, or None."""
    industry = industries.find(industries.cached(), industry_id) if industry_id else None
    if industry is None:
        return None
    return (
        f"# Industry: {industry['name']}\n"
        f"The user works in {industry['name']} ({industry['description']}). Prefer the data "
        "and framing relevant to it; any data can still be used when asked."
    )


def project_section(project: projects.Project, conversation_id: str) -> str:
    lines = [
        f"# Project: {project.name}",
        "This chat is part of a project. Its files are shared by every chat in the project.",
    ]
    if project.instructions.strip():
        lines += ["", "The user's instructions for this project:", project.instructions.strip()]

    # Two groups, because they mean different things: the user's own source
    # documents, and results made earlier (by you, or saved by the user).
    files = projects.list_files(project.id)
    uploads = [f for f in files if f["kind"] == "upload"]
    artifacts = [f for f in files if f["kind"] == "artifact"]
    lines += ["", "Project files (read-only, in project/)."]
    lines += ["", "Uploaded by the user (source documents):"]
    lines += file_lines(uploads, conversation_id)
    lines += ["", "Artifacts generated in this project's chats (earlier results):"]
    lines += file_lines(artifacts, conversation_id)
    lines.append("")

    lines += [
        "Open project PDFs, images and text files with read_document('project/<name>'), "
        "only when the question needs them. Load CSV and Excel files with pandas in "
        "run_python, e.g. pd.read_csv('project/<name>'). When the user asks to save or keep "
        "a result, use save_to_project; mention a saved file's project/ path in your answer.",
    ]
    return "\n".join(lines)


def file_lines(files: list[dict], conversation_id: str) -> list[str]:
    """One line per file, newest first, at most MAX_LISTED_FILES."""
    lines = []
    for file in files[:MAX_LISTED_FILES]:
        if file["kind"] == "upload":
            origin = "uploaded"
        elif file["source_conversation"] == conversation_id:
            origin = "saved from this chat"
        else:
            origin = "saved from another chat"
        day = time.strftime("%Y-%m-%d", time.localtime(file["created"]))
        line = f"- project/{file['name']} ({origin}, {readable_size(file['size'])}, {day})"
        lines.append(f"{line}: {file['description']}" if file["description"] else line)
    if not files:
        lines.append("(none yet)")
    elif len(files) > MAX_LISTED_FILES:
        lines.append(f"... and {len(files) - MAX_LISTED_FILES} older files")
    return lines


def readable_size(size: int) -> str:
    return f"{size / 1_000_000:.1f} MB" if size >= 1_000_000 else f"{max(size // 1000, 1)} KB"


# Safety net: never loop forever if the model keeps calling tools.
# Exploring a database and then making a chart can take ~13 rounds.
MAX_STEPS = 20

# Sent with the last tool results when the steps run out, so Claude answers
# from what it has instead of the turn ending with no answer.
STEP_LIMIT_NOTE = (
    "You have reached the step limit for this question: no more tool calls. "
    "Answer now from the results you have. Say clearly what is finished, which "
    "files you saved, and what is not done."
)


def run_turn(
    conversation: Conversation,
    question: str,
    files: list[str] | None = None,
    document: str | None = None,
) -> Iterator[dict]:
    """Answer one question, yielding events as the work happens.

    `files`: names of files in uploads/ that the user attached to this question.
    `document`: the path of the document open in the side pane, if any
    (e.g. outputs/report.md), so "this document" means something.

    Events are plain dicts, so any interface can show them:
      {"type": "text_delta", "text"}   a piece of Claude's text, as it is written
      {"type": "tool_start", "id", "name", "input"}
      {"type": "tool_end",   "id", "name", "ok", "output", "artifacts"}
      {"type": "answer",     "text"}   the complete final answer (already streamed
                                       as text_deltas, except the fallback stop message)
      {"type": "error",      "message"}

    If anything fails part-way, the whole turn is removed from the history,
    so it never ends with a tool request that has no result (the API would
    reject the next call).
    """
    history = conversation.history
    start = len(history)
    try:
        if document:
            question = (
                f"[I have {document} open in the side pane: 'this document', 'this file' "
                f"or 'the sheet' means it.]\n\n{question}"
            )
        content = user_content(conversation.workspace, question, files or [])
        history.append({"role": "user", "content": content})
        yield from agent_loop(conversation)
    except GeneratorExit:
        # The caller stopped listening (e.g. the browser disconnected).
        del history[start:]
        raise
    except Exception as e:
        # Usually an API error (network, rate limit, overloaded).
        del history[start:]
        yield {"type": "error", "message": f"{type(e).__name__}: {e}"}


def user_content(work: Path, question: str, files: list[str]) -> str | list[dict]:
    """The question, plus the files the user attached to it.

    Claude gets every file's path, so its code can open it. A PDF of up to
    tools.MAX_PDF_PAGES pages is also sent whole as a "document" block: Claude
    reads PDFs natively (text, tables and pictures of the pages), which beats
    extracting the text ourselves. A longer one is only listed with its page
    count, and Claude opens the pages it needs with read_document.
    """
    if not files:
        return question
    blocks = []
    lines = []
    for name in files:
        path = workspace.safe_file(work / "uploads", name)
        if path is None:
            raise ValueError(f"Uploaded file not found: {name}")
        line = f"- uploads/{name}"
        if path.suffix.lower() == ".pdf":
            block, note = tools.pdf_block(path, f"uploads/{name}", None)
            if block:
                blocks.append(block)
            else:
                line += f" ({note})"
        lines.append(line)
    listing = "\n".join(lines)
    blocks.append({"type": "text", "text": f"Files I uploaded:\n{listing}\n\n{question}"})
    return blocks


def agent_loop(conversation: Conversation) -> Iterator[dict]:
    history = conversation.history
    for _ in range(MAX_STEPS):
        # Passes Claude's text on as it streams, then gets the full message.
        response = yield from llm.stream(
            history, system_prompt(conversation), tools.definitions_for(conversation)
        )
        # Stored as plain dicts, not SDK objects, so the history can be saved
        # as JSON. The API accepts them back exactly like the objects.
        content = [block.model_dump(exclude_none=True) for block in response.content]
        history.append({"role": "assistant", "content": content})

        if response.stop_reason != "tool_use":
            # Claude is done: it answered (or ran out of tokens, or declined).
            text = "".join(block.text for block in response.content if block.type == "text")
            yield {"type": "answer", "text": text}
            return

        # Claude asked for one or more tools. Run them all, and send every
        # result back together in ONE user message.
        results = []
        for block in response.content:
            if block.type != "tool_use":
                continue
            yield {"type": "tool_start", "id": block.id, "name": block.name, "input": block.input}
            before = workspace.snapshot_outputs(conversation.workspace)
            result, summary = run_tool_call(block, conversation)
            yield {
                "type": "tool_end",
                "id": block.id,
                "name": block.name,
                "ok": not result["is_error"],
                "output": summary,
                "artifacts": workspace.changed_outputs(conversation.workspace, before),
            }
            results.append(result)
        history.append({"role": "user", "content": results})

    # Out of steps. The last message holds tool results; add a note to it and
    # ask once more with tools switched off, so the work done so far still
    # gets an answer (and Claude knows, in later turns, why it stopped).
    history[-1]["content"].append({"type": "text", "text": STEP_LIMIT_NOTE})
    response = yield from llm.stream(
        history,
        system_prompt(conversation),
        tools.definitions_for(conversation),
        tool_choice={"type": "none"},
    )
    text = "".join(block.text for block in response.content if block.type == "text")
    if not text:
        text = f"[stopped: reached the limit of {MAX_STEPS} steps]"
    history.append({"role": "assistant", "content": [{"type": "text", "text": text}]})
    yield {"type": "answer", "text": text}


def run_tool_call(block, conversation: Conversation) -> tuple[dict, str]:
    """Run one tool_use block. Returns the tool_result block for Claude, and a
    short text of the outcome for the user's screen."""
    try:
        output = tools.run(block.name, block.input, conversation)
        is_error = False
    except Exception as e:
        # Don't crash: tell Claude what went wrong so it can fix its request.
        output = f"Error: {e}"
        is_error = True
    if isinstance(output, list):
        # Content blocks (a PDF, an image) go to Claude as they are; the screen
        # only gets their text, not megabytes of base64.
        content = output
        summary = " ".join(b["text"] for b in output if b.get("type") == "text")
    else:
        content = summary = str(output)
    result = {
        "type": "tool_result",
        "tool_use_id": block.id,  # links this result to the request it answers
        "content": content,
        "is_error": is_error,
    }
    return result, summary
