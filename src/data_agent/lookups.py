"""Pick lists for workflow inputs (banks, states, counties, tickers, lenders,
MeSH terms): a snapshot in data/lookups.json, searched in memory.

    uv run python -m data_agent.lookups refresh   # rebuild the snapshot from Snowflake

Each entry: value (the text the playbook gets, unambiguous), label, detail,
and for counties the state.
"""

import json
import re
import sys
from datetime import date
from pathlib import Path

from data_agent import warehouse

SNAPSHOT = Path(__file__).resolve().parents[2] / "data" / "lookups.json"
PUBLIC = "SNOWFLAKE_PUBLIC_DATA_FREE.PUBLIC_DATA_FREE"
CLINICAL = "CLINICAL_TRIALS_RESEARCH_DATABASE.SHARE"
MAX_LIMIT = 50


def money(usd) -> str:
    if not usd:
        return ""
    usd = float(usd)
    for size, unit in ((1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "K")):
        if usd >= size:
            return f"${usd / size:.1f}{unit}"
    return f"${usd:.0f}"


def count(n, word: str) -> str:
    n = int(n)
    return f"{n:,} {word}{'' if n == 1 else 's'}"


# Legal suffixes, dropped from the end of a name (repeatedly: "Co., Inc.").
SUFFIX = re.compile(
    r"[\s,&]*\b(?:national association|n\.\s?a\.?|n\s?a|l\.l\.c\.?|llc|inc\.?|incorporated"
    r"|corp\.?|corporation|co\.?|company|ltd\.?|limited|plc|l\.p\.?|lp|f\.s\.b\.?|fsb"
    r"|s\.s\.b\.?|ssb)\.?\s*$|\s*/[a-z]{2,4}/?\s*$",
    re.I,
)
SMALL_WORDS = set("of the and for in at on by de du la a".split())
# Kept in capitals when a name is converted from all caps (words without vowels are too).
ACRONYMS = set(
    "AIG BBVA BMO BNY BOK CIBC CTBC FNB HSBC IBM ICBC II III IV KKR LPL NBT NYSE REIT TIAA UBS UMB"
    " US USA USAA WSFS".split()
)
# Names whose usual spelling isn't title case.
BRANDS = {
    "Jpmorgan": "JPMorgan", "Blackrock": "BlackRock", "Paypal": "PayPal", "Ebay": "eBay",
    "Linkedin": "LinkedIn", "Fedex": "FedEx", "Exxonmobil": "ExxonMobil", "Youtube": "YouTube",
    "Loandepot": "loanDepot", "Com": "com", "Crosscountry": "CrossCountry", "Pennymac": "PennyMac",
}  # fmt: skip


def title_word(word: str, first: bool) -> str:
    letters = re.sub(r"[^A-Za-z]", "", word)
    if not letters or "&" in word:  # AT&T, S&P
        return word
    if letters in ACRONYMS or not re.search(r"[AEIOUY]", letters) or re.search(r"\d", word):
        return word
    if not first and letters.lower() in SMALL_WORDS:
        return word.lower()
    titled = re.sub(
        r"[A-Za-z]+",
        lambda m: BRANDS.get(m.group(0).capitalize(), m.group(0).capitalize()),
        word.lower(),
    )
    return re.sub(r"\bMc([a-z])", lambda m: "Mc" + m.group(1).upper(), titled)


def clean_name(name: str) -> str:
    """A display name: no legal suffix ("National Association", "LLC", "Inc."),
    no leading "The", and title case if it was all capitals."""
    cleaned = " ".join(name.split())
    while True:
        shorter = SUFFIX.sub("", cleaned).rstrip(" ,&")
        if shorter == cleaned or not shorter:
            break
        cleaned = shorter
    cleaned = re.sub(r"^the\s+", "", cleaned, flags=re.I) or cleaned
    words = cleaned.split()
    if cleaned.isupper():
        return " ".join(title_word(word, i == 0) for i, word in enumerate(words))
    # Mixed case is kept as written, except "Bank Of America" -> "Bank of America".
    return " ".join(w.lower() if i and w.lower() in SMALL_WORDS else w for i, w in enumerate(words))


