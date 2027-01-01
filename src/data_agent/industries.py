"""Industries (industries.yaml) and their prebuilt workflows, the skills.

Each workflow is a skill in a folder of its own, under its industry's folder:

    skills/<industry id>/<skill name>/SKILL.md

A SKILL.md is YAML frontmatter (name, description, title, order, data,
deliverables, inputs, project_name, prompt, summary, how_it_works, optional
schedule_hint such as {frequency: quarterly, day: 15, time: "08:00"}) followed
by the playbook. `description` is for the agent's skill index; `summary` and
`how_it_works` ({method, steps, limitations}) are shown on the page. An input
may have options, a default, advanced: true, a pick list (list: bank, picked
from lookups.py), multiple: true (up to MAX_PICKS values joined by " | "), and
depends_on: another input whose value filters the list (a county by its state).

Starting a workflow creates a project whose instructions are the filled
playbook. In any chat, the agent can load a skill with read_skill.

project_name, prompt and playbook are templates: {name} is replaced by the
input with that name.

An optional reference.md (not a template) is appended by read_skill. Other
files are for the skill's code; the sandbox mounts skills/ read-only at /skills.
"""

import string
from functools import cache
from pathlib import Path

import yaml

from data_agent import datasources, lookups, projects, schedules

INDUSTRIES_FILE = Path(__file__).resolve().parents[2] / "industries.yaml"
SKILLS_DIR = Path(__file__).resolve().parents[2] / "skills"
TEMPLATES = ("project_name", "prompt", "playbook")
MAX_INPUT_LENGTH = 100
MAX_PICK_LENGTH = 200  # a value from a pick list, which carries ids
MAX_PICKS = 5
PICK_SEPARATOR = " | "
INPUT_TYPES = ("text", "file")  # file: uploaded to the project by the page; the value is its name
NOT_GIVEN = "(not given)"
DEFAULT_SCHEDULE_HINT = {"frequency": "weekly", "weekday": 0, "time": "09:00"}
MAX_PLAYBOOK_LENGTH = 3000  # the project instructions limit

# Appended to every workflow's playbook.
WORKFLOW_RULES = (
    "Your final chat answer is short: 3-5 bullets, one sentence each (under 25 words), "
    "each a key finding with its number. Add nothing else, except one short clause on a "
    "choice you made if needed (e.g. which bank or group). No intro paragraph, no "
    "definitions, thresholds, methodology, data-quality notes or caveats: those go in the "
    "report. End each bullet with its [n] citation marker and finish with the Sources list "
    "(see # Citations). Don't list the deliverables: the page shows them above your answer. "
    "If an input is ambiguous or you need the user to choose, ask in the chat and stop "
    "until they answer."
)


def load(path: Path = INDUSTRIES_FILE, skills_dir: Path = SKILLS_DIR) -> list[dict]:
    """The industries, each with its skills as `workflows`, in their `order`.
    Raises ValueError on an invalid file."""
    industries = yaml.safe_load(path.read_text())
    ids = {industry["id"] for industry in industries}
    for folder in sorted(p for p in skills_dir.glob("*") if p.is_dir()):
        if folder.name not in ids:
            raise ValueError(f"skills/{folder.name}/ is not an industry in industries.yaml")
    for industry in industries:
        if "workflows" in industry:
            raise ValueError(f"industry {industry['id']}: workflows are skills now, in skills/")
        files = sorted((skills_dir / industry["id"]).glob("*/SKILL.md"))
        skills = [read_skill_file(file) for file in files]
        industry["workflows"] = sorted(skills, key=lambda skill: (skill["order"], skill["id"]))
    check(industries)
    return industries


def read_skill_file(file: Path) -> dict:
    """A SKILL.md as a workflow: its frontmatter, `id` (its name) and `playbook`."""
    where = f"{file.parent.parent.name}/{file.parent.name}"
    text = file.read_text()
    # "---\n<frontmatter>\n---\n<playbook>"
    parts = text.split("\n---\n", 1)
    if not text.startswith("---\n") or len(parts) != 2:
        raise ValueError(f"skill {where}: SKILL.md must start with --- frontmatter ---")
    skill = yaml.safe_load(parts[0].removeprefix("---\n")) or {}
    if skill.get("name") != file.parent.name:
        raise ValueError(f"skill {where}: name must be the folder's name, {file.parent.name}")
    if not isinstance(skill.get("order"), int):
        raise ValueError(f"skill {where}: order must be a number")
    reference = file.parent / "reference.md"
    return {
        **skill,
        "id": skill["name"],
        "playbook": parts[1].strip(),
        "reference": reference.read_text().strip() if reference.exists() else "",
    }


