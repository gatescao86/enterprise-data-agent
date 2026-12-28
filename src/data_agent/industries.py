"""Industries (industries.yaml) and their prebuilt workflows, the skills.

Each workflow is a skill in a folder of its own, under its industry's folder:

    skills/<industry id>/<skill name>/SKILL.md

A SKILL.md is YAML frontmatter (name, description, title, order, data,
deliverables, inputs, project_name, prompt, summary, how_it_works, and
optionally schedule_hint: the
schedule offered after a run, e.g. {frequency: quarterly, day: 15, time: "08:00"})
and then the playbook: the steps to follow. `description` is for the agent
(which skill fits a request); `summary` (one sentence) and `how_it_works`
({method, steps, limitations}, in plain business language) are what the page
shows people about the workflow. An input may have options (a dropdown), a default, and
advanced: true (shown under Advanced settings).

A skill is used two ways:
- From its card on the workspace page: the user fills in a few inputs (a
  bank, a state), and starting it creates a project whose instructions are the
  playbook, plus the first question to ask in it.
- By the agent, in any chat: the system prompt lists every skill's name and
  description, and the read_skill tool loads one when a request matches.

project_name, prompt and playbook are templates: {name} is replaced by the
input with that name.

A skill folder may also hold a reference.md: details too long for the
playbook (which becomes a project's instructions, so it stays short), such as
methods and SQL. read_skill gives it to the agent after the playbook; it is
not a template. Other files (an Excel template, ...) are for the skill's code:
the sandbox sees skills/ read-only at /skills.
"""

import string
from functools import cache
from pathlib import Path

import yaml

from data_agent import projects, schedules

# src/data_agent/industries.py -> parents[2] is the repo root.
INDUSTRIES_FILE = Path(__file__).resolve().parents[2] / "industries.yaml"
SKILLS_DIR = Path(__file__).resolve().parents[2] / "skills"
TEMPLATES = ("project_name", "prompt", "playbook")
MAX_INPUT_LENGTH = 100
INPUT_TYPES = ("text", "file")  # file: the page uploads it to the project; the value is its name
NOT_GIVEN = "(not given)"
# A workflow's suggested schedule, unless its schedule_hint says otherwise.
DEFAULT_SCHEDULE_HINT = {"frequency": "weekly", "weekday": 0, "time": "09:00"}
MAX_PLAYBOOK_LENGTH = 3000  # project instructions can be edited up to 4,000 characters

# Added to every workflow's playbook (the project's instructions): how a run
# ends, the same for all of them. The page shows the files as the deliverables.
WORKFLOW_RULES = (
    "Your final chat answer is short: 3-5 bullets, one sentence each (under 25 words), "
    "each a key finding with its number. Add nothing else, except one short clause on a "
    "choice you made if needed (e.g. which bank or group). No intro paragraph, no "
    "definitions, thresholds, methodology, data-quality notes, caveats or sources: those "
    "go in the report. Don't list the deliverables: the page shows them above your answer. "
    "If an input is ambiguous or you need the user to choose, ask in the chat and stop "
    "until they answer."
)


def load(path: Path = INDUSTRIES_FILE, skills_dir: Path = SKILLS_DIR) -> list[dict]:
    """The industries, each with its skills as `workflows`, in their `order`.
    Checked here: a mistake in a file stops the server at startup."""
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
            deliverables = workflow.setdefault("deliverables", [])
            if not isinstance(deliverables, list) or not all(
                isinstance(d, str) for d in deliverables
            ):
                raise ValueError(f"workflow {where} deliverables must be a list of names")
            # How often to suggest running it again (the offer after a run).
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
    # The agent asks for a skill by name alone: names are unique across industries.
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
    (YAML reads `12` as a number), since that is what the form sends."""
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


def find(industries: list[dict], industry_id: str, workflow_id: str | None = None) -> dict | None:
    """The industry (or, given workflow_id, its workflow), or None."""
    industry = next((i for i in industries if i["id"] == industry_id), None)
    if industry is None or workflow_id is None:
        return industry
    return next((w for w in industry["workflows"] if w["id"] == workflow_id), None)


def fill(workflow: dict, inputs: dict[str, str]) -> dict[str, str]:
    """The workflow's templates with the inputs filled in.

    Raises ValueError if a required input is missing. Blank optional inputs
    become "(not given)": each playbook says what to do then.
    """
    values = {}
    for item in workflow["inputs"]:
        value = " ".join(str(inputs.get(item["name"], "")).split())[:MAX_INPUT_LENGTH]
        if not value and item.get("required"):
            raise ValueError(f"{item['label']} is required")
        values[item["name"]] = value or NOT_GIVEN
    filled = {key: workflow[key].format_map(values).strip() for key in TEMPLATES}
    filled["playbook"] += "\n\n" + WORKFLOW_RULES
    return filled


def start(
    industry_id: str, workflow_id: str, inputs: dict[str, str], project_id: str | None = None
) -> tuple[dict, dict[str, str], "projects.Project"]:
    """Get a workflow run ready: (the workflow, its filled templates, its project).

    Makes a project whose instructions are the filled playbook, or, given
    project_id (a rerun, a scheduled run), refills that project's instructions.
    Shared by the Run button, schedules and the agent's manage_schedule tool.

    LookupError: no such workflow or project. ValueError: a required input is
    missing, or the project belongs to another industry.
    """
    workflow = find(cached(), industry_id, workflow_id)
    if workflow is None:
        raise LookupError("No such workflow.")
    filled = fill(workflow, inputs)
    if project_id is None:
        project = projects.create(
            filled["project_name"][:80], industry=industry_id, instructions=filled["playbook"]
        )
        return workflow, filled, project
    project = projects.get(project_id)
    if project is None:
        raise LookupError("No such project.")
    if project.industry != industry_id:
        raise ValueError("That project belongs to another industry.")
    projects.update(project.id, instructions=filled["playbook"])
    return workflow, filled, project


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
    """A skill as the read_skill tool gives it to the agent: the playbook,
    with its inputs explained (outside a workflow they are not filled in)."""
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
        # A literal brace is written {{ or }} in a template: show it as one.
        + skill["playbook"].replace("{{", "{").replace("}}", "}")
        + (f"\n\n# Reference\n\n{skill['reference']}" if skill.get("reference") else "")
    )


@cache
def cached() -> list[dict]:
    """The industries and skills, read once (for the agent's prompt and tools)."""
    return load()