# Each list: (connection, SQL, row -> entry). Rows come ranked.
def bank(row):
    name, city, state, rssd, cert, deposits = row
    name = clean_name(name)
    return {
        "value": f"{name} ({city}, {state}; RSSD {rssd}; FDIC cert {cert})",
        "label": name,
        "detail": " · ".join(
            p for p in (f"{city}, {state}", money(deposits) and f"{money(deposits)} deposits") if p
        ),
    }


def state(row):
    return {"value": row[0], "label": row[0], "detail": ""}


def county(row):
    name, state_name, geo_id = row
    return {
        "value": f"{name}, {state_name} ({geo_id})",
        "label": name,
        "detail": state_name,
        "state": state_name,
    }


def ticker(row):
    symbol, company, exchange = row
    company = clean_name(company or "")
    return {
        "value": f"{symbol} ({company})",
        "label": symbol,
        "detail": " · ".join(p for p in (company, exchange) if p),
    }


def lender(row):
    name, lei, loans = row
    name = clean_name(name)
    return {
        "value": f"{name} (LEI {lei})",
        "label": name,
        "detail": f"{count(loans, 'loan')} originated",
    }


def mesh(row):
    term, trials = row
    return {"value": term, "label": term, "detail": count(trials, "trial")}


QUERIES = {
    "bank": (
        "main",
        f"""SELECT e.name, e.city, e.state_abbreviation, e.id_rssd, e.fdic_cert, d.value
        FROM {PUBLIC}.FINANCIAL_INSTITUTION_ENTITIES e
        LEFT JOIN (
          SELECT id_rssd, value FROM {PUBLIC}.FINANCIAL_INSTITUTION_TIMESERIES
          WHERE variable = 'DEP'
          QUALIFY ROW_NUMBER() OVER (PARTITION BY id_rssd ORDER BY date DESC) = 1
        ) d ON d.id_rssd = e.id_rssd
        WHERE e.is_active
        ORDER BY d.value DESC NULLS LAST, e.name""",
        bank,
    ),
    "state": (
        "main",
        f"""SELECT geo_name FROM {PUBLIC}.GEOGRAPHY_INDEX
        WHERE level = 'State' AND REGEXP_LIKE(geo_id, 'geoId/[0-9]{{2}}')
          AND TO_NUMBER(SUBSTR(geo_id, 7)) <= 56
        ORDER BY geo_name""",
        state,
    ),
    "county": (
        "main",
        f"""SELECT c.geo_name, s.geo_name, c.geo_id
        FROM {PUBLIC}.GEOGRAPHY_INDEX c
        JOIN {PUBLIC}.GEOGRAPHY_INDEX s
          ON s.geo_id = LEFT(c.geo_id, 8) AND s.level = 'State'
        WHERE c.level = 'County' AND REGEXP_LIKE(c.geo_id, 'geoId/[0-9]{{5}}')
          AND TO_NUMBER(SUBSTR(c.geo_id, 7, 2)) <= 56
        ORDER BY s.geo_name, c.geo_name""",
        county,
    ),
    "ticker": (
        "main",
        f"""SELECT primary_ticker, company_name, primary_exchange_name
        FROM {PUBLIC}.COMPANY_INDEX
        WHERE primary_ticker IS NOT NULL
          AND REGEXP_LIKE(primary_exchange_name, '.*(NASDAQ|NEW YORK STOCK EXCHANGE|NYSE|CBOE).*')
          AND NOT REGEXP_LIKE(primary_exchange_name,
            '.*(STOCKHOLM|HELSINKI|COPENHAGEN|ICELAND|RIGA|TALLINN|VILNIUS|ARMENIA).*')
        QUALIFY ROW_NUMBER() OVER (PARTITION BY primary_ticker ORDER BY cik NULLS LAST) = 1
        ORDER BY primary_ticker""",
        ticker,
    ),
    "lender": (
        "main",
        f"""SELECT ANY_VALUE(financial_institution_name), legal_entity_identifier, COUNT(*) AS loans
        FROM {PUBLIC}.HOME_MORTGAGE_DISCLOSURE_ATTRIBUTES
        WHERE year = (SELECT MAX(year) FROM {PUBLIC}.HOME_MORTGAGE_DISCLOSURE_ATTRIBUTES)
          AND action_taken = 'Loan originated' AND legal_entity_identifier IS NOT NULL
        GROUP BY legal_entity_identifier
        ORDER BY loans DESC""",
        lender,
    ),
    "mesh_condition": (
        "clinical",
        f"""SELECT mesh_term, COUNT(DISTINCT nct_id) AS trials
        FROM {CLINICAL}.STUDY_CONDITIONS
        WHERE mesh_term IS NOT NULL
        GROUP BY mesh_term
        ORDER BY trials DESC""",
        mesh,
    ),
    "mesh_intervention": (
        "clinical",
        f"""WITH terms AS (
          SELECT s.nct_id, f.value::STRING AS term
          FROM {CLINICAL}.STUDIES s, LATERAL FLATTEN(input => s.intervention_mesh_terms) f
        )
        SELECT MODE(term), COUNT(DISTINCT nct_id) AS trials
        FROM terms
        GROUP BY LOWER(term)
        ORDER BY trials DESC""",
        mesh,
    ),
}
CLINICAL_LISTS = {name for name, (connection, _, _) in QUERIES.items() if connection == "clinical"}

