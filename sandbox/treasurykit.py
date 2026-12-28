"""Benchmark one bank's balance sheet against Federal Reserve H.8: the
deterministic part of the treasury-balance-sheet-benchmark skill.

    import pandas as pd
    from treasurykit import analyze, fill_template, TEMPLATE
    r = analyze(pd.read_parquet("data/bank.parquet"), pd.read_parquet("data/h8.parquet"),
                pd.read_parquet("data/events.parquet"), group="SM", quarters=12)
    fill_template(TEMPLATE, "outputs/UCB balance sheet benchmark.xlsx", r["tables"], r["summary"])

Inputs (column names are matched case-insensitively):
  bank    Call Report rows of one bank: date, variable, value (USD)
  h8      H.8 rows of one group: variable, date, value. Weekly levels not
          seasonally adjusted (H8B<item>N<group>D_NSA, USD) and monthly
          break-adjusted growth (H8B<item>N<group>CMG_SA: an annualized
          FRACTION, simple monthly change x 12)
  events  structure changes of the bank: transaction_date, name_predecessor,
          category_predecessor, transformation_type

The rules (why each is so: see the skill's reference.md):
  - Dates: each quarter-end uses H.8's last Wednesday on or before it (<= 6
    days earlier); both sides are then end-of-period, unadjusted levels.
  - Year-over-year growth is the headline. The benchmark's is the Fed's
    break-adjusted growth compounded over the 12 months to the quarter-end
    month; growth from H.8 levels is shown beside it, and a gap over 1 point
    flags a benchmark break or timing effect.
  - Quarter-over-quarter growth: unadjusted on both sides; shown, not judged.
  - Ratios use aligned levels on both sides.
  - Growth of different frequencies is never compared.
"""

import pandas as pd
import templatekit

TEMPLATE = "/skills/banking/treasury-balance-sheet-benchmark/template.xlsx"

# metric: (label, Call Report variables summed, H.8 item code)
METRICS = {
    "total_assets": ("Total assets", ["ASSET"], "1151"),
    "deposits": ("Total deposits", ["DEP"], "1058"),
    "loans": ("Total loans", ["LNLSGR"], "1020"),
    "ci_loans": ("C&I loans", ["LNCI"], "1023"),
    "cre_loans": ("CRE loans", ["LNRECONS", "LNREAG", "LNREMULT", "LNRENRES"], "3219"),
    "residential_loans": ("Residential real estate loans", ["LNRERES"], "1221"),
    "consumer_loans": ("Consumer loans", ["LNCON"], "1029"),
    "treasury_agency": ("Treasury & agency securities", ["SCUS"], "1003"),
    "cash": ("Cash assets", ["CHBAL"], "1048"),
    "borrowings": ("Borrowings", ["FREPP", "OTHBRF"], "3094"),
}
# ratio: (label, numerator, denominator, threshold for a significant gap)
RATIOS = {
    "loan_to_deposit": ("Loan-to-deposit", "loans", "deposits", 0.10),
    "cash_to_assets": ("Cash-to-assets", "cash", "total_assets", 0.02),
    "securities_to_assets": ("Securities-to-assets", "treasury_agency", "total_assets", 0.05),
    "ci_share": ("C&I share of loans", "ci_loans", "loans", 0.10),
    "cre_share": ("CRE share of loans", "cre_loans", "loans", 0.10),
    "residential_share": ("Residential share of loans", "residential_loans", "loans", 0.10),
    "consumer_share": ("Consumer share of loans", "consumer_loans", "loans", 0.10),
}
GROUPS = {
    "CB": "All commercial banks",
    "DM": "Domestically chartered commercial banks",
    "LG": "Large domestically chartered commercial banks",
    "SM": "Small domestically chartered commercial banks",
    "FR": "Foreign-related institutions",
}
CALL_VARIABLES = sorted({v for _, variables, _ in METRICS.values() for v in variables})
GROWTH_THRESHOLD = 0.05  # a year-over-year growth gap of 5 points or more is significant
PERSISTENCE = 3  # significant with the same sign this many quarters in a row
BREAK_TOLERANCE = 0.01  # break-adjusted vs level-based benchmark growth
MAX_ALIGN_DAYS = 6  # an H.8 Wednesday at most this many days before the date
JUMP = 0.05  # quarterly asset growth over this, with no event: possible structural change
SMALL_BASE = 0.01  # growth from a base under 1% of total assets is not assessed
RECONCILE_TOLERANCE = 0.02

