"""Build the map shapes that interactive charts use: web/public/geo/*.json.

Run from the repo root:
    cd web && npm install && cd ..
    uv run python scripts/build_geo.py

Reads TopoJSON from the us-atlas and world-atlas npm packages and sets each
shape's id to its geo_id ('geoId/06', 'geoId/06037', 'country/USA'). The
output is committed; the browser serves it at /geo/... and the sandbox mounts
it read-only at /geo.
"""

import json
from pathlib import Path

from data_agent import warehouse

ROOT = Path(__file__).resolve().parents[1]
NODE_MODULES = ROOT / "web" / "node_modules"
OUT = ROOT / "web" / "public" / "geo"


def load(path: str) -> dict:
    return json.loads((NODE_MODULES / path).read_text())


def rename_ids(topology: dict, obj: str, new_id) -> list[str]:
    """Give each shape in topology.objects[obj] the id new_id(old_id).

    Shapes with no new id get id None (drawn, matching no data); their names
    are returned.
    """
    unmatched = []
    for shape in topology["objects"][obj]["geometries"]:
        shape["id"] = new_id(shape.get("id"))
        if shape["id"] is None:
            unmatched.append(shape.get("properties", {}).get("name", "?"))
    return unmatched


def us_id(fips: str | None) -> str | None:
    return f"geoId/{fips}" if fips else None  # '06' -> 'geoId/06', '06037' -> 'geoId/06037'


def country_ids() -> dict[str, str]:
    """ISO numeric code ('840') -> geo_id ('country/USA'), from GEOGRAPHY_INDEX."""
    rows = warehouse.query(
        "SELECT iso_numeric_code, geo_id "
        "FROM SNOWFLAKE_PUBLIC_DATA_FREE.PUBLIC_DATA_FREE.GEOGRAPHY_INDEX "
        "WHERE level = 'Country' AND iso_numeric_code IS NOT NULL",
        max_rows=1000,
    )["rows"]
    return {str(code).zfill(3): geo_id for code, geo_id in rows}


def write(name: str, topology: dict) -> None:
    path = OUT / name
    path.write_text(json.dumps(topology, separators=(",", ":")))
    print(f"wrote {path.relative_to(ROOT)} ({path.stat().st_size // 1000} KB)")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)

    states = load("us-atlas/states-10m.json")
    rename_ids(states, "states", us_id)
    write("us-states.json", states)

    counties = load("us-atlas/counties-10m.json")
    rename_ids(counties, "counties", us_id)
    rename_ids(counties, "states", us_id)
    write("us-counties.json", counties)

    # 50m: the 110m set omits small countries (Singapore, Bahrain, ...).
    world = load("world-atlas/countries-50m.json")
    by_code = country_ids()
    unmatched = rename_ids(world, "countries", lambda code: by_code.get(code) if code else None)
    write("world-countries.json", world)
    missing = ", ".join(sorted(unmatched)) or "none"
    print(f"countries with no geo_id (drawn, but no data can match): {missing}")


if __name__ == "__main__":
    main()
