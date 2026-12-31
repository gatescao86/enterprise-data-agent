"""The agent's tools: host-side functions, their definitions, and dispatch.

A function's return value is sent to Claude: text, or a list of content
blocks (PDF, image).
"""

import base64
import io
import os
import re
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pypdf

from data_agent import (
    analysis,
    config,
    conversations,
    datasources,
    documents,
    industries,
    projects,
    schedules,
    semantic,
    sheets,
    usage,
    users,
    warehouse,
    workspace,
)
from data_agent.conversations import Conversation
from data_agent.datasources import Access

# ---- 1. The functions ---------------------------------------------------------


def load_domain(name: str, access: Access | None = None) -> str:
    # Returns the whole YAML file, comments included.
    if access:
        access.check_domain(name)
    return semantic.domain_text(name)


def read_skill(name: str) -> str:
    """A skill's steps (skills/<industry>/<name>/SKILL.md), with its inputs explained."""
    found = industries.find_skill(industries.cached(), name)
    if found is None:
        raise ValueError(f"No skill named {name!r}.")
    return industries.skill_text(*found)


# Guides: guides/<name>.md, read on demand.
GUIDES_DIR = Path(__file__).resolve().parents[2] / "guides"
GUIDES = sorted(p.stem for p in GUIDES_DIR.glob("*.md"))


def read_guide(name: str) -> str:
    if name not in GUIDES:
        raise ValueError(f"No guide named {name!r}. Guides: {', '.join(GUIDES)}")
    return (GUIDES_DIR / f"{name}.md").read_text()


def list_tables(access: Access | None = None) -> str:
    # Names only, to limit tokens.
    names = [row[0] for row in warehouse.list_tables()["rows"]]
    if access:
        location = f"{datasources.MAIN_DATABASE}.{datasources.MAIN_SCHEMA}."
        names = [name for name in names if access.visible(location + name.upper())]
    return "\n".join(names)


def describe_table(table_name: str, access: Access | None = None) -> str:
    if access:
        # The same resolution as SQL: a bare name is in the main schema.
        access.check_sql(f"DESCRIBE TABLE {table_name}")
    result = warehouse.describe_table(table_name)
    if not result["rows"]:
        raise ValueError(f"No table named {table_name}. Use list_tables to see valid names.")
    return format_result(result)


# ---- Cortex Search: trials and papers found by meaning ------------------------

TRIALS_SERVICE = "CLINICAL_TRIALS_RESEARCH_DATABASE.CT.CLINICAL_TRIALS_SEARCH_SERVICE"
PUBMED_SERVICE = "PUBMED_BIOMEDICAL_RESEARCH_CORPUS.OA_COMM.PUBMED_CKE"
SEARCH_MAX_RESULTS = 20
EXCERPT_CHARS = 400
TRIAL_STATUSES = [
    "RECRUITING",
    "NOT_YET_RECRUITING",
    "ACTIVE_NOT_RECRUITING",
    "ENROLLING_BY_INVITATION",
    "COMPLETED",
    "TERMINATED",
    "SUSPENDED",
    "WITHDRAWN",
    "UNKNOWN",
]


def excerpt(text: str) -> str:
    text = " ".join(str(text or "").split())
    return text[:EXCERPT_CHARS] + ("…" if len(text) > EXCERPT_CHARS else "")


def best_per_key(rows: list[dict], key: str, limit: int) -> list[dict]:
    """Keep the best-ranked chunk per trial or paper (results are best first)."""
    kept = {}
    for row in rows:
        kept.setdefault(row.get(key), row)
    return list(kept.values())[:limit]


def search_clinical_trials(
    query: str, trial_status: list[str] | None = None, limit: int = 10, access: Access | None = None
) -> str:
    if access:
        access.check_service(TRIALS_SERVICE)
    limit = max(1, min(limit, SEARCH_MAX_RESULTS))
    statuses = trial_status or []
    filters = {"@or": [{"@eq": {"OVERALL_STATUS": s}} for s in statuses]} if statuses else None
    columns = [
        "NCT_ID",
        "BRIEF_TITLE",
        "OVERALL_STATUS",
        "PHASES",
        "LEAD_SPONSOR",
        "STUDY_URL",
        "CLINICALTRIALS_SEARCH_CHUNKS",
    ]
    rows = warehouse.search(TRIALS_SERVICE, query, columns, limit * 3, filters)
    trials = best_per_key(rows, "NCT_ID", limit)
    if not trials:
        return "No matching trials."
    lines = [f"{len(trials)} trials, best match first:"]
    for t in trials:
        lines.append(
            f"- {t.get('NCT_ID')} | {t.get('BRIEF_TITLE')} | {t.get('OVERALL_STATUS')} | "
            f"phases {t.get('PHASES') or 'n/a'} | {t.get('LEAD_SPONSOR')} | {t.get('STUDY_URL')}\n"
            f"  match: {excerpt(t.get('CLINICALTRIALS_SEARCH_CHUNKS'))}"
        )
    return "\n".join(lines)