SHEETS = {
    "Bank metrics": [
        "Quarter", *[m[0] for m in METRICS.values()], *[r[0] for r in RATIOS.values()],
    ],
    "H.8 benchmark": [
        "Quarter", "H.8 date", *[m[0] for m in METRICS.values()], *[r[0] for r in RATIOS.values()],
    ],
    "Growth & deviations": [
        "Quarter", "Measure", "Metric", "Bank", "Benchmark", "Benchmark (from levels)", "Gap",
        "Threshold", "Significant", "Persistent", "Notes",
    ],
    "Internal benchmark": [
        "Date", "H.8 date", "Measure", "Metric", "Internal", "Benchmark", "Gap", "Significant",
        "Notes",
    ],
    "Mapping": ["Account", "Metric", "Sign", "Note"],
    "Sources & methodology": ["Section", "Item", "Detail"],
}  # fmt: skip
SUMMARY_SHEET = "Executive summary"
SUMMARY_LABELS = [
    "Bank", "RSSD ID", "FDIC certificate", "Charter", "Benchmark", "Period", "Latest quarter",
    "H.8 data through", "Significant deviations (latest quarter)",
    "Persistent deviations (latest quarter)", "Structure changes in period", "Notes",
]  # fmt: skip
OPTIONAL_SHEETS = {"Internal benchmark", "Mapping"}


