"""Tests for industries.yaml, the skills (skills/<industry>/<name>/SKILL.md)
and filling in a workflow's templates."""

import pytest
import yaml

from data_agent import industries, tools


def skill_file(flow: dict, order: int) -> str:
    """A workflow dict as SKILL.md text: frontmatter, then the playbook."""
    front = {k: v for k, v in flow.items() if k not in ("id", "playbook")}
    front = {"name": flow["id"], **front, "order": order}
    return "---\n" + yaml.safe_dump(front, sort_keys=False) + "---\n\n" + flow["playbook"] + "\n"


def write(tmp_path, data) -> object:
    """Write industries.yaml and each industry's workflows as skill folders;
    returns the arguments for industries.load."""
    path = tmp_path / "industries.yaml"
    path.write_text(
        yaml.safe_dump([{k: v for k, v in i.items() if k != "workflows"} for i in data])
    )
    skills = tmp_path / "skills"
    skills.mkdir()
    for industry_data in data:
        for order, flow in enumerate(industry_data.get("workflows", []), start=1):
            folder = skills / industry_data["id"] / flow["id"]
            folder.mkdir(parents=True)
            (folder / "SKILL.md").write_text(skill_file(flow, order))
    return path, skills


def workflow(**changes) -> dict:
    base = {
        "id": "review",
        "title": "Review",
        "description": "Reviews a bank.",
        "summary": "Review a bank.",
        "how_it_works": {
            "method": "Reads data.",
            "steps": ["Find it."],
            "limitations": ["Annual."],
        },
        "inputs": [
            {"name": "bank", "label": "Bank", "required": True},
            {"name": "state", "label": "State"},
        ],
        "project_name": "Review – {bank}",
        "prompt": "Review {bank}. State: {state}.",
        "playbook": "1. Find {bank}.\n2. Scope: {state}. Literal {{braces}}.",
    }
    return base | changes


def industry(*workflows, id="banking") -> dict:
    return {
        "id": id,
        "name": "Banking",
        "icon": "bank",
        "description": "Banks.",
        "workflows": list(workflows),
    }


def test_the_real_file_loads():
    loaded = industries.load()
    ids = {i["id"] for i in loaded}
    assert ids == {"asset-wealth-management", "banking", "healthcare-life-sciences"}
    assert len(industries.find(loaded, "banking")["workflows"]) == 7
    treasury = industries.find(loaded, "banking", "treasury-balance-sheet-benchmark")
    assert "analyze_internal" in treasury["reference"]
    inputs = {item["name"]: item for item in treasury["inputs"]}
    assert inputs["balance_sheet"]["type"] == "file"
    assert inputs["quarters"]["default"] == "12" and inputs["quarters"]["advanced"]
    assert industries.find(loaded, "healthcare-life-sciences", "research-review")
    funds = industries.find(loaded, "asset-wealth-management", "fund-ownership-analysis")
    assert "asof_panel" in funds["reference"]  # the method and SQL ride along
    flows = [flow for industry in loaded for flow in industry["workflows"]]
    for flow in flows:  # every template fills in with sample values
        values = {item["name"]: "Sample" for item in flow["inputs"]}
        assert all(industries.fill(flow, values).values())


def test_fill_replaces_inputs_and_marks_blank_optional_ones(tmp_path):
    [loaded] = industries.load(*write(tmp_path, [industry(workflow())]))
    flow = industries.find([loaded], "banking", "review")

    filled = industries.fill(flow, {"bank": "  United   Community ", "state": ""})

    assert filled == {
        "project_name": "Review – United Community",
        "prompt": "Review United Community. State: (not given).",
        "playbook": "1. Find United Community.\n2. Scope: (not given). Literal {braces}.\n\n"
        + industries.WORKFLOW_RULES,  # every run ends the same way
    }


def test_fill_cuts_long_values_and_ignores_unknown_ones():
    filled = industries.fill(workflow(), {"bank": "x" * 500, "other": "{state}"})
    assert filled["prompt"] == f"Review {'x' * 100}. State: (not given)."


def test_a_missing_required_input_is_refused():
    with pytest.raises(ValueError, match="Bank is required"):
        industries.fill(workflow(), {"state": "GA"})


def test_a_value_is_not_read_as_a_template():
    filled = industries.fill(workflow(), {"bank": "{state}"})
    assert filled["prompt"] == "Review {state}. State: (not given)."


BAD_TYPE = [{"name": "bank", "label": "Bank", "type": "date"}, {"name": "state", "label": "State"}]


@pytest.mark.parametrize(
    "data, message",
    [
        ([industry(workflow(prompt="Review {lender}."))], "undeclared"),
        ([industry(workflow()), industry(workflow(), id="b")], "duplicate skill name"),
        ([industry(), industry()], "duplicate industry"),
        ([industry(workflow(playbook=""))], "no playbook"),
        ([industry(workflow(playbook="x" * 3001))], "over 3000"),
        ([industry() | {"icon": ""}], "no icon"),
        ([industry() | {"suggestions": "Top banks"}], "suggestions"),
        ([industry() | {"suggestions": ["ok", ""]}], "suggestions"),
        ([industry(workflow(inputs=BAD_TYPE))], "unknown type"),
        ([industry(workflow(summary=""))], "no summary"),
        ([industry(workflow(how_it_works=None))], "how_it_works needs a method"),
        ([industry(workflow(how_it_works={"method": "x", "steps": []}))], "steps must be a list"),
        (
            [industry(workflow(how_it_works={"method": "x", "steps": ["a"], "limitations": [1]}))],
            "limitations",
        ),
    ],
)
def test_a_bad_file_is_refused(tmp_path, data, message):
    with pytest.raises(ValueError, match=message):
        industries.load(*write(tmp_path, data))


