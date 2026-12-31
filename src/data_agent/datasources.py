"""Data sources: business categories of the data (data_sources.yaml), which a
chat can turn off.

Each category groups semantic-model domains. When a chat turns categories off,
the tools check every table, domain and search service a call reads (Access),
and refuse those that only off categories cover. Workflow chats are never
restricted, nor are chats in a project a workflow made.
"""

import os
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import sqlglot
import yaml
from sqlglot import exp

from data_agent import projects, semantic, warehouse
from data_agent.conversations import Conversation

CATALOG_FILE = Path(__file__).resolve().parents[2] / "data_sources.yaml"

# Resolve unqualified table names; the defaults match .env.example's.
MAIN_DATABASE = os.environ.get("SNOWFLAKE_DATABASE", "SNOWFLAKE_PUBLIC_DATA_FREE").upper()
MAIN_SCHEMA = os.environ.get("SNOWFLAKE_SCHEMA", "PUBLIC_DATA_FREE").upper()
CLINICAL_DATABASE = os.environ.get("CLINICAL_SNOWFLAKE_DATABASE", "").upper()
CLINICAL_SCHEMA = os.environ.get("CLINICAL_SNOWFLAKE_SCHEMA", "").upper()

# Unlisted tables (and search services) in these databases belong to their domain.
DATABASE_DOMAINS = {
    "CLINICAL_TRIALS_RESEARCH_DATABASE": "clinical_trials",
    "PUBMED_BIOMEDICAL_RESEARCH_CORPUS": "biomedical_literature",
}
POINT_IN_TIME = "_PIT"

# Functions whose table arguments can't be checked.
UNCHECKABLE_FUNCTIONS = {"RESULT_SCAN", "IDENTIFIER"}
SEARCH_FUNCTION = "SEARCH_PREVIEW"

UNVERIFIABLE = (
    "Couldn't verify which tables this query reads, and some data sources are turned off "
    "for this chat. Write one plain SELECT with literal table names."
)


def load(path: Path = CATALOG_FILE, domains: set[str] | None = None) -> list[dict]:
    """The categories, in file order. Raises ValueError on an invalid file."""
    categories = yaml.safe_load(path.read_text())
    check(categories, set(semantic.domain_names()) if domains is None else domains)
    return categories


def check(categories: list[dict], domains: set[str]) -> None:
    ids = [category.get("id") for category in categories]
    if len(ids) != len(set(ids)):
        raise ValueError(f"duplicate data source id in {ids}")
    placed: dict[str, str] = {}
    tables: dict[str, str] = {}
    for category in categories:
        for key in ("id", "name", "icon"):
            if not category.get(key):
                raise ValueError(f"data source {category.get('id')} has no {key}")
        for domain in category.setdefault("domains", []):
            if domain not in domains:
                raise ValueError(f"data source {category['id']}: no semantic model {domain!r}")
            if domain in placed:
                raise ValueError(f"domain {domain} is in {placed[domain]} and {category['id']}")
            placed[domain] = category["id"]
        category["extra_tables"] = [t.upper() for t in category.get("extra_tables", [])]
        for table in category["extra_tables"]:
            if table.count(".") != 2:
                raise ValueError(f"data source {category['id']}: give {table} as DB.SCHEMA.TABLE")
            if table in tables:
                raise ValueError(f"table {table} is in both {tables[table]} and {category['id']}")
            tables[table] = category["id"]
    missing = domains - placed.keys()
    if missing:
        raise ValueError(f"semantic models in no data source: {', '.join(sorted(missing))}")


@cache
def catalog() -> list[dict]:
    return load()


def by_id() -> dict[str, dict]:
    return {category["id"]: category for category in catalog()}


def unavailable() -> set[str]:
    """Categories whose data is only in the clinical account, when it isn't set up."""
    if warehouse.configured("clinical"):
        return set()
    clinical = set(DATABASE_DOMAINS.values())
    return {c["id"] for c in catalog() if set(c["domains"]) <= clinical}


def check_industry(industry_id: str, source_ids: list) -> None:
    """An industry's `data_sources` must name known categories, once each."""
    known = by_id()
    for source_id in source_ids:
        if source_id not in known:
            raise ValueError(f"industry {industry_id}: no data source {source_id!r}")
    if len(source_ids) != len(set(source_ids)):
        raise ValueError(f"industry {industry_id}: a data source is listed twice")


@cache
def table_categories() -> dict[str, frozenset[str]]:
    """Fully qualified table name (upper case) -> the ids of the categories covering it."""
    category_of = {d: c["id"] for c in catalog() for d in c["domains"]}
    found: dict[str, set[str]] = {}
    for domain, model in semantic.load_models().items():
        for entity in model.get("entities") or []:
            if entity.get("table"):
                found.setdefault(entity["table"].upper(), set()).add(category_of[domain])
    for category in catalog():
        for table in category["extra_tables"]:
            found.setdefault(table, set()).add(category["id"])
    return {table: frozenset(ids) for table, ids in found.items()}


def categories_of(table: str) -> frozenset[str]:
    """The categories covering a fully qualified table; empty if none does."""
    table = table.upper()
    covered = table_categories()
    if table in covered:
        return covered[table]
    if table.endswith(POINT_IN_TIME) and table.removesuffix(POINT_IN_TIME) in covered:
        return covered[table.removesuffix(POINT_IN_TIME)]
    return database_categories(table.split(".")[0])


