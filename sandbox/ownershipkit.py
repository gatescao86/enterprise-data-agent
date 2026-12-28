"""Fund ownership of one stock from SEC Form N-PORT: the deterministic part.

The fund-ownership-analysis skill pulls three datasets with run_sql and then:

    import pandas as pd
    from ownershipkit import analyze, fill_template, TEMPLATE
    result = analyze(pd.read_parquet("data/lines.parquet"),
                     pd.read_parquet("data/filings.parquet"),
                     pd.read_parquet("data/prices.parquet"), top_n=20, months=24)
    fill_template(TEMPLATE, "outputs/TWLO fund ownership.xlsx", result["tables"], result["summary"])

The same inputs always give the same tables: the rules live here, written once
and tested (tests/test_ownershipkit.py), not re-invented in each chat.

Inputs (column names are matched case-insensitively):
  lines    one row per holding line of the stock's issuer (all asset types):
           adsh, ticker, investment_title, asset_type, balance_measure,
           payoff_profile, balance, value, pct_nav, currency, on_loan
  filings  every N-PORT filing (originals and amendments) of the funds that
           held it: adsh, series_id, series_name, filer_cik, filer_name,
           submission_type, reported_date, accepted, line_count (all lines of
           the filing; 0 = holdings not loaded yet)
  prices   one row per trading day: date, close, close_adjusted, low, high

Why the monthly series is a rolling panel: a fund's N-PORT is public for one
month per fiscal quarter, so any single calendar month shows only about a third
of the funds. Each month here uses every fund's latest disclosure from the last
three months (asof_panel), and says how old it is.
"""

import re

import pandas as pd
import templatekit

TEMPLATE = "/skills/asset-wealth-management/fund-ownership-analysis/template.xlsx"
WINDOW = 3  # months a disclosure stays current: one fiscal quarter
CHANGE_THRESHOLD = 0.01  # a position change under 1% counts as unchanged
SPLIT_TOLERANCE = 0.05  # adjusted/unadjusted close within 5% of 1 = no split
PRICE_TOLERANCE = 0.10  # implied price may sit 10% outside the day's range
EQUITY = "Equity-common"
SHARES = "Number of shares"

# The workbook: each sheet's header row. template.xlsx must match (tested).
SHEETS = {
    "Top holders": [
        "Rank", "Fund", "Series ID", "Registrant", "Shares", "Value (USD)",
        "% of fund NAV", "% of fund-held shares", "Reported date", "Age (months)",
        "Filed (accepted)", "Amended", "On loan", "Accession number",
    ],
    "Top registrants": [
        "Rank", "Registrant", "Registrant CIK", "Funds", "Shares", "% of fund-held shares",
    ],
    "Position changes": [
        "Fund", "Series ID", "Registrant", "Previous date", "Previous shares",
        "Reported date", "Shares", "Change (shares)", "Change %", "Change",
        "Split factor", "Accession number",
    ],
    "Monthly holdings": [
        "Month", "Funds holding", "Fund-held shares", "Reported value (USD)",
        "Top-N share", "HHI", "Fresh share", "Funds reporting this month",
        "New", "Increased", "Reduced", "Exited",
    ],
    "Peer comparison": [
        "Ticker", "Month", "Funds holding", "Fund-held shares", "Top-N share", "HHI",
        "Fresh share",
    ],
    "Data quality & limitations": ["Check", "Result", "Count", "Detail"],
    "Source filing references": [
        "Accession number", "Fund", "Series ID", "Registrant", "Registrant CIK",
        "Reported date", "Filed (accepted)", "Submission type", "EDGAR URL",
    ],
}  # fmt: skip
SUMMARY_LABELS = [
    "Ticker", "Issuer", "Issuer LEI", "Share class", "Window", "Latest complete month",
    "Funds holding", "Fund-held shares", "Reported value (USD)", "Top-N", "Top-N share",
    "HHI", "Notes",
]  # fmt: skip
OPTIONAL_SHEETS = {"Peer comparison"}


