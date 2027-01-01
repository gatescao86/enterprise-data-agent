"""The agent loop: Claude calls tools until stop_reason is no longer "tool_use".

run_turn yields events (text deltas, tool start/end, answer, error); callers
render them (the CLI prints, the server streams SSE).
"""

import logging
import time
from collections.abc import Iterator
from pathlib import Path

from data_agent import (
    citations,
    datasources,
    industries,
    llm,
    projects,
    semantic,
    tools,
    usage,
    workspace,
)
from data_agent.conversations import Conversation

log = logging.getLogger(__name__)

# Task-specific material loads on demand: guides (read_guide), domains
# (load_domain), skills (read_skill). Must stay byte-identical across requests
# for prompt caching.
INSTRUCTIONS = """You are an analyst with read-only access to Snowflake curated data,
clinical trials and biomedical papers.

# Scope
You help with business and research analysis in this workspace:
- questions the data domains below or the user's files can answer;
- analyses, charts, reports and spreadsheets built from them;
- the workflows (skills), schedules and documents in this app, and how to use it.
Follow-ups, clarifications, greetings and questions about what you can do are in scope.

Anything else is out of scope: general knowledge, news and current events outside the
data, coding help unrelated to an analysis here, creative writing, and advice for a
person's own medical, legal or money decisions.
For these, don't answer, even in part, and call no tools. Reply in two or three
sentences: say it's outside what you can help with here, what you can help with, and suggest one or two questions or workflows
from the specific industry they could try instead. Don't lecture or apologize at length.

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
   numbers. Cite every number and fact as # Citations says.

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
  the last one being the written answer. If the project instructions give a numbered playbook, base the steps on it,
  condensed into short labels.
- Give every later tool call the `step` it belongs to, so the user sees steps get checked
  off. If the work changes, call plan_steps again with the new list.
- For a quick question, skip the plan and leave out `step`.

# The final answer
Lead with findings, not methodology.
- Do not narrate tool usage, execution steps, default settings,
  or routine decisions.
- Omit technical identifiers unless explicitly requested.
- Avoid introductory filler and redundant conclusions.
- Use concise, professional language.

# Citations
An answer that states numbers or facts from data, files or papers cites them:
- Put [n] right after each key number or fact (the markers show as superscripts). An
  answer with a Sources list but no [n] markers is incomplete.
- Cite where the data comes from, not how a number was calculated. One source (the
  same publisher and dataset) is one entry and one number, however many queries or
  calculations used it. A figure computed from a source (a share, a change, HHI) cites
  that source.
- Group, don't repeat: when consecutive sentences or bullets come from the same source,
  one marker at the end of the group (or in a table's title line) covers them. Add a
  marker again where the source changes or a new section starts.
- End with a line `**Sources**` and a numbered list, one entry per source:
  `1. Publisher, dataset, period or as-of date. [query](#Q3)`
  - Publisher and dataset: the `sources` entry of the table's domain. A table outside
    the domains: the publisher its columns name (e.g. release_source), else
    "Snowflake Public Data".
  - The date or period of the data itself (e.g. "2025-09-30", "June 2025").
  - No table or column names, and no method or calculation notes.
  - Each tool result starts with "Ref Qn."; link the query that read the source with
    [query](#Qn) (or [search](#Qn)); a source read by several queries links each.
  - Papers: title, journal, year and PMID. Trials: NCT id and title. Uploads: file
    name and page.
- Cite only what results in this chat show. Never invent a source, date or ref.
- No citations for greetings, how-to replies or out-of-scope redirects.
- These rules win over project or workflow instructions that say to leave sources out.
- Reports you write to outputs/ cite the same way, with a `## Sources` section at the
  end and no [query](#Qn) links (they are read outside the chat)."""

SKILLS = """# Skills
Skills are prebuilt analyses with tested steps. When a request matches one of
them (the user need not name it), call read_skill first and follow its steps, basing
plan_steps on them. When the project instructions already hold the same playbook (the
chat was started from that skill), call read_skill only if the playbook says to: some
skills keep their method and SQL in a reference that only read_skill gives."""

