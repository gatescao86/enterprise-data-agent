"""Save interactive charts for the chat UI.

    import altair as alt
    from chartkit import save_chart
    save_chart(alt.Chart(df).mark_line().encode(x="date:T", y="value:Q"), "gas_prices")

writes two files:
  outputs/gas_prices.vl.json  the chart as a Vega-Lite spec; the chat shows it
                              as an interactive chart (tooltips, zoom, ...)
  outputs/gas_prices.png      a static picture of the same chart, for checking
                              it (read_document) and for thumbnails

Every chart gets the same look (fonts, colors, gridlines, marks) from
chart_theme.json, put into the spec's config: so the picture matches the chat,
and the chart's own config, if it sets one, still wins.

Maps use the shapes in /geo (read-only), referred to by a short URL that the
browser also understands:
    alt.topo_feature("geo/us-states.json", "states")       ids like 'geoId/06'
    alt.topo_feature("geo/us-counties.json", "counties")   ids like 'geoId/06037'
    alt.topo_feature("geo/world-countries.json", "countries")  ids like 'country/USA'
"""

import copy
import json
import re
from pathlib import Path

import vl_convert

OUTPUTS = Path("outputs")
GEO = Path("/geo")
MAX_BYTES = 5_000_000  # the chat refuses bigger specs: aggregate the data first
GEO_URL = re.compile(r"^geo/[a-z-]+\.json$")
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _()-]{0,80}$")
PNG_WIDTH = 640  # a picture has no container to fill
THEME = json.loads((Path(__file__).parent / "chart_theme.json").read_text())


def save_chart(chart, name: str) -> list[str]:
    """Save an Altair chart (or a Vega-Lite dict) as outputs/<name>.vl.json and .png."""
    name = re.sub(r"(\.vl)?\.(json|png)$", "", name)
    if not NAME.match(name):
        raise ValueError(
            f"Bad chart name {name!r}: use letters, digits, spaces, _ - ( ), e.g. 'gas_prices'."
        )

    spec = chart.to_dict() if hasattr(chart, "to_dict") else chart
    if not isinstance(spec, dict) or "vega-lite" not in str(spec.get("$schema", "")):
        raise ValueError(
            "save_chart needs an Altair chart or a Vega-Lite spec (a dict with a vega-lite schema)."
        )
    for url in find_urls(spec):
        if not GEO_URL.match(url) or not (GEO / url.removeprefix("geo/")).is_file():
            raise ValueError(
                f"The chart loads data from {url!r}. Only the map shapes geo/us-states.json, "
                "geo/us-counties.json and geo/world-countries.json can be loaded: put data in "
                "the chart itself (alt.Chart(df))."
            )

    spec = {**spec, "config": merged(THEME, spec.get("config", {}))}
    text = json.dumps(spec, separators=(",", ":"), default=str)
    if len(text) > MAX_BYTES:
        raise ValueError(
            f"The chart is {len(text) // 1_000_000} MB; the limit is 5 MB. "
            "Aggregate the data (fewer rows and columns) before charting it."
        )

    OUTPUTS.mkdir(exist_ok=True)
    spec_path = OUTPUTS / f"{name}.vl.json"
    png_path = OUTPUTS / f"{name}.png"
    spec_path.write_text(text)
    png_path.write_bytes(vl_convert.vegalite_to_png(picture_spec(spec), scale=2))
    print(f"Chart saved: {spec_path} (interactive) and {png_path} (picture)")
    return [str(spec_path), str(png_path)]


def merged(base: dict, override: dict) -> dict:
    """base with override on top, key by key at every level."""
    result = dict(base)
    for key, value in override.items():
        both_dicts = isinstance(value, dict) and isinstance(result.get(key), dict)
        result[key] = merged(result[key], value) if both_dicts else value
    return result


def find_urls(node) -> list[str]:
    """Every "url": "<text>" in the spec, at any depth."""
    if isinstance(node, dict):
        found = [node["url"]] if isinstance(node.get("url"), str) else []
        return found + [u for value in node.values() for u in find_urls(value)]
    if isinstance(node, list):
        return [u for value in node for u in find_urls(value)]
    return []


def picture_spec(spec: dict) -> dict:
    """A copy for vl_convert, which has no network: map shapes inlined, fixed width."""
    picture = copy.deepcopy(spec)

    def inline(node):
        if isinstance(node, dict):
            if isinstance(node.get("url"), str):
                shapes = GEO / node.pop("url").removeprefix("geo/")
                node["values"] = json.loads(shapes.read_text())
            if node.get("width") == "container":
                node["width"] = PNG_WIDTH
            for value in node.values():
                inline(value)
        elif isinstance(node, list):
            for value in node:
                inline(value)

    inline(picture)
    return picture