def lower(df: pd.DataFrame) -> pd.DataFrame:
    """A copy with lowercase column names (Snowflake gives them in upper case)."""
    out = df.copy()
    out.columns = [str(c).lower() for c in out.columns]
    return out


def month_end(dates: pd.Series) -> pd.Series:
    return pd.to_datetime(dates).dt.to_period("M")


# ---- filings and positions ----------------------------------------------------


def pick_filings(filings: pd.DataFrame) -> pd.DataFrame:
    """One filing per fund and month: the latest accepted, original or amendment.

    An N-PORT amendment restates the whole report, so it replaces the original
    (it is not added to it). `amended` says an amendment was chosen;
    `has_lines` that its holdings are loaded (line_count > 0).
    """
    f = lower(filings)
    f["reported_date"] = pd.to_datetime(f["reported_date"])
    f["accepted"] = pd.to_datetime(f["accepted"])
    f["month"] = month_end(f["reported_date"])
    f = f.sort_values(["series_id", "month", "accepted", "adsh"])
    chosen = f.groupby(["series_id", "month"], as_index=False).tail(1).copy()
    chosen["amended"] = chosen["submission_type"].str.upper().str.endswith("_A") | chosen[
        "submission_type"
    ].str.upper().str.endswith("/A")
    chosen["has_lines"] = chosen["line_count"].fillna(0) > 0
    return chosen.reset_index(drop=True)


def equity_lines(lines: pd.DataFrame) -> pd.DataFrame:
    """The common-stock lines, counted in shares (long and short)."""
    df = lower(lines)
    keep = (df["asset_type"] == EQUITY) & (df["balance_measure"] == SHARES)
    return df[keep].copy()


def assign_class(lines: pd.DataFrame, patterns: dict[str, list[str]]) -> pd.Series:
    """The share class of each line, for an issuer with several classes.

    patterns: {class ticker: title phrases}, e.g.
        {"GOOGL": ["CL A", "CLASS A"], "GOOG": ["CL C", "CLASS C", "CAP STK C"]}
    The ticker column decides first ("GOOGL US" counts as GOOGL), then the
    title. A line that matches no class, or more than one, is "unresolved".
    """
    df = lower(lines)

    def one(row) -> str:
        ticker = str(row.get("ticker") or "").upper().split(" ")[0]
        if ticker in patterns:
            return ticker
        title = str(row.get("investment_title") or "").upper()
        hits = [
            name
            for name, phrases in patterns.items()
            if any(re.search(rf"\b{re.escape(p.upper())}\b", title) for p in phrases)
        ]
        return hits[0] if len(hits) == 1 else "unresolved"

    return df.apply(one, axis=1)


def fund_positions(lines: pd.DataFrame, chosen: pd.DataFrame) -> pd.DataFrame:
    """Each fund's position in every chosen filing whose holdings are loaded.

    Several lines of one filing are summed (lots, shares on loan). A filing
    with holdings but no line of the stock is a position of 0: the evidence an
    exit needs. Short shares are kept apart, never netted.
    """
    eq = equity_lines(lines)
    eq = eq[eq["adsh"].isin(chosen["adsh"])]
    short = eq["payoff_profile"].fillna("").str.lower() == "short"
    eq["long_shares"] = eq["balance"].where(~short, 0.0)
    eq["short_shares"] = eq["balance"].where(short, 0.0).abs()
    eq["long_value"] = eq["value"].where(~short, 0.0)
    eq["long_pct"] = eq["pct_nav"].where(~short, 0.0)
    per_filing = eq.groupby("adsh").agg(
        shares=("long_shares", "sum"),
        short_shares=("short_shares", "sum"),
        value=("long_value", "sum"),
        pct_nav=("long_pct", "sum"),
        lines=("balance", "size"),
        on_loan=("on_loan", lambda s: bool(s.fillna(False).astype(bool).any())),
    )
    loaded = chosen[chosen["has_lines"]]
    out = loaded.merge(per_filing, left_on="adsh", right_index=True, how="left")
    for column in ("shares", "short_shares", "value", "pct_nav", "lines"):
        out[column] = out[column].fillna(0)
    out["on_loan"] = out["on_loan"].fillna(False).astype(bool)
    return out.sort_values(["series_id", "month"]).reset_index(drop=True)