def test_a_file_input_is_allowed(tmp_path):
    inputs = [{"name": "bank", "label": "Bank"}, {"name": "state", "label": "File", "type": "file"}]
    loaded = industries.load(*write(tmp_path, [industry(workflow(inputs=inputs))]))
    assert loaded[0]["workflows"][0]["inputs"][1]["type"] == "file"


def test_input_options_defaults_and_advanced_settings(tmp_path):
    inputs = [
        {"name": "bank", "label": "Bank", "required": True},
        {"name": "state", "label": "Quarters", "options": [8, 12], "default": 12, "advanced": True},
    ]
    flow = workflow(inputs=inputs, deliverables=["Report", "Workbook"])
    [loaded] = industries.load(*write(tmp_path, [industry(flow)]))
    item = loaded["workflows"][0]["inputs"][1]
    assert item["options"] == ["8", "12"] and item["default"] == "12"  # text, as the form sends
    assert loaded["workflows"][0]["deliverables"] == ["Report", "Workbook"]


@pytest.mark.parametrize(
    "item, message",
    [
        ({"options": ["8", "12"], "default": "20"}, "not one of its options"),
        ({"options": []}, "options must be a list"),
        ({"advanced": "yes"}, "advanced must be"),
    ],
)
def test_bad_input_settings_are_refused(tmp_path, item, message):
    inputs = [{"name": "bank", "label": "Bank"}, {"name": "state", "label": "State", **item}]
    with pytest.raises(ValueError, match=message):
        industries.load(*write(tmp_path, [industry(workflow(inputs=inputs))]))


def test_skills_come_in_their_order(tmp_path):
    path, skills = write(tmp_path, [industry(workflow(id="b"), workflow(id="a"))])
    assert [w["id"] for w in industries.load(path, skills)[0]["workflows"]] == ["b", "a"]


@pytest.mark.parametrize(
    "text, message",
    [
        ("No frontmatter at all.", "must start with"),
        ("---\nname: other\norder: 1\n---\nSteps.", "folder's name"),
        ("---\nname: review\norder: first\n---\nSteps.", "order must be a number"),
    ],
)
def test_a_bad_skill_file_is_refused(tmp_path, text, message):
    path, skills = write(tmp_path, [industry(workflow())])
    (skills / "banking" / "review" / "SKILL.md").write_text(text)
    with pytest.raises(ValueError, match=message):
        industries.load(path, skills)


def test_a_skills_folder_for_no_industry_is_refused(tmp_path):
    path, skills = write(tmp_path, [industry()])
    (skills / "retail").mkdir()
    with pytest.raises(ValueError, match="not an industry"):
        industries.load(path, skills)


def test_workflows_in_industries_yaml_are_refused(tmp_path):
    path, skills = write(tmp_path, [industry()])
    path.write_text(yaml.safe_dump([industry(workflow())]))
    with pytest.raises(ValueError, match="skills now"):
        industries.load(path, skills)


def test_the_agent_reads_a_skill_with_its_inputs_explained():
    text = tools.run("read_skill", {"name": "deposit-market-share"}, None)
    assert text.startswith("# Skill: Deposit market share (Banking)")
    assert "{state} = State, {county} = County (optional)" in text
    assert "1. The market is the county given ({county})" in text
    with pytest.raises(ValueError, match="No skill"):
        tools.read_skill("nope")


def test_a_skills_reference_file_is_read_after_the_playbook(tmp_path):
    path, skills = write(tmp_path, [industry(workflow())])
    (skills / "banking" / "review" / "reference.md").write_text("## Method\nUse {braces} as is.\n")
    [loaded] = industries.load(path, skills)
    flow = loaded["workflows"][0]
    assert flow["reference"] == "## Method\nUse {braces} as is."
    text = industries.skill_text(loaded, flow)
    assert text.index("2. Scope") < text.index("# Reference\n\n## Method\nUse {braces} as is.")
    # Not part of the playbook: the project instructions stay short.
    assert "Method" not in industries.fill(flow, {"bank": "X"})["playbook"]


def test_a_skill_without_reference_has_none(tmp_path):
    [loaded] = industries.load(*write(tmp_path, [industry(workflow())]))
    assert loaded["workflows"][0]["reference"] == ""
    assert "# Reference" not in industries.skill_text(loaded, loaded["workflows"][0])


def test_skill_text_shows_literal_braces_as_one():
    [loaded] = [industry(workflow())]
    text = industries.skill_text(loaded, workflow())
    assert "Literal {braces}." in text and "{{" not in text


def test_every_skill_is_in_the_system_prompt():
    from data_agent import agent

    for industry_data in industries.cached():
        for flow in industry_data["workflows"]:
            assert f"- {flow['id']} ({industry_data['name']}):" in agent.SYSTEM_PROMPT


def test_find():
    data = [industry(workflow())]
    assert industries.find(data, "banking")["name"] == "Banking"
    assert industries.find(data, "banking", "review")["title"] == "Review"
    assert industries.find(data, "banking", "nope") is None
    assert industries.find(data, "nope", "review") is None