def lower(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    out.columns = [str(c).lower() for c in out.columns]
    return out


def h8_variables(group: str) -> dict[str, dict[str, str]]:
    """Each metric's H.8 series for a group: weekly unadjusted level, monthly
    break-adjusted growth."""
    if group not in GROUPS:
        raise ValueError(f"Unknown H.8 group {group!r}: use one of {sorted(GROUPS)}")
    return {
        key: {"level": f"H8B{item}N{group}D_NSA", "growth": f"H8B{item}N{group}CMG_SA"}
        for key, (_, _, item) in METRICS.items()
    }


# ---- the bank -----------------------------------------------------------------


def bank_metrics(rows: pd.DataFrame) -> pd.DataFrame:
    """The bank's metrics by quarter-end (USD). A metric is missing when any
    Call Report variable it sums is missing: never filled in."""
    df = lower(rows)
    df["date"] = pd.to_datetime(df["date"])
    wide = df.pivot_table(index="date", columns="variable", values="value", aggfunc="first")
    out = pd.DataFrame(index=wide.index)
    for key, (_, variables, _) in METRICS.items():
        present = [v for v in variables if v in wide.columns]
        out[key] = (
            wide[present].sum(axis=1, min_count=len(variables))
            if len(present) == len(variables)
            else float("nan")
        )
    return out.sort_index()


def ratios(levels: pd.DataFrame) -> pd.DataFrame:
    out = pd.DataFrame(index=levels.index)
    for key, (_, num, den, _) in RATIOS.items():
        out[key] = levels[num] / levels[den].where(levels[den] != 0)
    return out


# ---- H.8 ------------------------------------------------------------------------


def h8_levels(rows: pd.DataFrame, group: str) -> pd.DataFrame:
    """Weekly unadjusted H.8 levels of the group, by Wednesday (USD)."""
    df = lower(rows)
    df["date"] = pd.to_datetime(df["date"])
    names = {v["level"]: key for key, v in h8_variables(group).items()}
    df = df[df["variable"].isin(names)]
    wide = df.pivot_table(index="date", columns="variable", values="value", aggfunc="first")
    return wide.rename(columns=names).reindex(columns=list(METRICS)).sort_index()


def align(levels: pd.DataFrame, dates) -> pd.DataFrame:
    """For each date, the last H.8 week on or before it (at most 6 days
    earlier), with that week's date in `h8_date`. No week in range: empty row."""
    dates = pd.DatetimeIndex(pd.to_datetime(list(dates)))
    weeks = levels.index
    rows = []
    for d in dates:
        earlier = weeks[(weeks <= d) & (weeks > d - pd.Timedelta(days=MAX_ALIGN_DAYS + 1))]
        if len(earlier):
            week = earlier.max()
            rows.append({"date": d, "h8_date": week, **levels.loc[week].to_dict()})
        else:
            rows.append({"date": d, "h8_date": pd.NaT})
    return pd.DataFrame(rows).set_index("date").reindex(columns=["h8_date", *METRICS])


def break_adjusted_yoy(rows: pd.DataFrame, group: str, dates) -> pd.DataFrame:
    """The Fed's break-adjusted growth over the 12 months to each date's
    month: prod(1 + g/12) - 1 over the 12 monthly rates (g is annualized,
    simple x 12). Fewer than 12 months: missing."""
    df = lower(rows)
    df["date"] = pd.to_datetime(df["date"])
    names = {v["growth"]: key for key, v in h8_variables(group).items()}
    df = df[df["variable"].isin(names)].copy()
    df["month"] = df["date"].dt.to_period("M")
    wide = df.pivot_table(index="month", columns="variable", values="value", aggfunc="first")
    wide = wide.rename(columns=names).reindex(columns=list(METRICS))
    out = {}
    for d in pd.to_datetime(list(dates)):
        months = pd.period_range(end=pd.Period(d, "M"), periods=12, freq="M")
        window = wide.reindex(months)
        growth = (1 + window / 12).prod(min_count=12) - 1
        growth[window.notna().sum() < 12] = float("nan")
        out[d] = growth
    return pd.DataFrame(out).T


# ---- structure changes ------------------------------------------------------------


def structure_changes(events: pd.DataFrame, bank: pd.DataFrame) -> pd.DataFrame:
    """Quarters touched by a structure change: an event (e.g. an acquired bank
    whose charter was discontinued) in the quarter, or quarterly asset growth
    over 5% with no event ("possible structural change"). Flags, never
    adjustments: the acquired banks' own histories are not in the data."""
    rows = []
    ev = lower(events) if events is not None and len(events) else pd.DataFrame()
    if len(ev):
        ev["transaction_date"] = pd.to_datetime(ev["transaction_date"])
        for _, e in ev.iterrows():
            quarter = (e["transaction_date"] + pd.offsets.QuarterEnd(0)).normalize()
            rows.append({
                "quarter": quarter,
                "kind": "event",
                "detail": f"{e['name_predecessor']} ({e.get('category_predecessor', '')}, "
                f"{e.get('transformation_type', '')}, {e['transaction_date'].date()})",
            })  # fmt: skip
    event_quarters = {r["quarter"] for r in rows}
    qoq = bank["total_assets"].pct_change(fill_method=None)
    for quarter, growth in qoq.items():
        if growth > JUMP and quarter not in event_quarters:
            rows.append({
                "quarter": quarter,
                "kind": "jump",
                "detail": f"Total assets +{growth:.1%} in the quarter, no event in the data "
                "(possible structural change)",
            })  # fmt: skip
    return pd.DataFrame(rows, columns=["quarter", "kind", "detail"])


# ---- deviations ---------------------------------------------------------------------


def deviations(
    bank: pd.DataFrame, bench: pd.DataFrame, bench_yoy_adjusted: pd.DataFrame, window, changes
) -> pd.DataFrame:
    """One row per quarter, measure and metric: bank vs benchmark, the gap,
    and whether it is significant and persistent."""
    yoy_bank = bank.pct_change(4, fill_method=None)
    yoy_levels = bench[list(METRICS)].pct_change(4, fill_method=None)
    qoq_bank = bank.pct_change(1, fill_method=None)
    qoq_bench = bench[list(METRICS)].pct_change(1, fill_method=None)
    ratio_bank, ratio_bench = ratios(bank), ratios(bench[list(METRICS)])

    def touched(quarter, span):
        """Structure changes in the `span` quarters ending at `quarter`."""
        start = quarter - pd.offsets.QuarterEnd(span)
        hits = changes[(changes["quarter"] > start) & (changes["quarter"] <= quarter)]
        return [f"{c.quarter.date()} {c.detail.split(' (')[0]}" for c in hits.itertuples()]

    def base_note(q, key, span):
        """Why growth from the level `span` quarters earlier can't be judged."""
        position = bank.index.get_loc(q)
        if position < span:
            return None
        base = bank[key].iat[position - span]
        assets = bank["total_assets"].iat[position - span]
        if base == 0:
            return "Base is zero: growth undefined"
        if pd.notna(base) and pd.notna(assets) and abs(base) < SMALL_BASE * assets:
            return "Small base (under 1% of assets): not assessed"
        return None

    rows = []
    for q in window:
        yoy_note = touched(q, 4)
        for key, (label, *_) in METRICS.items():
            b, adj, lev = yoy_bank.at[q, key], bench_yoy_adjusted.at[q, key], yoy_levels.at[q, key]
            threshold = GROWTH_THRESHOLD
            notes = []
            small = base_note(q, key, 4)
            if small:
                notes.append(small)
                threshold = None
                if small.startswith("Base is zero"):
                    b = float("nan")
            if yoy_note:
                notes.append("Bank growth spans a structure change: " + ", ".join(yoy_note))
            if pd.notna(adj) and pd.notna(lev) and abs(adj - lev) > BREAK_TOLERANCE:
                notes.append("Benchmark break or timing effect: level-based growth differs "
                             f"by {abs(adj - lev):.1%}")  # fmt: skip
            if (pd.isna(b) or pd.isna(adj)) and not small:
                notes.append("Missing data")
            rows.append(("YoY growth", q, label, b, adj, lev, threshold, notes))
        for key, (label, *_) in METRICS.items():
            notes = ["Quarter-over-quarter, not seasonally adjusted: shown, not assessed"]
            b = qoq_bank.at[q, key]
            small = base_note(q, key, 1)
            if small:
                notes.append(small)
                if small.startswith("Base is zero"):
                    b = float("nan")
            if touched(q, 1):
                notes.append("Structure change this quarter: " + ", ".join(touched(q, 1)))
            rows.append(("QoQ growth", q, label, b, qoq_bench.at[q, key], None, None, notes))
        for key, (label, _, _, threshold) in RATIOS.items():
            b, m = ratio_bank.at[q, key], ratio_bench.at[q, key]
            notes = ["Missing data"] if pd.isna(b) or pd.isna(m) else []
            rows.append(("Ratio", q, label, b, m, None, threshold, notes))

    df = pd.DataFrame(rows, columns=["measure", "quarter", "metric", "bank", "benchmark",
                                     "benchmark_levels", "threshold", "notes"])  # fmt: skip
    df["gap"] = df["bank"] - df["benchmark"]
    df["significant"] = df["threshold"].notna() & (df["gap"].abs() >= df["threshold"])
    # Persistent: significant with the same sign for PERSISTENCE quarters in a row.
    df["sign"] = (
        df["gap"]
        .where(df["significant"])
        .apply(lambda x: 0 if pd.isna(x) else (1 if x > 0 else -1))
    )
    df = df.sort_values(["measure", "metric", "quarter"]).reset_index(drop=True)
    df["persistent"] = False
    for _, group in df.groupby(["measure", "metric"]):
        signs = group["sign"].tolist()
        for i, index in enumerate(group.index):
            last = signs[max(0, i - PERSISTENCE + 1) : i + 1]
            df.at[index, "persistent"] = (
                len(last) == PERSISTENCE and last[0] != 0 and all(s == last[0] for s in last)
            )
    order = {"YoY growth": 0, "Ratio": 1, "QoQ growth": 2}
    df["order"] = df["measure"].map(order)
    return df.sort_values(["quarter", "order"], kind="stable").reset_index(drop=True)


# ---- everything at once ---------------------------------------------------------------


def analyze(
    bank_rows: pd.DataFrame,
    h8_rows: pd.DataFrame,
    events: pd.DataFrame | None,
    group: str,
    quarters: int = 12,
    bank_info: dict | None = None,
) -> dict:
    """All workbook tables, the summary and the frames behind them.

    bank_info: {"name", "id_rssd", "fdic_cert", "charter"} for the summary.
    """
    bank_all = bank_metrics(bank_rows)
    have = bank_all.dropna(subset=["total_assets"])
    window = list(have.index[-quarters:])
    if len(window) < quarters:
        raise ValueError(f"Only {len(window)} quarters of Call Report data; asked for {quarters}.")
    dates = list(have.index[-(quarters + 4) :])  # 4 more for year-over-year growth
    bank = bank_all.reindex(dates)
    weekly = h8_levels(h8_rows, group)
    bench = align(weekly, dates)
    adjusted = break_adjusted_yoy(h8_rows, group, dates)
    changes = structure_changes(events, bank_all)
    changes_window = changes[(changes["quarter"] > window[0] - pd.offsets.QuarterEnd(4))
                             & (changes["quarter"] <= window[-1])]  # fmt: skip
    after = changes[changes["quarter"] > window[-1]]
    dev = deviations(bank, bench, adjusted, window, changes_window)
    latest = window[-1]

    # -- sheets
    def wide(levels, extra=()):
        out = pd.DataFrame({"Quarter": [d.date() for d in window]})
        for column in extra:
            out[column[0]] = column[1]
        values = levels.reindex(window)
        for key, (label, *_) in METRICS.items():
            out[label] = values[key].values
        r = ratios(values[list(METRICS)])
        for key, (label, *_) in RATIOS.items():
            out[label] = r[key].values
        return out

    h8_dates = [d.date() if pd.notna(d) else None for d in bench.reindex(window)["h8_date"]]
    bank_table = wide(bank)
    bench_table = wide(bench, extra=[("H.8 date", h8_dates)])
    growth_table = pd.DataFrame({
        "Quarter": [q.date() for q in dev["quarter"]],
        "Measure": dev["measure"],
        "Metric": dev["metric"],
        "Bank": dev["bank"],
        "Benchmark": dev["benchmark"],
        "Benchmark (from levels)": dev["benchmark_levels"],
        "Gap": dev["gap"],
        "Threshold": dev["threshold"],
        "Significant": dev["significant"],
        "Persistent": dev["persistent"],
        "Notes": ["; ".join(n) for n in dev["notes"]],
    })  # fmt: skip

    variables = h8_variables(group)
    gaps = [(w, (d - w).days) for d, w in zip(dates, bench["h8_date"], strict=True) if pd.notna(w)]
    missing_bank = [f"{METRICS[k][0]} ({q.date()})" for q in window for k in METRICS
                    if pd.isna(bank.at[q, k])]  # fmt: skip
    missing_h8 = [f"{METRICS[k][0]} ({q.date()})" for q in window for k in METRICS
                  if pd.isna(bench.at[q, k])]  # fmt: skip
    breaks = dev["notes"].apply(lambda n: any(x.startswith("Benchmark break") for x in n))
    methodology = [
        *[("Source", label, f"Call Report {' + '.join(v)}; H.8 {variables[k]['level']} (weekly "
           f"level, not seasonally adjusted), {variables[k]['growth']} (monthly growth, "
           "seasonally and break adjusted)")
          for k, (label, v, _) in METRICS.items()],
        ("Source", "Call Report", "FDIC/FFIEC quarterly Call Report via Snowflake "
         "FINANCIAL_INSTITUTION_TIMESERIES; quarter-end balances in USD."),
        ("Source", "H.8", "Federal Reserve H.8 Assets and Liabilities of Commercial Banks via "
         "Snowflake FINANCIAL_ECONOMIC_INDICATORS_TIMESERIES; weekly (Wednesday) levels in USD."),
        ("Method", "Benchmark group", f"{group}: {GROUPS[group]}. An aggregate of many banks, "
         "not a peer group: gaps are not rankings."),
        ("Method", "Date alignment", "Each quarter-end uses H.8's last Wednesday on or before it "
         f"(at most {MAX_ALIGN_DAYS} days earlier)."),
        ("Method", "Year-over-year growth", "Bank: Call Report level / level 4 quarters earlier "
         "- 1. Benchmark: the Fed's break-adjusted monthly growth (annualized, simple x 12) "
         "compounded over the 12 months to the quarter-end month, prod(1 + g/12) - 1. "
         "Benchmark (from levels): aligned H.8 levels, same formula as the bank."),
        ("Method", "Quarter-over-quarter growth", "Level / previous quarter's level - 1 on both "
         "sides, not seasonally adjusted: shown for context, not assessed."),
        ("Method", "Ratios", "; ".join(f"{label} = {METRICS[n][0]} / {METRICS[d][0]}"
                                       for label, n, d, _ in RATIOS.values())),  # fmt: skip
        ("Method", "Gap", "Bank - benchmark, in percentage points (shown as %)."),
        ("Method", "Significant", f"Year-over-year growth gap of {GROWTH_THRESHOLD:.0%} or more; "
         "ratio gaps over each ratio's threshold (" + ", ".join(
             f"{label} {t:.0%}" for label, _, _, t in RATIOS.values()) + ")."),
        ("Method", "Persistent", f"Significant with the same sign for {PERSISTENCE} quarters in "
         "a row."),
        ("Data quality", "Date alignment", f"{len(gaps)} of {len(dates)} quarter-ends aligned; "
         f"H.8 weeks {min((g for _, g in gaps), default=0)}-{max((g for _, g in gaps), default=0)}"
         " days before."),
        ("Data quality", "Missing bank values", ", ".join(missing_bank) or "none"),
        ("Data quality", "Missing H.8 values", ", ".join(missing_h8) or "none"),
        ("Data quality", "Benchmark breaks", f"{int(breaks.sum())} year-over-year rows where "
         f"level-based and break-adjusted benchmark growth differ by more than "
         f"{BREAK_TOLERANCE:.0%}."),
        *[("Data quality", f"Structure change {c['quarter'].date()}", c["detail"])
          for _, c in changes_window.iterrows()],
        *[("Data quality", f"After the latest quarter ({c['quarter'].date()})", c["detail"])
          for _, c in after.iterrows()],
        ("Limitation", "Revisions", "H.8 is revised; only the latest values are in the data."),
        ("Limitation", "Coverage", "H.8 covers commercial banks only; savings institutions are "
         "outside it."),
        ("Limitation", "Units", "Both sides in USD; growth and ratios as fractions (shown as %)."),
        ("Limitation", "Causes", "Gaps describe what moved, not why."),
    ]  # fmt: skip
    method_table = pd.DataFrame(methodology, columns=SHEETS["Sources & methodology"])

    now = dev[(dev["quarter"] == latest) & dev["significant"]]
    info = bank_info or {}
    summary = {
        "Bank": info.get("name", ""),
        "RSSD ID": info.get("id_rssd", ""),
        "FDIC certificate": info.get("fdic_cert", ""),
        "Charter": info.get("charter", ""),
        "Benchmark": f"H.8 {group}: {GROUPS[group]}",
        "Period": f"{window[0].date()} to {latest.date()} ({quarters} quarters)",
        "Latest quarter": str(latest.date()),
        "H.8 data through": str(weekly.index.max().date()) if len(weekly) else "",
        "Significant deviations (latest quarter)": "; ".join(
            f"{r.metric} ({r.measure}) {r.gap * 100:+.1f} pts" for r in now.itertuples()) or "none",
        "Persistent deviations (latest quarter)": "; ".join(
            f"{r.metric} ({r.measure})" for r in now[now["persistent"]].itertuples()) or "none",
        "Structure changes in period": "; ".join(
            f"{c['quarter'].date()}: {c['detail']}" for _, c in changes_window.iterrows()
        ) or "none",
        "Notes": "H.8 is an aggregate benchmark, not a peer group. Gaps are bank minus "
        "benchmark, in percentage points. Structure changes are flagged, not adjusted.",
    }  # fmt: skip
    return {
        "tables": {
            "Bank metrics": bank_table,
            "H.8 benchmark": bench_table,
            "Growth & deviations": growth_table,
            "Sources & methodology": method_table,
        },
        "summary": summary,
        "frames": {
            "bank": bank,
            "benchmark": bench,
            "benchmark_yoy_adjusted": adjusted,
            "deviations": dev,
            "structure_changes": changes,
            "h8_weekly": weekly,
        },
    }


# ---- an internal balance sheet (optional) ---------------------------------------------


LOAN_PARTS = ["ci_loans", "cre_loans", "residential_loans", "consumer_loans"]


def apply_mapping(internal: pd.DataFrame, mapping: pd.DataFrame) -> tuple[pd.DataFrame, list]:
    """Internal balances by date and metric, summed with each account's sign.

    internal: date, account, amount (long; reshape a wide file first).
    mapping: account, metric (a METRICS key, or "ignore"), sign (1 or -1).
    Returns (wide by date, unmapped account names). Amounts must be in USD.
    With no account mapped to total loans, loans is the sum of the mapped loan
    categories (C&I, CRE, residential, consumer): a lower bound, noted.
    """
    df, m = lower(internal), lower(mapping)
    bad = sorted(set(m["metric"]) - set(METRICS) - {"ignore"})
    if bad:
        raise ValueError(
            f"Unknown metrics in the mapping: {bad}. Use {sorted(METRICS)} or 'ignore'."
        )
    df["date"] = pd.to_datetime(df["date"])
    merged = df.merge(m[["account", "metric", "sign"]], on="account", how="left")
    unmapped = sorted(merged.loc[merged["metric"].isna(), "account"].unique())
    used = merged[merged["metric"].notna() & (merged["metric"] != "ignore")].copy()
    used["signed"] = used["amount"] * used["sign"]
    wide = used.pivot_table(index="date", columns="metric", values="signed", aggfunc="sum")
    parts = [k for k in LOAN_PARTS if k in wide.columns]
    if "loans" not in wide.columns and parts:
        wide["loans"] = wide[parts].sum(axis=1, min_count=len(parts))
    return wide.reindex(columns=[k for k in METRICS if k in wide.columns]).sort_index(), unmapped


def frequency(dates) -> tuple[str, dict[str, int]]:
    """The series' frequency and its growth horizons (in periods)."""
    days = pd.Series(pd.to_datetime(list(dates))).sort_values().diff().dt.days.median()
    if days <= 10:
        return "weekly", {"13-week growth": 13, "52-week growth": 52}
    if days <= 40:
        return "monthly", {"3-month growth": 3, "12-month growth": 12}
    return "quarterly", {"1-quarter growth": 1, "4-quarter growth": 4}


def reconcile(internal: pd.DataFrame, bank: pd.DataFrame) -> pd.DataFrame:
    """Internal vs Call Report on the quarter-ends both have: a difference
    over 2% suggests different definitions (e.g. holding company vs bank)."""
    rows = []
    for d in internal.index.intersection(bank.index):
        for key in internal.columns:
            i, c = internal.at[d, key], bank.at[d, key]
            if pd.notna(i) and pd.notna(c) and c:
                rows.append((d, METRICS[key][0], i, c, i / c - 1))
    df = pd.DataFrame(rows, columns=["date", "metric", "internal", "call_report", "difference"])
    df["flag"] = df["difference"].abs() > RECONCILE_TOLERANCE
    return df


def analyze_internal(
    internal: pd.DataFrame, mapping: pd.DataFrame, h8_rows: pd.DataFrame, group: str,
    bank: pd.DataFrame | None = None,
) -> dict:  # fmt: skip
    """The internal balance sheet against H.8 at the file's own frequency:
    each date against H.8's last Wednesday on or before it, growth over the
    same horizons on both sides (never weekly against quarterly), and the
    ratios. Returns the Internal benchmark and Mapping sheets and extra
    Sources & methodology rows."""
    wide, unmapped = apply_mapping(internal, mapping)
    freq, horizons = frequency(wide.index)
    bench = align(h8_levels(h8_rows, group), wide.index)
    rows = []
    longest = list(horizons)[-1]  # the year-over-year horizon: the one assessed
    for label, lag in horizons.items():
        span = wide.index.to_series().diff(lag).dt.days
        expected = {"weekly": 7, "monthly": 30.4, "quarterly": 91.3}[freq] * lag
        for key in wide.columns:
            g_int = wide[key].pct_change(lag, fill_method=None)
            g_h8 = bench[key].pct_change(lag, fill_method=None)
            for d in wide.index:
                if pd.isna(g_int.at[d]):
                    continue
                notes = []
                if abs(span.at[d] - expected) > max(10, expected * 0.1):
                    notes.append(f"Uneven spacing: {span.at[d]:.0f} days")
                if pd.isna(bench.at[d, "h8_date"]):
                    notes.append("No H.8 week within 6 days")
                gap = g_int.at[d] - g_h8.at[d]
                significant = bool(label == longest and abs(gap) >= GROWTH_THRESHOLD)
                before = wide.iloc[wide.index.get_loc(d) - lag]
                base, assets = before[key], before.get("total_assets")
                if pd.notna(assets) and abs(base) < SMALL_BASE * assets:
                    notes.append("Small base (under 1% of assets): not assessed")
                    significant = False
                rows.append((d, bench.at[d, "h8_date"], label, METRICS[key][0], g_int.at[d],
                             g_h8.at[d], significant, "; ".join(notes)))  # fmt: skip
    r_int = ratios(wide.reindex(columns=list(METRICS)))
    r_h8 = ratios(bench[list(METRICS)])
    for key, (label, num, den, threshold) in RATIOS.items():
        if num in wide.columns and den in wide.columns:
            for d in wide.index:
                gap = r_int.at[d, key] - r_h8.at[d, key]
                rows.append((d, bench.at[d, "h8_date"], "Ratio", label, r_int.at[d, key],
                             r_h8.at[d, key], bool(abs(gap) >= threshold), ""))  # fmt: skip
    df = pd.DataFrame(rows, columns=["date", "h8_date", "measure", "metric", "internal",
                                     "benchmark", "significant", "notes"])  # fmt: skip
    table = pd.DataFrame({
        "Date": [d.date() for d in df["date"]],
        "H.8 date": [d.date() if pd.notna(d) else None for d in df["h8_date"]],
        "Measure": df["measure"],
        "Metric": df["metric"],
        "Internal": df["internal"],
        "Benchmark": df["benchmark"],
        "Gap": df["internal"] - df["benchmark"],
        "Significant": df["significant"],
        "Notes": df["notes"],
    })  # fmt: skip
    m = lower(mapping)
    mapping_table = pd.DataFrame({
        "Account": m["account"],
        "Metric": [METRICS[x][0] if x in METRICS else x for x in m["metric"]],
        "Sign": m["sign"],
        "Note": m["note"] if "note" in m else "",
    })  # fmt: skip
    recon = reconcile(wide, bank) if bank is not None else pd.DataFrame()
    extra = [
        ("Method", "Internal data", f"{freq.capitalize()} internal balances, {len(wide)} dates "
         f"from {wide.index.min().date()} to {wide.index.max().date()}; each date against H.8's "
         "last Wednesday on or before it; growth over the same horizon on both sides "
         "(H.8 from unadjusted levels: may include benchmark breaks)."),
        ("Data quality", "Unmapped accounts", ", ".join(unmapped) or "none"),
        *([("Method", "Internal total loans", "No total loans account: the sum of the mapped "
            "loan categories (other loans excluded, so a lower bound).")]
          if "loans" not in set(lower(mapping)["metric"]) and "loans" in wide.columns else []),
        *[("Data quality", f"Reconciliation {r.date.date()} {r.metric}",
           f"internal {r.internal:,.0f} vs Call Report {r.call_report:,.0f} "
           f"({r.difference:+.1%}){' - definitions may differ' if r.flag else ''}")
          for r in recon.itertuples()],
    ]  # fmt: skip
    return {
        "tables": {"Internal benchmark": table, "Mapping": mapping_table},
        "methodology_rows": pd.DataFrame(extra, columns=SHEETS["Sources & methodology"]),
        "frames": {
            "internal": wide,
            "benchmark": bench,
            "reconciliation": recon,
            "unmapped": unmapped,
            "frequency": freq,
        },  # fmt: skip
    }


def fill_template(template, out_path, tables: dict, summary: dict) -> str:
    """Fill the workbook template (templatekit.fill_template); Internal
    benchmark and Mapping are removed without an internal file."""
    return templatekit.fill_template(
        template, out_path, tables, summary, summary_sheet=SUMMARY_SHEET, optional=OPTIONAL_SHEETS
    )