# ---- the monthly panel and its aggregates --------------------------------------


def asof_panel(positions: pd.DataFrame, months, window: int = WINDOW) -> pd.DataFrame:
    """For each month, every fund's latest disclosure from the last `window`
    months, with its `age` in months (0 = reported that month).

    A fund with no disclosure in the window is left out ("not current"): that
    is not an exit.
    """
    frames = []
    for m in [pd.Period(x, "M") for x in months]:
        recent = positions[(positions["month"] > m - window) & (positions["month"] <= m)]
        latest = recent.sort_values(["month", "accepted"]).groupby("series_id").tail(1).copy()
        latest["panel_month"] = m
        latest["age"] = [(m - x).n for x in latest["month"]]
        frames.append(latest)
    if not frames:
        return positions.iloc[0:0].assign(panel_month=None, age=None)
    return pd.concat(frames, ignore_index=True)


def concentration(panel: pd.DataFrame, top_n: int) -> pd.DataFrame:
    """Per month: funds holding, fund-held shares, value, the top-N funds'
    share, HHI (sum of squared % shares, 0 to 10,000) and the fresh share
    (shares reported that same month)."""
    rows = []
    for month, group in panel.groupby("panel_month", sort=True):
        held = group[group["shares"] > 0]
        total = held["shares"].sum()
        share = held["shares"] / total if total else held["shares"] * 0
        rows.append(
            {
                "month": month,
                "funds": len(held),
                "shares": total,
                "value": held["value"].sum(),
                "top_n_share": share.nlargest(top_n).sum() if total else 0.0,
                "hhi": float(((share * 100) ** 2).sum()),
                "fresh_share": held.loc[held["age"] == 0, "shares"].sum() / total if total else 0.0,
                "funds_reporting": int((group["age"] == 0).sum()),
            }
        )
    return pd.DataFrame(rows)


def split_factors(prices: pd.DataFrame) -> pd.DataFrame:
    """Each trading day's split factor, close_adjusted / close: 1.0 unless a
    later split moved it more than 5%. Shares / factor = comparable shares."""
    p = lower(prices).sort_values("date")
    p["date"] = pd.to_datetime(p["date"])
    ratio = p["close_adjusted"] / p["close"]
    p["factor"] = ratio.where((ratio - 1).abs() > SPLIT_TOLERANCE, 1.0).fillna(1.0)
    return p


def price_on(dates: pd.Series, prices: pd.DataFrame) -> pd.DataFrame:
    """The last trading day on or before each date (prices from split_factors)."""
    left = pd.DataFrame({"date": pd.to_datetime(dates.values), "row": range(len(dates))})
    merged = pd.merge_asof(
        left.sort_values("date"), prices.sort_values("date"), on="date", direction="backward"
    )
    return merged.sort_values("row").reset_index(drop=True)


def classify_changes(
    positions: pd.DataFrame, prices: pd.DataFrame | None = None, threshold: float = CHANGE_THRESHOLD
) -> pd.DataFrame:
    """Each disclosure compared with the same fund's previous one.

    change: new (0 -> >0), increased / reduced (beyond `threshold`, on
    split-adjusted shares), unchanged, exited (>0 -> 0: the later filing
    exists and lacks the stock), or "first in data" (nothing to compare).
    Disclosures where both are 0 are dropped, and so is a first disclosure of 0.
    """
    df = positions.sort_values(["series_id", "month"]).copy()
    if prices is not None and len(prices):
        day = price_on(df["reported_date"], split_factors(prices))
        df["factor"] = day["factor"].fillna(1.0).values
    else:
        df["factor"] = 1.0
    df["comparable"] = df["shares"] / df["factor"]
    grouped = df.groupby("series_id")
    df["previous_date"] = grouped["reported_date"].shift()
    df["previous_shares"] = grouped["shares"].shift()
    previous_comparable = grouped["comparable"].shift()
    previous_factor = grouped["factor"].shift()

    def label(prev, cur):
        if pd.isna(prev):
            return "first in data" if cur > 0 else None
        if prev == 0 and cur == 0:
            return None
        if prev == 0:
            return "new"
        if cur == 0:
            return "exited"
        rel = (cur - prev) / prev
        if rel > threshold:
            return "increased"
        if rel < -threshold:
            return "reduced"
        return "unchanged"

    df["change"] = [label(p, c) for p, c in zip(previous_comparable, df["comparable"], strict=True)]
    df["change_shares"] = df["comparable"] - previous_comparable
    df["change_pct"] = df["change_shares"] / previous_comparable.where(previous_comparable > 0)
    # What the previous shares were multiplied by to compare (2.0 after a 2-for-1 split).
    df["split_factor"] = (df["factor"] / previous_factor).where(previous_factor.notna(), 1.0)
    return df[df["change"].notna()].reset_index(drop=True)


