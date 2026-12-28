# Charts and maps

## Build and save
- Build charts with Altair in run_python and save them with `save_chart(chart, "name")`
  (`from chartkit import save_chart`). It writes outputs/name.vl.json (shown in the chat
  as an interactive chart) and outputs/name.png (a picture of it).
- Use matplotlib only for a static plot.
- For a chart that matters, look at outputs/name.png with read_document before answering.

## Style
- save_chart gives every chart the same clean look (fonts, colors, gridlines, rounded
  bars). Don't set colors, fonts, sizes or styles yourself.
- Use color only to encode data:
  - one series: no color at all;
  - categories: at most 8 (fold the rest into 'Other');
  - amounts on a map or heatmap (a quantitative field): a blue scale (the default);
  - values above and below a midpoint (a change, a gap):
    `alt.Scale(range="diverging", domainMid=0)`.
- Prefer horizontal bars for ranked categories, and a line for change over time.

## Every chart
- Aggregate first: at most 5,000 rows in a chart.
- Give it tooltips, a title or axis titles in plain words, and
  `.properties(width="container", height=...)`.
- Add `.interactive(bind_y=False)` to time series for zoom and pan.

## Maps
Built-in shapes have our geo_ids as their ids, so join on geo_id directly:
- `geo/us-states.json`: object "states", ids like 'geoId/06';
- `geo/us-counties.json`: objects "counties" (ids like 'geoId/06037') and "states";
- `geo/world-countries.json`: object "countries", ids like 'country/USA'.

States, with a gray base layer to show places without data:

```python
states = alt.topo_feature("geo/us-states.json", "states")
base = alt.Chart(states).mark_geoshape(fill="#ececec", stroke="white")
data = alt.Chart(states).mark_geoshape(stroke="white").encode(
    color=alt.Color("value:Q", title="Median income"),
    tooltip=["name:N", alt.Tooltip("value:Q", format="$,.0f")],
).transform_lookup(lookup="id", from_=alt.LookupData(df, "geo_id", ["name", "value"]))
chart = (base + data).project("albersUsa").properties(width="container", height=420)
save_chart(chart, "income_by_state")
```

- Counties: the same with "geo/us-counties.json" / "counties" and `strokeWidth=0.2`, plus a
  layer `mark_geoshape(filled=False, stroke="white")` of its "states" for borders.
- World: "geo/world-countries.json" / "countries" with `.project("equalEarth")`.
- Points (plants, branches): the states base layer plus
  `alt.Chart(df).mark_circle().encode(longitude="longitude:Q", latitude="latitude:Q",
  size=..., tooltip=[...])`, with `.project("albersUsa")`.