def search_pubmed(query: str, limit: int = 10, access: Access | None = None) -> str:
    if access:
        access.check_service(PUBMED_SERVICE)
    limit = max(1, min(limit, SEARCH_MAX_RESULTS))
    columns = ["PMID", "TITLE", "CITATION", "ARTICLE_URL", "CHUNK", "IS_RETRACTED"]
    rows = warehouse.search(PUBMED_SERVICE, query, columns, limit * 3)
    # Retractions are filtered here; the search can't filter them.
    rows = [r for r in rows if str(r.get("IS_RETRACTED")).lower() != "true"]
    papers = best_per_key(rows, "PMID", limit)
    if not papers:
        return "No matching papers."
    lines = [f"{len(papers)} papers (retracted ones left out), best match first:"]
    for p in papers:
        lines.append(
            f"- {p.get('TITLE')} | {p.get('CITATION')} | PMID {p.get('PMID')} | "
            f"{p.get('ARTICLE_URL')}\n  match: {excerpt(p.get('CHUNK'))}"
        )
    return "\n".join(lines)


# Allowed statement types: a second layer behind the read-only AGENT_RO role.
ALLOWED_FIRST_WORDS = {"SELECT", "WITH", "SHOW", "DESCRIBE", "DESC"}

# Limits on a query result returned to Claude.
SQL_MAX_ROWS = 100
SQL_MAX_CHARS = 30_000

# Rows saved to a file by run_sql(save_as=...).
DATASET_MAX_ROWS = 50_000


def check_read_only(sql: str) -> None:
    first_word = sql.strip().split(maxsplit=1)[0].upper() if sql.strip() else ""
    if first_word not in ALLOWED_FIRST_WORDS:
        raise ValueError(f"Only read-only queries are allowed, not {first_word or 'empty SQL'}.")
    if ACCOUNT_INFO.search(sql):
        raise ValueError(
            "This query asks about the server's Snowflake account, which isn't available. "
            "Query the data tables instead."
        )


# Who and where the server's Snowflake connection is: not the model's business.
# CURRENT_DATE and CURRENT_TIMESTAMP stay allowed.
ACCOUNT_INFO = re.compile(
    r"\bCURRENT_(?:ACCOUNT\w*|USER|ROLE|AVAILABLE_ROLES|SECONDARY_ROLES|ORGANIZATION\w*"
    r"|REGION|SESSION|IP_ADDRESS|CLIENT|WAREHOUSE)\b"
    r"|\bSYSTEM\$"
    r"|^\s*SHOW\s+(?!(?:TERSE\s+)?(?:TABLES|VIEWS|COLUMNS|SCHEMAS|DATABASES|OBJECTS)\b)",
    re.IGNORECASE,
)


def redact(text: str) -> str:
    """Error text without the server's Snowflake host, account or user, an API key
    or a request id: sent to the model and shown on the page."""
    text = re.sub(r"[\w.-]+\.snowflakecomputing\.com", "[Snowflake host]", text)
    text = re.sub(r"sk-ant-[\w-]+", "[key]", text)
    text = re.sub(r"\breq_\w+", "[request id]", text)
    for name in ("SNOWFLAKE_ACCOUNT", "SNOWFLAKE_USER"):
        for prefix in ("", "CLINICAL_"):
            value = os.environ.get(prefix + name, "")
            if len(value) >= 3:
                text = re.sub(re.escape(value), "[redacted]", text, flags=re.IGNORECASE)
    return text


def run_sql(
    sql: str, save_as: str | None = None, work: Path | None = None, access: Access | None = None
) -> str:
    check_read_only(sql)
    if access:
        access.check_sql(sql)
    if save_as is None:
        return format_result(warehouse.query(sql, max_rows=SQL_MAX_ROWS))

    if work is None:
        raise ValueError("save_as needs a workspace.")
    workspace.dataset_path(work, save_as)  # validated before running the query
    result = warehouse.query(sql, max_rows=DATASET_MAX_ROWS)
    if result["truncated"]:
        raise ValueError(
            f"The query returned more than {DATASET_MAX_ROWS} rows. "
            "Aggregate or filter in SQL first."
        )
    return workspace.save_dataset(work, save_as, result)


def run_python(code: str, conversation: Conversation) -> str:
    project = projects.files_folder(conversation.project_id) if conversation.project_id else None
    return analysis.run_python(code, conversation.workspace, project)


# API limits for content blocks (before base64).
MAX_PDF_BYTES = 10_000_000
MAX_IMAGE_BYTES = 3_700_000
IMAGE_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}
TEXT_TYPES = {".md", ".txt", ".json", ".html", ".svg"}
TEXT_MAX_CHARS = 20_000

# PDFs over this many pages must be opened in page ranges (~1,500-3,000 tokens a page).
MAX_PDF_PAGES = 20