_lists: dict | None = None


def refresh(path: Path = SNAPSHOT) -> dict[str, int]:
    """Rebuild the snapshot from Snowflake. Clinical lists are kept as they
    were if the clinical account isn't configured. Returns rows per list."""
    old = json.loads(path.read_text()) if path.exists() else {"lists": {}}
    lists = {}
    for name, (connection, sql, entry) in QUERIES.items():
        if connection == "clinical" and not warehouse.configured("clinical"):
            if name in old["lists"]:
                lists[name] = old["lists"][name]
            continue
        rows = warehouse.query(sql, max_rows=1_000_000, connection=connection)["rows"]
        lists[name] = [entry(row) for row in rows if row[0]]
    path.parent.mkdir(exist_ok=True)
    path.write_text(
        json.dumps({"built": date.today().isoformat(), "lists": lists}, separators=(",", ":"))
    )
    global _lists
    _lists = None
    return {name: len(entries) for name, entries in lists.items()}


def load(path: Path = SNAPSHOT) -> dict:
    """The snapshot ({"built", "lists"}), read once."""
    global _lists
    if _lists is None:
        _lists = json.loads(path.read_text()) if path.exists() else {"built": None, "lists": {}}
    return _lists


def names() -> set[str]:
    return set(QUERIES)


def search(name: str, q: str = "", state: str | None = None, limit: int = 20) -> list[dict]:
    """Entries of a list whose label or detail contains every word of `q`:
    label prefix matches first, then in the list's own order (largest first)."""
    words = q.lower().split()
    found = []
    for position, item in enumerate(load()["lists"].get(name, [])):
        if state and item.get("state") != state:
            continue
        text = f"{item['label']} {item['detail']} {item['value']}".lower()
        if all(word in text for word in words):
            prefix = bool(words) and item["label"].lower().startswith(q.lower().strip())
            found.append((not prefix, position, item))
    found.sort(key=lambda hit: hit[:2])
    return [item for _, _, item in found[: max(1, min(limit, MAX_LIMIT))]]


def find(name: str, value: str) -> dict | None:
    """The entry of a list with this value, or None."""
    return next((item for item in load()["lists"].get(name, []) if item["value"] == value), None)


if __name__ == "__main__":
    if sys.argv[1:] == ["refresh"]:
        for list_name, rows in refresh().items():
            print(f"{list_name}: {rows:,}")
    else:
        print(__doc__)