def check(industries: list[dict]) -> None:
    ids = [industry["id"] for industry in industries]
    if len(ids) != len(set(ids)):
        raise ValueError(f"duplicate industry id in {ids}")
    for industry in industries:
        for key in ("name", "description", "icon"):
            if not industry.get(key):
                raise ValueError(f"industry {industry['id']} has no {key}")
        industry.setdefault("tagline", industry["description"])
        sources = industry.setdefault("data_sources", [])
        if not isinstance(sources, list):
            raise ValueError(f"industry {industry['id']} data_sources must be a list of ids")
        datasources.check_industry(industry["id"], sources)
        suggestions = industry.setdefault("suggestions", [])
        if not isinstance(suggestions, list) or not all(
            isinstance(s, str) and s.strip() for s in suggestions
        ):
            raise ValueError(f"industry {industry['id']} suggestions must be a list of questions")
        workflows = industry.setdefault("workflows", [])
        for workflow in workflows:
            where = f"{industry['id']}/{workflow['id']}"
            for key in ("title", "description", "summary", *TEMPLATES):
                if not workflow.get(key):
                    raise ValueError(f"workflow {where} has no {key}")
            check_how_it_works(where, workflow.get("how_it_works"))
            if len(workflow["playbook"]) > MAX_PLAYBOOK_LENGTH:
                raise ValueError(f"workflow {where} playbook is over {MAX_PLAYBOOK_LENGTH} chars")
            declared = {item["name"] for item in workflow.setdefault("inputs", [])}
            for item in workflow["inputs"]:
                check_input(where, item)
                if "depends_on" in item and item["depends_on"] not in declared - {item["name"]}:
                    raise ValueError(
                        f"workflow {where} input {item['name']} depends on an unknown input"
                    )
            deliverables = workflow.setdefault("deliverables", [])
            if not isinstance(deliverables, list) or not all(
                isinstance(d, str) for d in deliverables
            ):
                raise ValueError(f"workflow {where} deliverables must be a list of names")
            hint = workflow.setdefault("schedule_hint", DEFAULT_SCHEDULE_HINT)
            try:
                hint = schedules.check(timezone="UTC", **hint)
            except (ValueError, TypeError) as error:
                raise ValueError(f"workflow {where} schedule_hint: {error}") from None
            workflow["schedule_hint"] = {k: v for k, v in hint.items() if k != "timezone"}
            for key in TEMPLATES:
                used = {name for _, name, _, _ in string.Formatter().parse(workflow[key]) if name}
                if used - declared:
                    raise ValueError(f"workflow {where} {key} uses undeclared {used - declared}")
    # Skill names must be unique across industries (read_skill takes a name only).
    names = [w["id"] for industry in industries for w in industry["workflows"]]
    if len(names) != len(set(names)):
        raise ValueError(f"duplicate skill name in {names}")


def check_how_it_works(where: str, how: object) -> None:
    """The page's "How this workflow works": a method, steps and limitations."""
    if not isinstance(how, dict) or not isinstance(how.get("method"), str) or not how["method"]:
        raise ValueError(f"workflow {where} how_it_works needs a method")
    for key in ("steps", "limitations"):
        items = how.get(key)
        if (
            not isinstance(items, list)
            or not items
            or not all(isinstance(i, str) and i for i in items)
        ):
            raise ValueError(f"workflow {where} how_it_works {key} must be a list of sentences")


def check_input(where: str, item: dict) -> None:
    """An input's optional settings. Options and a default are kept as text
    (YAML reads `12` as a number), matching what the form sends."""
    name = item["name"]
    if item.get("type", "text") not in INPUT_TYPES:
        raise ValueError(f"workflow {where} input {name} has an unknown type")
    if "options" in item:
        if not isinstance(item["options"], list) or not item["options"]:
            raise ValueError(f"workflow {where} input {name} options must be a list")
        item["options"] = [str(option) for option in item["options"]]
    if "default" in item:
        item["default"] = str(item["default"])
        if "options" in item and item["default"] not in item["options"]:
            raise ValueError(f"workflow {where} input {name} default is not one of its options")
    if not isinstance(item.get("advanced", False), bool):
        raise ValueError(f"workflow {where} input {name} advanced must be true or false")
    if "list" in item and item["list"] not in lookups.names():
        raise ValueError(f"workflow {where} input {name} has an unknown list")
    if not isinstance(item.get("multiple", False), bool):
        raise ValueError(f"workflow {where} input {name} multiple must be true or false")


def picks(value: str) -> list[str]:
    """The values of a multiple input."""
    return [part.strip() for part in value.split(PICK_SEPARATOR.strip()) if part.strip()]


def check_picks(workflow: dict, inputs: dict[str, str]) -> None:
    """Every pick-list input's value is in its list (each value, if multiple).
    Raises ValueError. Only for runs started from the page: scheduled runs keep
    the values they were saved with."""
    for item in workflow["inputs"]:
        value = str(inputs.get(item["name"], "")).strip()
        if not value and item.get("required"):
            raise ValueError(f"{item['label']} is required")
        if not value or ("list" not in item and not (item.get("options") and item.get("multiple"))):
            continue
        values = picks(value) if item.get("multiple") else [value]
        if len(values) > MAX_PICKS:
            raise ValueError(f"{item['label']}: pick at most {MAX_PICKS}")
        for one in values:
            if "list" not in item:
                if one not in item["options"]:
                    raise ValueError(f"{item['label']}: pick a value from the list")
                continue
            entry = lookups.find(item["list"], one)
            if entry is None:
                raise ValueError(f"{item['label']}: pick a value from the list")
            parent = str(inputs.get(item.get("depends_on", ""), "")).strip()
            if parent and entry.get("state", parent) != parent:
                raise ValueError(f"{item['label']}: pick one in {parent}")