def document_folder(path: str, conversation: Conversation) -> tuple[Path, str]:
    """Split "project/memo.pdf" into (the folder on disk, "memo.pdf")."""
    top, _, rest = path.partition("/")
    if top == "project" and conversation.project_id:
        return projects.files_folder(conversation.project_id), rest
    if top in ("uploads", "outputs"):
        return conversation.workspace / top, rest
    places = "project/, uploads/ or outputs/" if conversation.project_id else "uploads/ or outputs/"
    raise ValueError(f"Give a path in {places}, e.g. uploads/report.pdf")


def read_document(
    path: str, conversation: Conversation, pages: str | None = None
) -> str | list[dict]:
    """Open a file for Claude: a PDF or image as a content block, a text file as text.

    `pages` ("3-7" or "4") opens only those pages of a PDF. A PDF longer than
    MAX_PDF_PAGES must be opened this way."""
    folder, name = document_folder(path, conversation)
    file = workspace.safe_file(folder, name)
    if file is None:
        raise ValueError(f"No file at {path}.")
    suffix = file.suffix.lower()
    if pages and suffix != ".pdf":
        raise ValueError("pages only works for PDFs.")

    if suffix == ".pdf":
        block, note = pdf_block(file, path, pages)
        return [block, {"type": "text", "text": note}] if block else note
    if suffix in IMAGE_TYPES:
        size = file.stat().st_size
        if size > MAX_IMAGE_BYTES:
            raise ValueError(f"{path} is too big to open ({size // 1_000_000} MB).")
        source = {
            "type": "base64",
            "media_type": IMAGE_TYPES[suffix],
            "data": b64(file.read_bytes()),
        }
        block = {"type": "image", "source": source}
        return [block, {"type": "text", "text": f"Opened {path} ({size // 1000} KB)."}]
    if suffix in TEXT_TYPES:
        text = file.read_text(errors="replace")
        cut = (
            f"\n[showing the first {TEXT_MAX_CHARS} characters]"
            if len(text) > TEXT_MAX_CHARS
            else ""
        )
        return text[:TEXT_MAX_CHARS] + cut
    if suffix in (".csv", ".xlsx", ".xls", ".parquet"):
        reader = {".csv": "read_csv", ".parquet": "read_parquet"}.get(suffix, "read_excel")
        return f"{path} is data: load it in run_python with pd.{reader}('{path}')."
    raise ValueError(f"Can't open {suffix} files.")


def pdf_block(file: Path, path: str, pages: str | None) -> tuple[dict | None, str]:
    """A PDF as a "document" block for Claude, and a note about what was opened.

    Without `pages`, a PDF over MAX_PDF_PAGES returns no block and a note with
    its page count."""
    try:
        reader = pypdf.PdfReader(file)
        total = len(reader.pages)
    except Exception as e:  # pypdf raises various exceptions for broken or encrypted files
        raise ValueError(f"Can't read {path} as a PDF: {e}") from None

    if not pages:
        if total > MAX_PDF_PAGES:
            return None, (
                f"{path} has {total} pages, too many to open at once. Open the pages you "
                f"need with read_document('{path}', pages='1-5'), at most {MAX_PDF_PAGES} "
                "at a time; the first pages usually hold the contents."
            )
        data = file.read_bytes()
        opened = f"all {total} pages" if total > 1 else "its 1 page"
    else:
        first, last = page_range(pages, total)
        writer = pypdf.PdfWriter()
        for number in range(first, last + 1):
            writer.add_page(reader.pages[number - 1])
        buffer = io.BytesIO()
        writer.write(buffer)
        data = buffer.getvalue()
        opened = f"pages {first}-{last} of {total}"

    if len(data) > MAX_PDF_BYTES:
        raise ValueError(
            f"{path} ({opened}) is too big to open ({len(data) // 1_000_000} MB). Open fewer pages."
        )
    source = {"type": "base64", "media_type": "application/pdf", "data": b64(data)}
    block = {"type": "document", "title": file.name, "source": source}
    return block, f"Opened {path}: {opened}."


def page_range(pages: str, total: int) -> tuple[int, int]:
    """ "3-7" -> (3, 7); "4" -> (4, 4). Pages count from 1."""
    first, _, last = pages.replace(" ", "").partition("-")
    try:
        first, last = int(first), int(last or first)
    except ValueError:
        raise ValueError(f"Give pages like '3-7' or '4', not {pages!r}.") from None
    if not 1 <= first <= last <= total:
        raise ValueError(f"The PDF has pages 1-{total}; {pages!r} is not in it.")
    if last - first + 1 > MAX_PDF_PAGES:
        raise ValueError(f"Open at most {MAX_PDF_PAGES} pages at a time.")
    return first, last


def b64(data: bytes) -> str:
    return base64.standard_b64encode(data).decode("ascii")


