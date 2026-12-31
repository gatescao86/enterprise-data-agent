"""Read-only SQL on Snowflake, on one of two connections.

  query(sql)            run a SELECT, return columns + up to MAX_ROWS rows
  list_tables()         tables and views in the main schema
  describe_table(name)  a table's columns
  search(service, ...)  query a Cortex Search service

Connections (separate accounts; a query can't join across them):
  main      public data (SNOWFLAKE_* settings)
  clinical  clinical trials and PubMed (CLINICAL_SNOWFLAKE_* settings)
A query goes to clinical when it names one of its databases.

Run: uv run python -m data_agent.warehouse
"""

import json
import os
import re
from contextvars import ContextVar

import snowflake.connector

from data_agent import config

# Maximum rows fetched per query.
MAX_ROWS = 200
# Seconds one statement may run; tools.run lowers it to the run's SQL time left.
STATEMENT_TIMEOUT: ContextVar[int] = ContextVar("statement_timeout", default=60)
# Snowflake's message when a resource monitor has stopped the warehouse.
MONITOR_STOPPED = re.compile(r"resource monitor", re.IGNORECASE)

CLINICAL_DATABASES = ("CLINICAL_TRIALS_RESEARCH_DATABASE", "PUBMED_BIOMEDICAL_RESEARCH_CORPUS")
# Settings prefix per connection.
PREFIXES = {"main": "", "clinical": "CLINICAL_"}


def configured(connection: str) -> bool:
    """Whether the connection's account is set (the clinical one is optional)."""
    return bool(os.environ.get(PREFIXES[connection] + "SNOWFLAKE_ACCOUNT"))


def connect(connection: str = "main"):
    """Open a Snowflake connection with key-pair auth."""
    if connection == "clinical" and not configured("clinical"):
        raise RuntimeError(
            "Clinical trials and PubMed data are not set up on this server. "
            "Tell the user this data is unavailable here."
        )
    prefix = PREFIXES[connection] + "SNOWFLAKE_"
    return snowflake.connector.connect(
        account=config.get(prefix + "ACCOUNT"),
        user=config.get(prefix + "USER"),
        private_key_file=os.path.expanduser(config.get(prefix + "PRIVATE_KEY_PATH")),
        role=config.get(prefix + "ROLE"),
        warehouse=config.get(prefix + "WAREHOUSE"),
        database=config.get(prefix + "DATABASE"),
        schema=config.get(prefix + "SCHEMA"),
        session_parameters={
            "QUERY_TAG": "data-agent",
            "STATEMENT_TIMEOUT_IN_SECONDS": STATEMENT_TIMEOUT.get(),
        },
        enable_server_session_keep_alive_auto_detection=False,
    )


def connection_for(sql: str) -> str:
    """Which connection a query belongs on: "clinical" if it names a clinical database."""
    upper = sql.upper()
    clinical = any(re.search(rf"\b{name}\b", upper) for name in CLINICAL_DATABASES)
    if clinical and re.search(r"\bSNOWFLAKE_PUBLIC_DATA_FREE\b", upper):
        raise ValueError(
            "One query can't use both the clinical databases and the public data: they are "
            "in different Snowflake accounts. Query each separately and combine the results "
            "in run_python."
        )
    return "clinical" if clinical else "main"


def query(
    sql: str, params: tuple = (), max_rows: int = MAX_ROWS, connection: str | None = None
) -> dict:
    """Run one SQL statement and return {"columns", "rows", "truncated"}.

    `params` binds %s placeholders. `connection`: "main" or "clinical";
    defaults to connection_for(sql).
    """
    # One connection per call.
    with connect(connection or connection_for(sql)) as conn, conn.cursor() as cur:
        cur.execute(sql, params)
        columns = [col[0] for col in cur.description]
        rows = cur.fetchmany(max_rows + 1)  # one extra row detects truncation

    return {
        "columns": columns,
        "rows": rows[:max_rows],
        "truncated": len(rows) > max_rows,
    }


def list_tables() -> dict:
    return query(
        """
        SELECT table_name, table_type, comment
        FROM information_schema.tables
        WHERE table_schema = CURRENT_SCHEMA()
        ORDER BY table_name
        """,
        max_rows=1000,
    )


# Safe to interpolate as an identifier.
IDENTIFIER = re.compile(r"^[A-Z0-9_$]+$")


def describe_table(table_name: str) -> dict:
    """Columns of a table or view: a bare name (in the main schema) or DB.SCHEMA.NAME."""
    parts = [part.strip().strip('"').upper() for part in table_name.split(".")]
    if len(parts) not in (1, 3) or not all(IDENTIFIER.match(part) for part in parts):
        raise ValueError(f"Give a table name like TABLE or DATABASE.SCHEMA.TABLE, not {table_name}")
    if len(parts) == 1:
        where, params = "table_schema = CURRENT_SCHEMA() AND table_name = %s", (parts[0],)
        catalog = "information_schema"
    else:
        database, schema, name = parts
        where, params = "table_schema = %s AND table_name = %s", (schema, name)
        catalog = f"{database}.information_schema"  # checked by IDENTIFIER above
    return query(
        f"""
        SELECT column_name, data_type, comment
        FROM {catalog}.columns
        WHERE {where}
        ORDER BY ordinal_position
        """,
        params=params,
        max_rows=1000,
    )


def search(service: str, text: str, columns: list[str], limit: int, filters: dict | None = None):
    """Ask a Cortex Search service; returns its result rows (dicts of `columns`).

    service: DB.SCHEMA.SERVICE. Results are best first. Runs through
    SEARCH_PREVIEW on the existing connection.
    """
    request = {"query": text, "columns": columns, "limit": limit}
    if filters:
        request["filter"] = filters
    result = query(
        "SELECT SNOWFLAKE.CORTEX.SEARCH_PREVIEW(%s, %s)",
        params=(service, json.dumps(request)),
        max_rows=1,
        connection=connection_for(service),
    )
    return json.loads(result["rows"][0][0])["results"]


if __name__ == "__main__":
    tables = list_tables()
    print(f"{len(tables['rows'])} tables/views. First 10:")
    for name, kind, _ in tables["rows"][:10]:
        print(f"  {name} ({kind})")

    first = tables["rows"][0][0]
    print(f"\nColumns of {first}:")
    for column, data_type, _ in describe_table(first)["rows"]:
        print(f"  {column}: {data_type}")

    print("\nSample rows:")
    sample = query(f"SELECT * FROM {first} LIMIT 3")
    print(" ", sample["columns"])
    for row in sample["rows"]:
        print(" ", row)
