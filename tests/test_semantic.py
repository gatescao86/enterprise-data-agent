"""Tests for semantic models and the load_domain tool."""

import pytest

from data_agent import semantic, tools


@pytest.fixture
def fake_semantic_dir(tmp_path, monkeypatch):
    """Point SEMANTIC_DIR at a temp folder with two small domain files."""
    (tmp_path / "banks.yaml").write_text(
        "# a comment Claude should see\n"
        "domain: banks\n"
        "description: >\n  Bank branches\n  and deposits.\n"
        "synonyms: [deposits, branches]\n"
    )
    (tmp_path / "weather.yaml").write_text("domain: weather\ndescription: Daily weather.\n")
    monkeypatch.setattr(semantic, "SEMANTIC_DIR", tmp_path)
    return tmp_path


def test_index_has_one_line_per_domain(fake_semantic_dir):
    assert semantic.domain_index() == (
        "- banks: Bank branches and deposits. (also called: deposits, branches)\n"
        "- weather: Daily weather."
    )


def test_domain_text_is_the_raw_file(fake_semantic_dir):
    assert semantic.domain_text("banks").startswith("# a comment Claude should see\n")


def test_unknown_domain_lists_valid_names(fake_semantic_dir):
    with pytest.raises(ValueError, match="Valid domains: banks, weather"):
        tools.load_domain("sports")


def test_real_models_are_offered_as_a_tool():
    assert "deposits" in semantic.domain_names()
    definition = next(t for t in tools.TOOL_DEFINITIONS if t["name"] == "load_domain")
    assert definition["input_schema"]["properties"]["name"]["enum"] == semantic.domain_names()