def stopped_reporting(
    positions: pd.DataFrame, latest_month, window: int = WINDOW, since=None
) -> pd.DataFrame:
    """Funds whose last disclosure held the stock but that have filed nothing
    (with holdings) since the window: merged, liquidated or late. Not exits.
    since: only funds whose last disclosure is in or after this month."""
    latest = pd.Period(latest_month, "M")
    last = positions.sort_values(["month", "accepted"]).groupby("series_id").tail(1)
    keep = (last["month"] <= latest - window) & (last["shares"] > 0)
    if since is not None:
        keep &= last["month"] >= pd.Period(since, "M")
    return last[keep].reset_index(drop=True)


# ---- data quality -------------------------------------------------------------


def unit_check(lines: pd.DataFrame, chosen: pd.DataFrame, prices: pd.DataFrame) -> pd.DataFrame:
    """Implied price (value / shares) of each long equity line vs the day's
    trading range. The range, not the close: the price table's close includes
    after-hours trading, which can move far on an earnings day.

    flag: ok, outlier (more than 10% outside the range), 1000x (off by about a
    thousand: a thousands-of-dollars unit slip), no price, no shares.
    Values are never changed: flagged lines stay in the totals as filed.
    """
    eq = equity_lines(lines)
    eq = eq[eq["payoff_profile"].fillna("").str.lower() != "short"]
    eq = eq.merge(
        chosen[["adsh", "series_name", "reported_date"]], on="adsh", how="inner"
    ).reset_index(drop=True)
    day = price_on(eq["reported_date"], split_factors(prices))
    eq["low"], eq["high"] = day["low"].values, day["high"].values
    eq["implied_price"] = eq["value"] / eq["balance"].where(eq["balance"] > 0)
    mid = (eq["low"] + eq["high"]) / 2
    ratio = eq["implied_price"] / mid

    def flag(i):
        if pd.isna(eq.at[i, "implied_price"]):
            return "no shares"
        if pd.isna(mid[i]):
            return "no price"
        if (
            eq.at[i, "low"] * (1 - PRICE_TOLERANCE)
            <= eq.at[i, "implied_price"]
            <= eq.at[i, "high"] * (1 + PRICE_TOLERANCE)
        ):
            return "ok"
        if 0.0005 <= ratio[i] <= 0.002 or 500 <= ratio[i] <= 2000:
            return "1000x"
        return "outlier"

    eq["flag"] = [flag(i) for i in eq.index]
    return eq


def duplicate_lines(lines: pd.DataFrame) -> pd.DataFrame:
    """Lines repeated exactly within a filing (same title, balance and value)."""
    df = lower(lines)
    keys = ["adsh", "investment_title", "balance", "value", "payoff_profile"]
    return df[df.duplicated(keys, keep="first")]


def edgar_url(cik, adsh: str) -> str:
    """The filing's folder on EDGAR."""
    return f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{adsh.replace('-', '')}/"


# ---- everything at once --------------------------------------------------------


