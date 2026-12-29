"""Semantic models: one curated YAML file per data domain in semantic/.

The system prompt gets a one-line index per domain; load_domain returns a full file.
"""

from pathlib import Path

import yaml

SEMANTIC_DIR = Path(__file__).resolve().parents[2] / "semantic"


def load_models() -> dict[str, dict]:
    """Parse every semantic/*.yaml file, keyed by its `domain` field."""
    models = {}
    for path in sorted(SEMANTIC_DIR.glob("*.yaml")):
        model = yaml.safe_load(path.read_text())
        model["path"] = path
        models[model["domain"]] = model
    return models


def domain_names() -> list[str]:
    return list(load_models())


def domain_index() -> str:
    """One line per domain, for the system prompt."""
    lines = []
    for name, model in load_models().items():
        line = f"- {name}: {' '.join(model['description'].split())}"
        if model.get("synonyms"):
            line += f" (also called: {', '.join(model['synonyms'])})"
        lines.append(line)
    return "\n".join(lines)


def domain_text(name: str) -> str:
    """The full YAML file for one domain, comments included."""
    models = load_models()
    if name not in models:
        raise ValueError(f"No domain named {name!r}. Valid domains: {', '.join(models)}")
    return models[name]["path"].read_text()