def edit_document(path: str, edits: list[dict], conversation: Conversation) -> str:
    """Propose changes to a document for review. The file is unchanged."""
    total = documents.propose(conversation, path, edits)
    return (
        f"Proposed {len(edits)} change(s) to {path} ({total} in all, waiting for review). "
        "The user will see them as tracked changes and accept or reject each one; the "
        "file stays as it was until then, so read_document still shows the old text."
    )


def edit_sheet(path: str, changes: list[dict], conversation: Conversation) -> str:
    """Propose changes to a CSV or Excel file, for the user to review."""
    described = sheets.propose(conversation, path, changes)
    listing = "\n".join(f"- {line}" for line in described[-len(changes) :][:50])
    return (
        f"Proposed {len(changes)} change(s) to {path} ({len(described)} in all, waiting for "
        f"review):\n{listing}\nThe file stays as it was until the user accepts them."
    )


def save_to_project(
    path: str, description: str, conversation: Conversation, name: str | None = None
) -> str:
    wanted = name or path.rsplit("/", 1)[-1]
    final = save_output(conversation, path, description, name)
    if final == wanted:
        return f"Saved to the project as project/{final}."
    return f"The name {wanted} was taken, so it was saved as project/{final}."


def save_output(
    conversation: Conversation,
    path: str,
    description: str,
    name: str | None = None,
    copied: list[str] | None = None,
) -> str:
    """Copy one of this chat's output files into its project; returns the name it got.

    `copied` gets every name saved (a chart's picture too)."""
    copied = [] if copied is None else copied
    if not conversation.project_id:
        raise ValueError("This chat is not in a project.")
    top, _, rest = path.partition("/")
    outputs = conversation.workspace / "outputs"
    source = workspace.safe_file(outputs, rest) if top == "outputs" else None
    if source is None:
        raise ValueError(f"No file at {path}. Save files from outputs/, e.g. outputs/chart.png")
    final = projects.save_artifact(
        conversation.project_id, source, name or source.name, description, conversation.id
    )
    copied.append(final)
    # A chart (x.vl.json) is copied with its picture (x.png) under the same name.
    if rest.endswith(".vl.json"):
        picture = workspace.safe_file(outputs, rest.removesuffix(".vl.json") + ".png")
        if picture:
            base, _ = projects.split_name(final)
            copied.append(
                projects.save_artifact(
                    conversation.project_id, picture, f"{base}.png", description, conversation.id
                )
            )
    return final


def format_result(result: dict) -> str:
    """Turn {"columns", "rows", "truncated"} into compact text for Claude.

    One line per row, values separated by " | ".
    """
    lines = [" | ".join(result["columns"])]
    size = len(lines[0])
    for row in result["rows"]:
        line = " | ".join("NULL" if v is None else str(v) for v in row)
        size += len(line) + 1
        if size > SQL_MAX_CHARS and len(lines) > 1:
            lines.append(f"(only the first {len(lines) - 1} rows are shown: the rest is too long)")
            return "\n".join(lines)
        lines.append(line if len(line) <= SQL_MAX_CHARS else line[:SQL_MAX_CHARS] + " …(cut)")
    if not result["rows"]:
        lines.append("(no rows)")
    if result["truncated"]:
        lines.append(f"(only the first {len(result['rows'])} rows are shown)")
    return "\n".join(lines)


def manage_schedule(
    action: str,
    conversation: Conversation,
    schedule_id: str | None = None,
    workflow: str | None = None,
    inputs: dict | None = None,
    frequency: str | None = None,
    time: str | None = None,
    weekday: int | None = None,
    day: int | None = None,
) -> str:
    """Create, change, pause, resume, delete or list scheduled workflow runs.

    Each run of a schedule is a new chat in its workflow's project. Scheduling
    the workflow this chat ran uses this chat's project and, unless others are
    given, its inputs; any other workflow gets a new project, like the Run button.
    """
    owner = conversation.owner_id
    if config.hosted() and not users.is_owner(owner):
        raise ValueError("Scheduling is not available in the demo.")

    def owned(schedule: schedules.Schedule) -> bool:
        project = projects.get(schedule.project_id)
        return bool(project and project.owner_id == owner)

    if action == "list":
        found = [s for s in schedules.list_all() if owned(s)]
        return "\n".join(schedule_line(s) for s in found) or "No scheduled workflows yet."

    if action == "create":
        if workflow is None or frequency is None or time is None:
            raise ValueError("create needs workflow, frequency and time.")
        skill = industries.find_skill(industries.cached(), workflow)
        if skill is None:
            raise ValueError(f"No workflow named {workflow!r}.")
        industry = skill[0]["id"]
        repeat = schedules.check(
            frequency, time, conversation.timezone or "UTC", weekday=weekday, day=day
        )
        # The workflow already ran in this chat's project: schedule it there.
        runs = (
            conversations.workflow_runs(conversation.project_id) if conversation.project_id else []
        )
        runs += [t["workflow"] for t in conversation.turns if t.get("workflow")]
        ran_here = [run for run in runs if run["id"] == workflow]
        project_id = conversation.project_id if ran_here else None
        existing = project_id and schedules.find_for(project_id, workflow)
        if existing:
            raise ValueError(
                f"This project already has this schedule: {schedule_line(existing)}. "
                "Change it with action 'update' and its schedule_id."
            )
        if inputs is None and ran_here:
            inputs = ran_here[-1]["inputs"]
        inputs = {k: str(v) for k, v in (inputs or {}).items()}
        _, _, project = industries.start(industry, workflow, inputs, project_id, owner)
        schedule = schedules.create(project.id, industry, workflow, inputs, repeat)
        return f"Scheduled: {schedule_line(schedule)}. The user manages it in the Scheduled tab."

    if schedule_id is None:
        raise ValueError(f"{action} needs schedule_id (action 'list' shows them).")
    schedule = schedules.get(schedule_id)
    if schedule is None or not owned(schedule):
        raise ValueError(f"No schedule {schedule_id!r} (action 'list' shows them).")
    if action == "delete":
        schedules.delete(schedule.id)
        return f"Deleted the schedule {schedule_line(schedule)}."
    if action in ("pause", "resume"):
        schedule = schedules.update(schedule.id, enabled=action == "resume")
        return f"{action.capitalize()}d: {schedule_line(schedule)}."
    if action == "update":
        repeat = schedules.change(
            schedule.repeat, frequency=frequency, time=time, weekday=weekday, day=day
        )
        if inputs is not None:
            inputs = {k: str(v) for k, v in inputs.items()}
            found = industries.find(industries.cached(), schedule.industry, schedule.workflow_id)
            industries.fill(found, inputs)
        schedule = schedules.update(schedule.id, repeat, inputs)
        return f"Updated: {schedule_line(schedule)}."
    raise ValueError(f"Unknown action {action!r}.")