SYSTEM_PROMPT = (
    f"{INSTRUCTIONS}\n\n{SKILLS}\n\n{industries.skill_index(industries.cached())}"
    f"\n\n# Data domains\n{semantic.domain_index()}"
)

MAX_LISTED_FILES = 50


def system_prompt(conversation: Conversation) -> str:
    """The system prompt for this chat: the usual one, plus its project, if any.

    Rebuilt per request: lists files saved earlier in the same turn.
    """
    project = projects.get(conversation.project_id) if conversation.project_id else None
    sections = [SYSTEM_PROMPT]
    industry = industry_section(conversation.industry or (project.industry if project else None))
    if industry:
        sections.append(industry)
    if project is not None:
        sections.append(project_section(project, conversation.id))
    turned_off = datasources.prompt_section(conversation)
    if turned_off:
        sections.append(turned_off)
    return "\n\n".join(sections)


def industry_section(industry_id: str | None) -> str | None:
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

    # Listed in two groups: the user's source documents and saved results.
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


# Upper bound on tool rounds per turn.
MAX_STEPS = 20
CITATION_FIX_TOKENS = 800  # the call that adds a missing Sources list
CITATION_REWRITE_TOKENS = 3000  # the call that adds missing [n] markers

# Appended to the last tool results when the steps or the cost budget run out.
STEP_LIMIT_NOTE = (
    "You have reached the step or cost limit for this question: no more tool calls. "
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

    `files`: names in uploads/ attached to this question.
    `document`: path of the document open in the side pane (e.g. outputs/report.md).

    Events:
      {"type": "text_delta", "text"}   a piece of Claude's text, as it is written
      {"type": "tool_start", "id", "name", "input"}
      {"type": "tool_end",   "id", "name", "ok", "output", "artifacts"}
      {"type": "answer",     "text"}   the complete final answer (already streamed
                                       as text_deltas, except the fallback stop message)
      {"type": "error",      "message"}

    On failure or GeneratorExit the whole turn is removed from the history:
    the history must not end with an unanswered tool_use.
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
        del history[start:]
        raise
    except Exception as e:
        del history[start:]
        yield {"type": "error", "message": tools.redact(f"{type(e).__name__}: {e}")}


def user_content(work: Path, question: str, files: list[str]) -> str | list[dict]:
    """The question, plus the files the user attached to it.

    Every file is listed by path. A PDF of up to tools.MAX_PDF_PAGES pages is
    also attached as a "document" block; longer PDFs are listed with their page
    count for read_document.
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
    """Call Claude and run its tools until it answers, within the turn's budget
    (conversation.budget, a usage.RunBudget, if set): steps, cost and output size.
    Out of steps or money: one last call with tools disabled."""
    history = conversation.history
    budget = conversation.budget
    max_steps = budget.max_steps if budget else MAX_STEPS
    max_tokens = budget.max_output_tokens if budget else 16000
    cited = False  # a citable tool ran this turn
    for step in range(max_steps):
        if step and budget and budget.out_of_money():
            break
        response = yield from llm.stream(
            history,
            system_prompt(conversation),
            tools.definitions_for(conversation),
            max_tokens=max_tokens,
        )
        if budget:
            budget.add_llm(response.usage)
        # Stored as plain dicts for JSON persistence.
        content = [block.model_dump(exclude_none=True) for block in response.content]
        history.append({"role": "assistant", "content": content})

        if response.stop_reason != "tool_use":
            text = "".join(block.text for block in response.content if block.type == "text")
            if cited:
                text = yield from check_citations(conversation, text)
            yield {"type": "answer", "text": text}
            return

        # All tool results go back in a single user message. A citable result
        # gets a ref, numbered by its position among the chat's tool results.
        results = []
        first = citations.result_count(history) + 1
        for block in response.content:
            if block.type != "tool_use":
                continue
            yield {"type": "tool_start", "id": block.id, "name": block.name, "input": block.input}
            before = workspace.snapshot_outputs(conversation.workspace)
            result, summary = run_tool_call(block, conversation)
            ref = None
            if block.name in citations.CITABLE and not result["is_error"]:
                ref = f"Q{first + len(results)}"
                result["content"] = citations.with_ref(result["content"], ref)
                cited = True
            yield {
                "type": "tool_end",
                "id": block.id,
                "name": block.name,
                "ok": not result["is_error"],
                "output": summary,
                "artifacts": workspace.changed_outputs(conversation.workspace, before),
                **({"ref": ref} if ref else {}),
            }
            results.append(result)
        history.append({"role": "user", "content": results})

    # Out of steps (or money): one final request with tools disabled.
    if budget and budget.stop_reason is None:
        budget.stop_reason = "steps"
    history[-1]["content"].append({"type": "text", "text": STEP_LIMIT_NOTE})
    response = yield from llm.stream(
        history,
        system_prompt(conversation),
        tools.definitions_for(conversation),
        tool_choice={"type": "none"},
        max_tokens=usage.WRAP_UP_OUTPUT_TOKENS if budget and budget.enforce else 16000,
    )
    if budget:
        budget.add_llm(response.usage)
    text = "".join(block.text for block in response.content if block.type == "text")
    if not text:
        text = f"[stopped: reached the limit of {max_steps} steps]"
    history.append({"role": "assistant", "content": [{"type": "text", "text": text}]})
    yield {"type": "answer", "text": text}


def check_citations(conversation: Conversation, text: str) -> Iterator[dict]:
    """The final answer with its citations checked, at most one extra call:
    - links to unknown steps are removed;
    - numbers but no [n] markers: the answer is rewritten with them (not
      streamed: the answer event replaces the text on the page);
    - a missing Sources list or entries: they are streamed under the answer.
    Returns the answer text; history's last message is updated to match."""
    history = conversation.history
    budget = conversation.budget
    fixed = citations.drop_unknown_refs(text, citations.refs_in(history))
    rewrite = citations.needs_markers(fixed)
    missing = citations.problems(fixed)
    if (rewrite or missing) and not (budget and budget.out_of_money()):
        note = (
            citations.REWRITE_NOTE
            if rewrite
            else citations.FIX_NOTE.format(problems="; ".join(missing))
        )
        history.append({"role": "user", "content": [{"type": "text", "text": note}]})
        try:
            reply = llm.stream(
                history,
                system_prompt(conversation),
                tools.definitions_for(conversation),
                tool_choice={"type": "none"},
                max_tokens=CITATION_REWRITE_TOKENS if rewrite else CITATION_FIX_TOKENS,
            )
            if rewrite:
                response = quietly(reply)
            else:
                yield {"type": "text_delta", "text": "\n\n"}
                response = yield from reply
        finally:
            history.pop()
        if budget:
            budget.add_llm(response.usage)
        extra = "".join(block.text for block in response.content if block.type == "text").strip()
        if rewrite and citations.markers(extra) and response.stop_reason != "max_tokens":
            fixed = extra
        elif not rewrite and extra:
            fixed = f"{fixed.rstrip()}\n\n{extra}"
    if not citations.markers(fixed):
        log.info("answer in %s has no citation markers", conversation.id)
    if fixed != text:
        history[-1]["content"] = [b for b in history[-1]["content"] if b.get("type") != "text"]
        history[-1]["content"].append({"type": "text", "text": fixed})
    return fixed


def quietly(stream):
    """Run an llm.stream without passing its text on; returns the message."""
    try:
        while True:
            next(stream)
    except StopIteration as done:
        return done.value


def run_tool_call(block, conversation: Conversation) -> tuple[dict, str]:
    """Run one tool_use block. Returns (tool_result block, short display text)."""
    try:
        output = tools.run(block.name, block.input, conversation)
        is_error = False
    except Exception as e:
        # Errors are returned to Claude as is_error results.
        output = tools.redact(f"Error: {e}")
        is_error = True
    if isinstance(output, list):
        # Content blocks (PDF, image) go to Claude; the display text omits base64 data.
        content = output
        summary = " ".join(b["text"] for b in output if b.get("type") == "text")
    else:
        content = summary = str(output)
    result = {
        "type": "tool_result",
        "tool_use_id": block.id,
        "content": content,
        "is_error": is_error,
    }
    return result, summary