def database_categories(database: str) -> frozenset[str]:
    domain = DATABASE_DOMAINS.get(database.upper())
    if domain is None:
        return frozenset()
    return frozenset(c["id"] for c in catalog() if domain in c["domains"])


@dataclass(frozen=True)
class Access:
    """What a chat may read: everything except what only `off` categories cover."""

    off: frozenset[str]

    def names(self, ids) -> str:
        known = by_id()
        return ", ".join(known[i]["name"] for i in sorted(ids, key=list(known).index))

    def refusal(self, what: str, ids: frozenset[str]) -> str:
        return (
            f"{what} belongs to {self.names(ids)}, turned off for this chat. Don't work "
            "around it: tell the user this data is needed and that they can turn it on "
            "under Data sources below the message box."
        )

    def allows_categories(self, ids: frozenset[str]) -> bool:
        return bool(ids - self.off)

    def table_error(self, table: str) -> str | None:
        """Why a fully qualified table can't be read, or None."""
        if table.split(".")[1:2] == ["INFORMATION_SCHEMA"]:
            return None  # metadata only
        ids = categories_of(table)
        if not ids:
            return (
                f"{table} is not in any data source, and some data sources are turned off "
                "for this chat. Use the tables of the semantic models."
            )
        return None if self.allows_categories(ids) else self.refusal(table, ids)

    def visible(self, table: str) -> bool:
        return self.table_error(table) is None

    def check_table(self, table: str) -> None:
        error = self.table_error(table)
        if error:
            raise ValueError(error)

    def check_domain(self, domain: str) -> None:
        ids = frozenset(c["id"] for c in catalog() if domain in c["domains"])
        if ids and not self.allows_categories(ids):
            raise ValueError(self.refusal(f"The {domain} domain", ids))

    def check_service(self, service: str) -> None:
        ids = database_categories(service.split(".")[0])
        if not ids:
            raise ValueError(f"{service} is not in any data source.")
        if not self.allows_categories(ids):
            raise ValueError(self.refusal(service, ids))

    def check_sql(self, sql: str) -> None:
        """Refuse a query that reads a table, or calls a search service, that is
        off. Fails closed: a query whose tables can't be determined is refused."""
        try:
            statements = [s for s in sqlglot.parse(sql, read="snowflake") if s is not None]
        except sqlglot.errors.SqlglotError:
            raise ValueError(UNVERIFIABLE) from None
        if len(statements) != 1:
            raise ValueError(UNVERIFIABLE)
        statement = statements[0]
        if isinstance(statement, exp.Show):
            return  # names and metadata only
        if not isinstance(statement, (exp.Query, exp.Describe)):
            raise ValueError(UNVERIFIABLE)
        database, schema = default_location(sql)
        ctes = {cte.alias_or_name.upper() for cte in statement.find_all(exp.CTE)}

        for function in statement.find_all(exp.Func):
            name = function.name.upper() if isinstance(function, exp.Anonymous) else ""
            if name in UNCHECKABLE_FUNCTIONS or isinstance(function, exp.DynamicIdentifier):
                raise ValueError(UNVERIFIABLE)
            if name == SEARCH_FUNCTION:
                service = function.expressions[0] if function.expressions else None
                if not isinstance(service, exp.Literal) or not service.is_string:
                    raise ValueError(UNVERIFIABLE)
                self.check_service(service.this.upper())

        for table in statement.find_all(exp.Table):
            if not isinstance(table.this, exp.Identifier):
                raise ValueError(UNVERIFIABLE)  # a stage, IDENTIFIER(), a variable
            parts = [part.name.upper() for part in table.parts]
            if len(parts) == 1 and parts[0] in ctes:
                continue
            if len(parts) > 3:
                raise ValueError(UNVERIFIABLE)
            full = [database, schema][: 3 - len(parts)] + parts
            if not all(full):
                raise ValueError(UNVERIFIABLE)
            self.check_table(".".join(full))


def default_location(sql: str) -> tuple[str, str]:
    """The database and schema unqualified names resolve to, for the connection
    the query runs on."""
    if warehouse.connection_for(sql) == "clinical":
        return CLINICAL_DATABASE, CLINICAL_SCHEMA
    return MAIN_DATABASE, MAIN_SCHEMA


def access_for(conversation: Conversation | None) -> Access | None:
    """The chat's restrictions; None when nothing is restricted (a workflow chat,
    or every source on)."""
    if conversation is None or is_workflow(conversation):
        return None
    off = frozenset(conversation.disabled_sources) & by_id().keys()
    return Access(off) if off else None


def is_workflow(conversation: Conversation) -> bool:
    """A chat started by a prebuilt workflow (run by hand or on a schedule), or
    any chat in a project a workflow ran in."""
    if conversation.turns and conversation.turns[0].get("workflow"):
        return True
    project = projects.get(conversation.project_id) if conversation.project_id else None
    return bool(project and project.workflow)


def prompt_section(conversation: Conversation) -> str | None:
    """The system prompt's note on sources turned off, or None."""
    access = access_for(conversation)
    if access is None:
        return None
    domains = [d for c in catalog() if c["id"] in access.off for d in c["domains"]]
    return (
        f"# Data sources turned off\n"
        f"The user turned off these data sources for this chat: {access.names(access.off)} "
        f"(domains: {', '.join(domains)}). The tools refuse their tables, domains and searches. "
        "If the question needs them, say so and tell the user they can turn them on under "
        "Data sources below the message box."
    )