def schedule_line(schedule: schedules.Schedule) -> str:
    """One schedule, for the agent: id, what, when, and how it last went."""
    found = industries.find(industries.cached(), schedule.industry, schedule.workflow_id)
    title = found["title"] if found else schedule.workflow_id
    given = [v for v in schedule.inputs.values() if str(v).strip()]
    zone = ZoneInfo(schedule.timezone)
    when = datetime.fromtimestamp(schedule.next_run, zone).strftime("%Y-%m-%d %H:%M")
    line = (
        f"{schedule.id}: {title}{' – ' + given[0] if given else ''}, "
        f"{schedules.describe(schedule.repeat)} ({schedule.timezone})"
    )
    line += f", next run {when}" if schedule.enabled else ", paused"
    if schedule.last_status:
        line += f", last run {schedule.last_status}"
    return line


# ---- 2. The definitions Claude sees ------------------------------------------

TOOL_DEFINITIONS = [
    {
        "name": "load_domain",
        "description": (
            "Load the curated semantic model for one data domain: its tables, joins, "
            "metrics with exact SQL, caveats and verified example queries. Call it before "
            "writing SQL for that domain, once per domain the question needs."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                # Enum of existing domains, fixed at import.
                "name": {"type": "string", "enum": semantic.domain_names()},
            },
            "required": ["name"],
        },
    },
    {
        "name": "read_skill",
        "description": (
            "Load a skill: a prebuilt analysis with tested steps (the queries to run, the "
            "charts to save, the shape of the answer), plus its reference (method, SQL, "
            "outputs) when it has one. Call it first when the user's request matches one of "
            "the skills listed in the system prompt, then follow its steps."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                # Fixed at import.
                "name": {
                    "type": "string",
                    "enum": [
                        w["id"] for industry in industries.cached() for w in industry["workflows"]
                    ],
                },
            },
            "required": ["name"],
        },
    },
    {
        "name": "read_guide",
        "description": (
            "Read a how-to guide. 'visualization': how to build, style, check and save "
            "charts and maps (Altair, save_chart, map shapes). Read it before your first "
            "chart or map in a chat."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"name": {"type": "string", "enum": GUIDES}},
            "required": ["name"],
        },
    },
    {
        "name": "list_tables",
        "description": (
            "List the names of all tables and views you can query in Snowflake. "
            "Use it only when no domain from load_domain covers the question."
        ),
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "describe_table",
        "description": (
            "Show the columns of one table or view: name, data type and comment. "
            "Always check a table's columns before writing SQL against it."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "table_name": {
                    "type": "string",
                    "description": (
                        "A name from list_tables, or a full name as the semantic models give "
                        "it, e.g. CLINICAL_TRIALS_RESEARCH_DATABASE.SHARE.STUDIES"
                    ),
                },
            },
            "required": ["table_name"],
        },
    },
    {
        "name": "run_sql",
        "description": (
            "Run one read-only Snowflake SQL query (SELECT or WITH). "
            f"Without save_as: at most {SQL_MAX_ROWS} rows come back as text, so aggregate, "
            "filter or use LIMIT. "
            f"With save_as: up to {DATASET_MAX_ROWS} rows are saved to the workspace as "
            "data/<save_as>.parquet for run_python, and only a summary comes back. "
            "If the query fails, the error message comes back; fix the SQL and try again."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "sql": {"type": "string", "description": "A single Snowflake SQL statement"},
                "save_as": {
                    "type": "string",
                    "description": "Optional dataset name: lowercase letters, digits, underscores",
                },
            },
            "required": ["sql"],
        },
    },
    {
        "name": "run_python",
        "description": (
            "Run Python code in an isolated sandbox for calculations, statistics and charts. The "
            "working folder is the session workspace: load datasets saved by run_sql with "
            "pd.read_parquet('data/<name>.parquet'), and save intermediate results to data/ so "
            "later calls can use them. Save files for the user (charts, CSVs, markdown reports) "
            "in outputs/. Each call is a fresh process: nothing in memory survives, only files. "
            "Import what you need (pandas, matplotlib, pyarrow, openpyxl, altair are installed; "
            "`from chartkit import save_chart` saves an interactive chart: "
            "read_guide('visualization') first). There is NO network: get data with "
            "run_sql(save_as=...) first. Uploaded files are in uploads/ and, in a project, its "
            "files in project/ (both read-only). Skills' files (e.g. Excel templates) are read-"
            "only in /skills; `ownershipkit` and `treasurykit` hold the rules of the fund-"
            "ownership-analysis and treasury-balance-sheet-benchmark skills. Use print() for "
            "anything you want to see."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "code": {"type": "string", "description": "Python code to run"},
            },
            "required": ["code"],
        },
    },
]