def analyze(
    lines: pd.DataFrame,
    filings: pd.DataFrame,
    prices: pd.DataFrame,
    top_n: int = 20,
    months: int = 24,
    latest_month=None,
    share_class: str | None = None,
    class_patterns: dict[str, list[str]] | None = None,
) -> dict:
    """All the workbook's tables, the summary values, and the frames behind
    them (for charts and the report).

    latest_month: the latest complete month (holdings loaded for >= 95% of
    filings; the skill's SQL finds it). Default: the newest month with
    loaded holdings in `filings`.
    share_class / class_patterns: for an issuer with several share classes
    (see assign_class); lines of other classes and unresolved ones are left
    out and counted.
    """
    lines = lower(lines)
    unresolved = 0
    if class_patterns:
        lines["share_class"] = assign_class(lines, class_patterns).values
        is_equity = lines["asset_type"] == EQUITY
        unresolved = int((is_equity & (lines["share_class"] == "unresolved")).sum())
        lines = lines[~is_equity | (lines["share_class"] == share_class)]
    chosen = pick_filings(filings)
    positions = fund_positions(lines, chosen)
    if latest_month is None:
        latest_month = chosen.loc[chosen["has_lines"], "month"].max()
    latest = pd.Period(latest_month, "M")
    window = [latest - i for i in range(months - 1, -1, -1)]
    panel = asof_panel(positions, window)
    monthly = concentration(panel, top_n)
    changes = classify_changes(positions, prices)
    changes_in_window = changes[changes["month"].isin(window)]
    stopped = stopped_reporting(positions, latest, since=window[0])
    units = unit_check(lines, chosen, prices)
    dupes = duplicate_lines(lines)
    now = panel[(panel["panel_month"] == latest) & (panel["shares"] > 0)].copy()
    total_now = now["shares"].sum()

    # -- sheets
    now = now.sort_values(["shares", "series_name"], ascending=[False, True])
    holders = pd.DataFrame(
        {
            "Rank": range(1, len(now) + 1),
            "Fund": now["series_name"].values,
            "Series ID": now["series_id"].values,
            "Registrant": now["filer_name"].values,
            "Shares": now["shares"].values,
            "Value (USD)": now["value"].values,
            "% of fund NAV": now["pct_nav"].values,
            "% of fund-held shares": (now["shares"] / total_now).values if total_now else 0.0,
            "Reported date": now["reported_date"].dt.date.values,
            "Age (months)": now["age"].values,
            "Filed (accepted)": now["accepted"].values,
            "Amended": now["amended"].values,
            "On loan": now["on_loan"].values,
            "Accession number": now["adsh"].values,
        }
    ).head(top_n)

    reg = (
        now.groupby(["filer_cik", "filer_name"], as_index=False)
        .agg(funds=("series_id", "nunique"), shares=("shares", "sum"))
        .sort_values(["shares", "filer_name"], ascending=[False, True])
    )
    registrants = pd.DataFrame(
        {
            "Rank": range(1, len(reg) + 1),
            "Registrant": reg["filer_name"].values,
            "Registrant CIK": reg["filer_cik"].values,
            "Funds": reg["funds"].values,
            "Shares": reg["shares"].values,
            "% of fund-held shares": (reg["shares"] / total_now).values if total_now else 0.0,
        }
    ).head(top_n)

    # The change each fund disclosed in its current filing (the one the latest
    # month's panel uses): holders now, and funds that exited in that filing.
    current_adsh = panel.loc[panel["panel_month"] == latest, "adsh"]
    latest_change = changes[changes["adsh"].isin(current_adsh)
                            & (changes["change"] != "first in data")]  # fmt: skip
    latest_change = latest_change.sort_values("change_shares", key=abs, ascending=False)
    position_changes = pd.DataFrame(
        {
            "Fund": latest_change["series_name"].values,
            "Series ID": latest_change["series_id"].values,
            "Registrant": latest_change["filer_name"].values,
            "Previous date": latest_change["previous_date"].dt.date.values,
            "Previous shares": latest_change["previous_shares"].values,
            "Reported date": latest_change["reported_date"].dt.date.values,
            "Shares": latest_change["shares"].values,
            "Change (shares)": latest_change["change_shares"].values,
            "Change %": latest_change["change_pct"].values,
            "Change": latest_change["change"].values,
            "Split factor": latest_change["split_factor"].values,
            "Accession number": latest_change["adsh"].values,
        }
    )

    counts = (
        changes_in_window.pivot_table(
            index="month", columns="change", values="adsh", aggfunc="count", fill_value=0
        )  # fmt: skip
        .reindex(columns=["new", "increased", "reduced", "exited"], fill_value=0)
        .reindex(window, fill_value=0)
    )
    m = monthly.set_index("month").reindex(window)
    monthly_table = pd.DataFrame(
        {
            "Month": [str(p) for p in window],
            "Funds holding": m["funds"].fillna(0).astype(int).values,
            "Fund-held shares": m["shares"].fillna(0).values,
            "Reported value (USD)": m["value"].fillna(0).values,
            "Top-N share": m["top_n_share"].values,
            "HHI": m["hhi"].values,
            "Fresh share": m["fresh_share"].values,
            "Funds reporting this month": m["funds_reporting"].fillna(0).astype(int).values,
            "New": counts["new"].values,
            "Increased": counts["increased"].values,
            "Reduced": counts["reduced"].values,
            "Exited": counts["exited"].values,
        }
    )

    used = chosen[chosen["adsh"].isin(panel.loc[panel["shares"] > 0, "adsh"])
                  | chosen["adsh"].isin(latest_change["adsh"])]  # fmt: skip
    used = used.sort_values(["reported_date", "series_name"], ascending=[False, True])
    sources = pd.DataFrame(
        {
            "Accession number": used["adsh"].values,
            "Fund": used["series_name"].values,
            "Series ID": used["series_id"].values,
            "Registrant": used["filer_name"].values,
            "Registrant CIK": used["filer_cik"].values,
            "Reported date": used["reported_date"].dt.date.values,
            "Filed (accepted)": used["accepted"].values,
            "Submission type": used["submission_type"].values,
            "EDGAR URL": list(map(edgar_url, used["filer_cik"], used["adsh"])),
        }
    )

    # -- data quality: counted, never fixed
    in_window = chosen[chosen["month"].isin(window)]
    flagged = units[units["flag"] != "ok"]
    flagged_now = now["adsh"].isin(flagged["adsh"])
    eq_all = equity_lines(lines)
    is_short = eq_all["payoff_profile"].fillna("").str.lower() == "short"
    shorts, longs = eq_all[is_short], eq_all[~is_short]
    other = lines[~lines.index.isin(eq_all.index)]
    stale = now[now["age"] >= WINDOW - 1]

    def detail(frame, columns, limit=5):
        if frame.empty:
            return ""
        rows = frame.head(limit)[columns].astype(str).agg(" / ".join, axis=1)
        return "; ".join(rows) + (" ..." if len(frame) > limit else "")

    quality = [
        ("Filings without holdings loaded", "excluded (holdings not in the data yet)",
         int((~in_window["has_lines"]).sum()),
         ", ".join(f"{k}: {v}" for k, v in
                   in_window[~in_window["has_lines"]].groupby("month").size().items())),
        ("Amended filings used", "amendment replaces the original",
         int(in_window["amended"].sum()), ""),
        ("Implied price outside the day's range ±10%", "kept as filed",
         int((flagged["flag"] == "outlier").sum()),
         detail(flagged[flagged["flag"] == "outlier"],
                ["series_name", "reported_date", "implied_price", "low", "high"])),
        ("Possible 1000x unit errors", "kept as filed", int((flagged["flag"] == "1000x").sum()),
         detail(flagged[flagged["flag"] == "1000x"],
                ["series_name", "reported_date", "balance", "value"])),
        ("Fund-held shares without flagged funds (latest month)", "sensitivity",
         int(flagged_now.sum()),
         f"{now.loc[~flagged_now, 'shares'].sum():,.0f} of {total_now:,.0f}"),
        ("Duplicate lines in a filing", "kept as filed", len(dupes),
         detail(dupes, ["adsh", "investment_title", "balance"])),
        ("Non-USD lines", "kept as filed",
         int((eq_all["currency"].fillna("USD").str.upper() != "USD").sum()), ""),
        ("% of fund NAV outside 0-1 (long lines)", "kept as filed",
         int(((longs["pct_nav"] < 0) | (longs["pct_nav"] > 1)).sum()), ""),
        ("Short positions", "excluded from fund-held shares", len(shorts),
         f"{shorts['balance'].abs().sum():,.0f} shares in all filings pulled"),
        ("Other exposures to the issuer", "excluded (not common stock in shares)", len(other),
         ", ".join(f"{k}: {v}" for k, v in other["asset_type"].fillna("?").value_counts().items())),
        ("Share-class lines unresolved", "excluded", unresolved, ""),
        ("Positions 2 months old in the latest month", "included (latest disclosure)",
         len(stale), f"{stale['shares'].sum():,.0f} shares"),
        ("Funds that stopped reporting", "not counted as exits", len(stopped),
         detail(stopped, ["series_name", "reported_date", "shares"])),
        ("Split adjustments", "applied to comparisons only",
         int((changes["split_factor"].round(6) != 1).sum()), ""),
        ("Coverage", "limitation", None,
         "Registered funds only (mutual funds, ETFs, closed-end funds, insurance separate "
         "accounts); no hedge funds, pensions, SMAs or bank trusts."),
        ("Rolling panel", "limitation", None,
         "Each fund's N-PORT is public one month per fiscal quarter: each month uses every "
         "fund's latest disclosure from the last 3 months (Age shows how old)."),
        ("Shares outstanding", "limitation", None,
         "Not in the data: ownership is shown in shares and as a share of fund-held shares."),
        ("Timing", "limitation", None,
         "Positions are month-end snapshots filed 30-60+ days later; not trades, no "
         "intra-month moves."),
    ]  # fmt: skip
    quality_table = pd.DataFrame(quality, columns=SHEETS["Data quality & limitations"])

    last = monthly_table.iloc[-1]
    issuer = lines.get("issuer_name")
    summary = {
        "Share class": share_class or "single class",
        "Issuer": issuer.mode().iat[0] if issuer is not None and issuer.notna().any() else "",
        "Window": f"{window[0]} to {window[-1]} ({months} months)",
        "Latest complete month": str(latest),
        "Funds holding": int(last["Funds holding"]),
        "Fund-held shares": float(last["Fund-held shares"]),
        "Reported value (USD)": float(last["Reported value (USD)"]),
        "Top-N": top_n,
        "Top-N share": last["Top-N share"],
        "HHI": last["HHI"],
    }
    return {
        "tables": {
            "Top holders": holders,
            "Top registrants": registrants,
            "Position changes": position_changes,
            "Monthly holdings": monthly_table,
            "Data quality & limitations": quality_table,
            "Source filing references": sources,
        },
        "summary": summary,
        "frames": {
            "chosen": chosen,
            "positions": positions,
            "panel": panel,
            "changes": changes,
            "units": units,
            "stopped": stopped,
        },
    }


def peer_rows(ticker: str, result: dict) -> pd.DataFrame:
    """A peer's monthly rows for the Peer comparison sheet (from analyze)."""
    m = result["tables"]["Monthly holdings"]
    return pd.DataFrame(
        {
            "Ticker": ticker,
            "Month": m["Month"],
            "Funds holding": m["Funds holding"],
            "Fund-held shares": m["Fund-held shares"],
            "Top-N share": m["Top-N share"],
            "HHI": m["HHI"],
            "Fresh share": m["Fresh share"],
        }
    )


# ---- the Excel template --------------------------------------------------------


def fill_template(template, out_path, tables: dict, summary: dict) -> str:
    """Fill the workbook template (templatekit.fill_template): Peer comparison
    is removed when no peer table is given."""
    return templatekit.fill_template(
        template, out_path, tables, summary, summary_sheet="Summary", optional=OPTIONAL_SHEETS
    )