def find(industries: list[dict], industry_id: str, workflow_id: str | None = None) -> dict | None:
    """The industry (or, given workflow_id, its workflow), or None."""
    industry = next((i for i in industries if i["id"] == industry_id), None)
    if industry is None or workflow_id is None:
        return industry
    return next((w for w in industry["workflows"] if w["id"] == workflow_id), None)


def fill(workflow: dict, inputs: dict[str, str]) -> dict[str, str]:
    """The workflow's templates with the inputs filled in.

    Raises ValueError if a required input is missing. Blank optional inputs
    become "(not given)".
    """
    values = {}
    for item in workflow["inputs"]:
        limit = MAX_PICK_LENGTH if "list" in item else MAX_INPUT_LENGTH
        if item.get("multiple"):
            limit = (limit + len(PICK_SEPARATOR)) * MAX_PICKS
        value = " ".join(str(inputs.get(item["name"], "")).split())[:limit]
        if not value and item.get("required"):
            raise ValueError(f"{item['label']} is required")
        values[item["name"]] = value or NOT_GIVEN
    filled = {key: workflow[key].format_map(values).strip() for key in TEMPLATES}
    filled["playbook"] += "\n\n" + WORKFLOW_RULES
    return filled


def start(
    industry_id: str,
    workflow_id: str,
    inputs: dict[str, str],
    project_id: str | None = None,
    owner_id: str = "local",
) -> tuple[dict, dict[str, str], "projects.Project"]:
    """Get a workflow run ready: (the workflow, its filled templates, its project).

    Makes a project whose instructions are the filled playbook, or, given
    project_id (a rerun, a scheduled run), refills that project's instructions.
    `owner_id`: the new project's owner (callers check a given project's owner).

    LookupError: no such workflow or project. ValueError: a required input is
    missing, or the project belongs to another industry.
    """
    workflow = find(cached(), industry_id, workflow_id)
    if workflow is None:
        raise LookupError("No such workflow.")
    filled = fill(workflow, inputs)
    if project_id is None:
        project = projects.create(
            filled["project_name"][:80],
            industry=industry_id,
            instructions=filled["playbook"],
            workflow=workflow_id,
            owner_id=owner_id,
        )
        return workflow, filled, project
    project = projects.get(project_id)
    if project is None:
        raise LookupError("No such project.")
    if project.industry != industry_id:
        raise ValueError("That project belongs to another industry.")
    projects.update(project.id, instructions=filled["playbook"])
    if project.workflow is None:
        projects.set_workflow(project.id, workflow_id)
    return workflow, filled, project


def mark_workflow_projects() -> None:
    """Record which skill made each project made before projects recorded it:
    one whose instructions start with the skill's playbook (up to its first input)."""
    for project in projects.list_all():
        if project.workflow is not None:
            continue
        for industry in cached():
            for skill in industry["workflows"]:
                prefix = skill["playbook"].split("{")[0].strip()
                if len(prefix) >= 20 and project.instructions.startswith(prefix):
                    projects.set_workflow(project.id, skill["id"])


def find_skill(industries: list[dict], name: str) -> tuple[dict, dict] | None:
    """(industry, skill) for a skill's name, or None."""
    for industry in industries:
        for skill in industry["workflows"]:
            if skill["id"] == name:
                return industry, skill
    return None


def skill_index(industries: list[dict]) -> str:
    """One line per skill, for the system prompt."""
    return "\n".join(
        f"- {skill['id']} ({industry['name']}): {skill['description']}"
        for industry in industries
        for skill in industry["workflows"]
    )


def skill_text(industry: dict, skill: dict) -> str:
    """A skill as read_skill returns it: the unfilled playbook with its inputs described."""
    inputs = ", ".join(
        f"{{{item['name']}}} = {item['label']}{'' if item.get('required') else ' (optional)'}"
        for item in skill["inputs"]
    )
    return (
        f"# Skill: {skill['title']} ({industry['name']})\n{skill['description']}\n\n"
        f"Inputs: {inputs}.\n"
        "In the steps, each {name} stands for that input: take it from the user's request. "
        f'An optional input the user did not give counts as "{NOT_GIVEN}". If a required '
        "one is missing, ask for it before starting.\n\n"
        # {{ and }} are literal braces in templates.
        + skill["playbook"].replace("{{", "{").replace("}}", "}")
        + (f"\n\n# Reference\n\n{skill['reference']}" if skill.get("reference") else "")
    )


@cache
def cached() -> list[dict]:
    """The industries and skills, loaded at import."""
    return load()