SEARCH_LIMIT = {"type": "integer", "description": f"1 to {SEARCH_MAX_RESULTS} (default 10)"}

SEARCH_TOOLS = [
    {
        "name": "search_clinical_trials",
        "description": (
            "Find clinical trials (ClinicalTrials.gov) by meaning: a drug, condition, "
            "mechanism, population or outcome in plain words, e.g. 'GLP-1 agonists for "
            "obesity in adolescents'. Returns the best-matching trials with NCT id, title, "
            "status, phases, lead sponsor, link and the matching text. For counts, "
            "breakdowns or exact filters (phase, dates, enrollment, sites), use run_sql on "
            "the clinical_trials domain instead; search first to learn the right terms."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "What to look for, in plain words"},
                # "status" is the legacy name in older chats.
                "trial_status": {
                    "type": "array",
                    "items": {"type": "string", "enum": TRIAL_STATUSES},
                    "description": "Optional: only trials with one of these statuses",
                },
                "limit": SEARCH_LIMIT,
            },
            "required": ["query"],
        },
    },
    {
        "name": "search_pubmed",
        "description": (
            "Find biomedical research papers (PubMed Central open-access articles) by "
            "meaning, e.g. 'semaglutide effect on lean muscle mass'. Returns the "
            "best-matching papers with title, citation, PMID, link and the matching "
            "passage; retracted papers are left out. Use it for evidence and findings; "
            "cite papers by title and citation. For counts of papers (by year, journal) "
            "or to read more of a paper you found, use run_sql on the "
            "biomedical_literature domain instead."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "What to look for, in plain words"},
                "limit": SEARCH_LIMIT,
            },
            "required": ["query"],
        },
    },
]

READ_DOCUMENT = {
    "name": "read_document",
    "description": (
        "Open a PDF, an image (png, jpg, webp) or a text file (md, txt, json, html, svg) "
        "so you can read it yourself: in project/ (the project's shared files), uploads/ "
        "(files attached in this chat) or outputs/ (files you made). Use it to read a "
        "document or look at a chart. A PDF of more than 20 pages opens a few pages at a "
        "time: give pages. For CSV and Excel, load them with pandas in run_python instead."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "e.g. project/Q2 memo.pdf"},
            "pages": {
                "type": "string",
                "description": "PDFs only: the pages to open, e.g. '3-7' or '4' (at most 20)",
            },
        },
        "required": ["path"],
    },
}

EDIT_DOCUMENT = {
    "name": "edit_document",
    "description": (
        "Change a markdown or text document (.md, .txt) in outputs/ or project/: replace "
        "exact passages with new text. Use it whenever the user asks to change, shorten, "
        "extend or fix a document, never run_python. The changes are proposed, not "
        "written: the user reviews them. Read the document first (read_document) and "
        "copy each old_text exactly, with enough words to appear only once. To add text, "
        "include the passage it goes after in old_text and repeat it in new_text. Keep "
        "edits targeted; don't rewrite parts the user didn't ask about."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "e.g. outputs/research_review.md"},
            "edits": {
                "type": "array",
                "minItems": 1,
                "items": {
                    "type": "object",
                    "properties": {
                        "old_text": {"type": "string", "description": "Exact text to replace"},
                        "new_text": {"type": "string", "description": "Its replacement"},
                    },
                    "required": ["old_text", "new_text"],
                },
            },
        },
        "required": ["path", "edits"],
    },
}

