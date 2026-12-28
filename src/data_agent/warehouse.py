"""Run SQL on Snowflake: read-only, on one of two connections.

  query(sql)            run a SELECT, return columns + up to MAX_ROWS rows
  list_tables()         what tables/views exist in our schema
  describe_table(name)  what columns a table has
  search(service, ...)  ask a Cortex Search service (semantic search over text)

Two Snowflake accounts, so two connections:
  main      the public data (SNOWFLAKE_* settings in .env)
  clinical  clinical trials and PubMed papers (CLINICAL_SNOWFLAKE_* settings)
A query goes to the clinical account when it names one of its databases.
Snowflake can't join tables across accounts, so one query can't use both.

Try it:  uv run python -m data_agent.warehouse
"""

import json
import os
import re

import snowflake.connector

from data_agent import config

# Never pull more than this many rows into Python. A query can match millions
# of rows; we only need enough to answer a question.
MAX_ROWS = 200

# The databases in the clinical account. Any other name means the main account.
CLINICAL_DATABASES = ("CLINICAL_TRIALS_RESEARCH_DATABASE", "PUBMED_BIOMEDICAL_RESEARCH_CORPUS")
# Each connection's settings in .env start with this.
PREFIXES = {"main": "", "clinical": "CLINICAL_"}


def connect(connection: str = "main"):
    """Open a new Snowflake connection using key-pair auth (no password)."""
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
            "QUERY_TAG": "data-agent",  # lets you find our queries in Snowflake's query history
            "STATEMENT_TIMEOUT_IN_SECONDS": 60,  # cancel any query that runs too long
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

    `params` fills %s placeholders in `sql` safely (never paste values into SQL
    strings yourself; that's how SQL injection happens). `connection`: "main"
    or "clinical"; by default it is worked out from the SQL (connection_for).
    """
    # A new connection per call: simple and nothing to clean up, at the cost
    # of about a second to log in each time.
    with connect(connection or connection_for(sql)) as conn, conn.cursor() as cur:
        cur.execute(sql, params)
        columns = [col[0] for col in cur.description]
        rows = cur.fetchmany(max_rows + 1)  # fetch one extra to detect "there's more"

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


# A plain identifier (letters, digits, _ and $): safe to put into SQL as a name.
IDENTIFIER = re.compile(r"^[A-Z0-9_$]+$")


def describe_table(table_name: str) -> dict:
    """Columns of a table or view: a bare name (in our schema) or DB.SCHEMA.NAME."""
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

    service: its full name, DB.SCHEMA.SERVICE. Cortex Search finds the text
    chunks closest in meaning to `text` (plus keyword matches), best first.
    SEARCH_PREVIEW runs it through plain SQL, so it needs nothing more than
    the connection we already have.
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