EDIT_SHEET = {
    "name": "edit_sheet",
    "description": (
        "Change a CSV or Excel (.xlsx) file in uploads/, outputs/ or project/: set cells, "
        "insert or delete rows and columns. Use it whenever the user asks to change, fix, "
        "fill in or extend a spreadsheet, never run_python. The changes are proposed, not "
        "written: the user reviews them. Look at the file first (pandas in run_python, or "
        "read_document for CSV) so you know which rows and columns hold what. Cells are "
        "named like a spreadsheet (B3: column B, row 3; row 1 is the header row of a CSV). "
        "Operations apply in order, so after inserting rows, later rows have moved down. To "
        "add a row at the end, set the cells of the first empty row. In Excel, a value "
        "starting with = is a formula; only the cells you set change, the rest (formulas, "
        "formatting, other sheets) stays."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "e.g. uploads/budget.xlsx"},
            "changes": {
                "type": "array",
                "minItems": 1,
                "maxItems": sheets.MAX_OPS,
                "items": {
                    "type": "object",
                    "properties": {
                        "op": {
                            "type": "string",
                            "enum": [
                                "set",
                                "insert_rows",
                                "delete_rows",
                                "insert_cols",
                                "delete_cols",
                            ],
                        },
                        "sheet": {
                            "type": "string",
                            "description": "Excel sheet name; leave out for the first one or a CSV",
                        },
                        "cell": {"type": "string", "description": "For set: e.g. B3"},
                        "value": {
                            "type": "string",
                            "description": "For set: the new value ('' empties it)",
                        },
                        "row": {
                            "type": "integer",
                            "description": "For rows: insert before / delete from this row",
                        },
                        "col": {"type": "string", "description": "For columns: e.g. C"},
                        "count": {
                            "type": "integer",
                            "description": "How many rows or columns (default 1)",
                        },
                    },
                    "required": ["op"],
                },
            },
        },
        "required": ["path", "changes"],
    },
}

SAVE_TO_PROJECT = {
    "name": "save_to_project",
    "description": (
        "Save one of your output files (outputs/...) to this chat's project, so later "
        "chats in the project can find and reuse it. Only when the user asks to save or "
        "keep something. For an interactive chart, save its .vl.json: its picture "
        "(.png) is saved with it. It never overwrites: a taken name gets a number, e.g. "
        "'chart (2).png'. Returns the name it was saved as."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "The file to save, e.g. outputs/chart.png"},
            "description": {
                "type": "string",
                "description": "One line saying what it shows, e.g. 'Branch deposits 2010-2026'",
            },
            "name": {
                "type": "string",
                "description": "Optional new file name, e.g. 'deposits by year.png'",
            },
        },
        "required": ["path", "description"],
    },
}


# Progress display: plan_steps lists the steps; later tool calls carry `step`,
# which run() removes before calling the tool.
STEP = {
    "type": "integer",
    "description": (
        "The number (1, 2, ...) of the plan_steps step this call belongs to. "
        "Leave it out if you didn't plan."
    ),
}

MANAGE_SCHEDULE = {
    "name": "manage_schedule",
    "description": (
        "Run a workflow (a skill) again on its own, on a schedule: create, update, pause, "
        "resume, delete or list schedules. Each run is a new chat in the workflow's project. To"
        " schedule the workflow run in this chat's project, give just workflow and the timing: "
        "its inputs are reused. A workflow already scheduled in the project is changed with "
        "update (list shows the ids), not created again. Times are in the user's time zone. If "
        "the user didn't say how often or when, ask before creating. Say the schedule in your "
        "answer; the user manages schedules in the Scheduled tab."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["create", "update", "pause", "resume", "delete", "list"],
            },
            "schedule_id": {"type": "string", "description": "For update, pause, resume, delete"},
            "workflow": {
                "type": "string",
                "enum": [
                    w["id"] for industry in industries.cached() for w in industry["workflows"]
                ],
                "description": "For create",
            },
            "inputs": {
                "type": "object",
                "additionalProperties": {"type": "string"},
                "description": "The workflow's inputs by name (read_skill lists them)",
            },
            "frequency": {"type": "string", "enum": list(schedules.FREQUENCIES)},
            "time": {"type": "string", "description": "HH:MM, 24-hour, e.g. 09:00"},
            "weekday": {"type": "integer", "description": "Weekly: 0 = Monday ... 6 = Sunday"},
            "day": {
                "type": "integer",
                "description": "Monthly, quarterly (Jan/Apr/Jul/Oct): day of the month, 1-31",
            },
        },
        "required": ["action"],
    },
}

PLAN_STEPS = {
    "name": "plan_steps",
    "description": (
        "Show the user the steps you will take, as a checklist that fills in as you work. "
        "Use it when a task will take more than about 2 tool calls; skip it for quick "
        "questions. Send it in the same response as your first real tool call. 3 to 7 "
        "steps, 2 to 6 words each, in the user's business terms: no table, tool, file, "
        "code, domain or model names (e.g. 'Scope the topic', 'Map the trial landscape', "
        "'Write the summary'). Reading definitions or data models is not a step of its "
        "own: start with the first step the user cares about. Make the last step the "
        "written answer. Call it again only if the work "
        "changes; the new list replaces the old one."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "steps": {
                "type": "array",
                "items": {"type": "string", "maxLength": 60},
                "minItems": 1,
                "maxItems": 7,
            },
        },
        "required": ["steps"],
    },
}


def plan_steps(steps: list[str]) -> str:
    return "Plan shown to the user."


def with_step(tool: dict) -> dict:
    schema = tool["input_schema"]
    if "step" in schema["properties"]:
        raise ValueError(f"{tool['name']} has its own 'step' input: rename it")
    return {
        **tool,
        "input_schema": {**schema, "properties": {**schema["properties"], "step": STEP}},
    }


def definitions_for(conversation: Conversation) -> list[dict]:
    """The tools offered in this chat: save_to_project only inside a project, the
    search tools only when the clinical account is set up, manage_schedule only
    to owners in the hosted demo."""
    project_tools = [SAVE_TO_PROJECT] if conversation.project_id else []
    search_tools = SEARCH_TOOLS if warehouse.configured("clinical") else []
    can_schedule = not config.hosted() or users.is_owner(conversation.owner_id)
    tools = (
        TOOL_DEFINITIONS
        + search_tools
        + [READ_DOCUMENT, EDIT_DOCUMENT, EDIT_SHEET]
        + ([MANAGE_SCHEDULE] if can_schedule else [])
        + project_tools
    )
    return [PLAN_STEPS] + [with_step(t) for t in tools]


# ---- 3. Look up and run a tool by name ---------------------------------------

FUNCTIONS = {
    "plan_steps": plan_steps,
    "load_domain": load_domain,
    "read_skill": read_skill,
    "read_guide": read_guide,
    "list_tables": list_tables,
    "describe_table": describe_table,
    "run_sql": run_sql,
    "run_python": run_python,
    "search_clinical_trials": search_clinical_trials,
    "search_pubmed": search_pubmed,
    "read_document": read_document,
    "edit_document": edit_document,
    "edit_sheet": edit_sheet,
    "save_to_project": save_to_project,
    "manage_schedule": manage_schedule,
}


# Tools that receive the workspace folder, the conversation or the chat's data access.
NEEDS_WORKSPACE = {"run_sql"}
NEEDS_ACCESS = {
    "load_domain",
    "list_tables",
    "describe_table",
    "run_sql",
    "search_clinical_trials",
    "search_pubmed",
}
NEEDS_CONVERSATION = {
    "run_python",
    "read_document",
    "edit_document",
    "edit_sheet",
    "save_to_project",
    "manage_schedule",
}


def run(name: str, tool_input: dict, conversation: Conversation):
    """Run the tool Claude asked for. tool_input becomes keyword arguments.

    `work`, `conversation` and `access` are supplied by the server. A
    tool_input key with one of those names raises TypeError (multiple values
    for the argument).
    """
    if name not in FUNCTIONS:
        raise ValueError(f"Unknown tool: {name}")
    # display-only fields
    tool_input = {k: v for k, v in tool_input.items() if k not in ("step", "status")}
    supplied = {}
    if name in NEEDS_WORKSPACE:
        supplied["work"] = conversation.workspace
    if name in NEEDS_CONVERSATION:
        supplied["conversation"] = conversation
    if name in NEEDS_ACCESS:
        supplied["access"] = datasources.access_for(conversation)
    budget = conversation.budget if conversation else None
    if budget is None:
        return FUNCTIONS[name](**tool_input, **supplied)
    if name in SNOWFLAKE_TOOLS:
        return with_sql_budget(budget, lambda: FUNCTIONS[name](**tool_input, **supplied))
    if name == "run_python":
        budget.check_sandbox()
        budget.add_sandbox()
    return FUNCTIONS[name](**tool_input, **supplied)


# Tools that query Snowflake: each call counts as a query against the run's budget.
SNOWFLAKE_TOOLS = {
    "list_tables",
    "describe_table",
    "run_sql",
    "search_clinical_trials",
    "search_pubmed",
}


def with_sql_budget(budget, call):
    """Run a Snowflake tool within the run's SQL budget: refused when it's used up,
    the statement timeout capped to the time left, the time it took recorded
    (also on failure). A stopped warehouse pauses new runs for the day."""
    budget.check_sql()
    token = warehouse.STATEMENT_TIMEOUT.set(budget.statement_timeout())
    start = time.monotonic()
    try:
        return call()
    except Exception as error:
        if warehouse.MONITOR_STOPPED.search(str(error)):
            usage.note_snowflake_suspended()
        raise
    finally:
        warehouse.STATEMENT_TIMEOUT.reset(token)
        budget.add_sql(time.monotonic() - start)
