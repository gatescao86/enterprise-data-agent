"""Tests for sandbox/treasurykit.py: the Call Report vs H.8 benchmark rules.

Plain pandas + openpyxl (the same versions as the sandbox image), tested on
the host with small made-up frames.
"""

import sys
from pathlib import Path

import pandas as pd
import pytest
from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "sandbox"))

import treasurykit as tk  # noqa: E402

TEMPLATE = ROOT / "skills/banking/treasury-balance-sheet-benchmark/template.xlsx"
QUARTERS = pd.date_range("2022-06-30", periods=17, freq="QE")


def bank_rows(growth=0.02, overrides=None, quarters=QUARTERS):
    """Call Report rows: every variable starts at 100 (assets 1,000) and grows
    `growth` a quarter. overrides: {(variable, date): value}."""
    rows = []
    for i, q in enumerate(quarters):
        for v in tk.CALL_VARIABLES:
            base = 1000.0 if v == "ASSET" else 100.0
            rows.append({"DATE": q, "VARIABLE": v, "VALUE": base * (1 + growth) ** i})
    df = pd.DataFrame(rows)
    for (v, d), value in (overrides or {}).items():
        df.loc[(df["VARIABLE"] == v) & (df["DATE"] == pd.Timestamp(d)), "VALUE"] = value
    return df


def h8_rows(group="SM", weekly_growth=0.001, annual=0.04, start="2021-01-06", end="2026-09-30"):
    """H.8 rows: weekly levels growing `weekly_growth` a week, and monthly
    break-adjusted growth of `annual` (annualized fraction)."""
    rows = []
    names = tk.h8_variables(group)
    weeks = pd.date_range(start, end, freq="W-WED")
    for key, v in names.items():
        base = 10_000.0 if key == "total_assets" else 1_000.0
        for i, w in enumerate(weeks):
            rows.append(
                {"VARIABLE": v["level"], "DATE": w, "VALUE": base * (1 + weekly_growth) ** i}
            )
        for m in pd.date_range(start, end, freq="ME"):
            rows.append({"VARIABLE": v["growth"], "DATE": m, "VALUE": annual})
    return pd.DataFrame(rows)


def test_h8_variables_follow_the_code_pattern():
    v = tk.h8_variables("SM")
    assert v["deposits"] == {"level": "H8B1058NSMD_NSA", "growth": "H8B1058NSMCMG_SA"}
    assert v["cre_loans"]["level"] == "H8B3219NSMD_NSA"
    with pytest.raises(ValueError, match="Unknown H.8 group"):
        tk.h8_variables("XX")


def test_bank_metrics_sum_their_variables_and_never_fill_gaps():
    rows = bank_rows(growth=0)
    # Drop one CRE component in the last quarter: CRE becomes missing there.
    rows = rows[~((rows["VARIABLE"] == "LNREAG") & (rows["DATE"] == QUARTERS[-1]))]
    m = tk.bank_metrics(rows)
    assert m.at[QUARTERS[0], "cre_loans"] == 400  # 4 variables of 100
    assert m.at[QUARTERS[0], "borrowings"] == 200  # FREPP + OTHBRF
    assert pd.isna(m.at[QUARTERS[-1], "cre_loans"])
    assert m.at[QUARTERS[-1], "deposits"] == 100


def test_align_takes_the_last_wednesday_within_six_days():
    levels = tk.h8_levels(h8_rows(), "SM")
    out = tk.align(levels, ["2026-06-30", "2026-06-24", "2026-07-05"])
    assert list(out["h8_date"]) == [pd.Timestamp("2026-06-24")] * 2 + [pd.Timestamp("2026-07-01")]
    # No week within 6 days: an empty row, not an older week.
    old = levels[levels.index <= "2026-06-10"]
    assert pd.isna(tk.align(old, ["2026-06-30"])["h8_date"].iat[0])


def test_break_adjusted_growth_compounds_twelve_simple_monthly_rates():
    rows = h8_rows(annual=0.12)
    out = tk.break_adjusted_yoy(rows, "SM", ["2026-06-30", "2021-06-30"])
    assert out.at[pd.Timestamp("2026-06-30"), "deposits"] == pytest.approx(1.01**12 - 1)
    assert pd.isna(out.at[pd.Timestamp("2021-06-30"), "deposits"])  # only 6 months of data


def test_ratios():
    levels = tk.bank_metrics(bank_rows(growth=0))
    r = tk.ratios(levels)
    assert r.iloc[0]["loan_to_deposit"] == 1.0
    assert r.iloc[0]["cash_to_assets"] == pytest.approx(0.1)
    assert r.iloc[0]["cre_share"] == pytest.approx(4.0)  # 400 of CRE on 100 of loans


def analyze(rows=None, h8=None, events=None, quarters=12):
    rows = bank_rows() if rows is None else rows
    h8 = h8_rows() if h8 is None else h8
    info = {"name": "Test Bank", "id_rssd": 1}
    return tk.analyze(rows, h8, events, group="SM", quarters=quarters, bank_info=info)


def rows_for(result, measure, metric):
    d = result["frames"]["deviations"]
    return d[(d["measure"] == measure) & (d["metric"] == metric)].set_index("quarter")


def test_growth_gaps_against_the_break_adjusted_benchmark():
    r = analyze()
    yoy = rows_for(r, "YoY growth", "Total deposits")
    assert len(yoy) == 12
    last = yoy.iloc[-1]
    assert last["bank"] == pytest.approx(1.02**4 - 1)
    assert last["benchmark"] == pytest.approx((1 + 0.04 / 12) ** 12 - 1)
    assert last["gap"] == pytest.approx(last["bank"] - last["benchmark"])
    # 8.2% vs 4.1%: under the 5-point threshold.
    assert not last["significant"]


def test_significant_and_persistent_gaps():
    r = analyze(rows=bank_rows(growth=0.05))  # 21.6% a year vs 4.1%
    yoy = rows_for(r, "YoY growth", "Total loans")
    assert yoy["significant"].all()
    assert not yoy["persistent"].iloc[1] and yoy["persistent"].iloc[2]  # 3 in a row
    assert "Total loans (YoY growth) +" in r["summary"]["Significant deviations (latest quarter)"]
    assert " pts" in r["summary"]["Significant deviations (latest quarter)"]  # gaps in points


def test_level_based_benchmark_growth_and_break_flag():
    # Levels grow ~5.3% a year, break-adjusted growth says 0.0%: a break flag.
    r = analyze(h8=h8_rows(annual=0.0))
    last = rows_for(r, "YoY growth", "Total assets").iloc[-1]
    assert last["benchmark_levels"] == pytest.approx(1.001**52 - 1, rel=0.03)
    assert any(n.startswith("Benchmark break") for n in last["notes"])


def test_a_zero_or_small_base_is_not_assessed():
    q = QUARTERS
    rows = bank_rows(overrides={("FREPP", q[-5]): 0, ("OTHBRF", q[-5]): 0,
                                ("LNCON", q[-5]): 5})  # fmt: skip
    r = analyze(rows=rows)
    borrowings = rows_for(r, "YoY growth", "Borrowings").iloc[-1]
    assert pd.isna(borrowings["bank"]) and not borrowings["significant"]
    assert "Base is zero" in borrowings["notes"][0]
    consumer = rows_for(r, "YoY growth", "Consumer loans").iloc[-1]
    assert not consumer["significant"] and "Small base" in consumer["notes"][0]


def test_structure_changes_are_flagged_not_adjusted():
    q = QUARTERS
    events = pd.DataFrame([{"TRANSACTION_DATE": "2025-05-01", "NAME_PREDECESSOR": "Acquired Bank",
                            "CATEGORY_PREDECESSOR": "Branch",
                            "TRANSFORMATION_TYPE": "Charter Discontinued"}])  # fmt: skip
    jump = bank_rows(overrides={("ASSET", q[-2]): 1000 * 1.02**15 * 1.2})
    r = analyze(rows=jump, events=events)
    changes = r["frames"]["structure_changes"]
    assert set(changes["kind"]) == {"event", "jump"}
    assert changes.loc[changes["kind"] == "event", "quarter"].iat[0] == pd.Timestamp("2025-06-30")
    yoy = rows_for(r, "YoY growth", "Total assets")
    assert any("Acquired Bank" in n for n in yoy.loc[pd.Timestamp("2026-03-31"), "notes"])
    assert not any("Acquired Bank" in n for n in yoy.loc[pd.Timestamp("2026-06-30"), "notes"])
    # The bank's values are never changed.
    assert r["frames"]["bank"].at[q[-2], "total_assets"] == pytest.approx(1000 * 1.02**15 * 1.2)


def test_too_few_quarters_is_an_error():
    with pytest.raises(ValueError, match="Only 6 quarters"):
        analyze(rows=bank_rows(quarters=QUARTERS[:6]))


def test_analyze_tables_match_the_template():
    r = analyze()
    for name, df in r["tables"].items():
        assert list(df.columns) == tk.SHEETS[name], name
    assert set(r["summary"]) <= set(tk.SUMMARY_LABELS)
    wb = load_workbook(TEMPLATE)
    assert wb.sheetnames == [tk.SUMMARY_SHEET, *tk.SHEETS]
    for name, headers in tk.SHEETS.items():
        assert [c.value for c in wb[name][1] if c.value is not None] == headers
    labels = {wb[tk.SUMMARY_SHEET].cell(row=r, column=1).value for r in range(1, 40)}
    assert set(tk.SUMMARY_LABELS) <= labels


def test_fill_template_drops_the_internal_sheets_without_a_file(tmp_path):
    r = analyze()
    out = tmp_path / "out.xlsx"
    tk.fill_template(TEMPLATE, out, r["tables"], r["summary"])
    wb = load_workbook(out)
    assert "Internal benchmark" not in wb.sheetnames and "Mapping" not in wb.sheetnames
    assert wb["Bank metrics"].cell(row=13, column=1).value is not None  # 12 quarters
    assert wb["Bank metrics"].cell(row=14, column=1).value is None


# ---- internal balance sheet -------------------------------------------------------


def internal_rows(dates, start=100.0, growth=0.002):
    rows = []
    for i, d in enumerate(dates):
        for account, factor in [("Cash and due", 1.0), ("Loans - commercial", 5.0),
                                ("Allowance for losses", 0.1), ("Customer deposits", 6.0),
                                ("Misc", 1.0)]:  # fmt: skip
            rows.append(
                {"date": d, "account": account, "amount": start * factor * (1 + growth) ** i}
            )
    return pd.DataFrame(rows)


MAPPING = pd.DataFrame(
    [
        {"account": "Cash and due", "metric": "cash", "sign": 1, "note": ""},
        {"account": "Loans - commercial", "metric": "loans", "sign": 1, "note": ""},
        {"account": "Allowance for losses", "metric": "loans", "sign": -1, "note": "contra"},
        {"account": "Customer deposits", "metric": "deposits", "sign": 1, "note": ""},
    ]
)


def test_apply_mapping_signs_and_unmapped_accounts():
    wide, unmapped = tk.apply_mapping(internal_rows(["2026-06-24"], growth=0), MAPPING)
    assert wide.iloc[0]["loans"] == pytest.approx(490)  # 500 - 10
    assert unmapped == ["Misc"]
    bad = MAPPING.assign(metric=["cash", "loans", "loans", "savings"])
    with pytest.raises(ValueError, match="savings"):
        tk.apply_mapping(internal_rows(["2026-06-24"]), bad)


def test_total_loans_from_categories_when_no_total_account():
    no_total = MAPPING.assign(metric=["cash", "ci_loans", "residential_loans", "deposits"])
    wide, _ = tk.apply_mapping(internal_rows(["2026-06-24"], growth=0), no_total)
    assert wide.iloc[0]["loans"] == 490  # C&I 500 + "residential" 10 at sign -1
    weeks = pd.date_range("2025-06-04", "2026-09-23", freq="W-WED")
    r = tk.analyze_internal(internal_rows(weeks), no_total, h8_rows(), "SM")
    assert "Internal total loans" in set(r["methodology_rows"]["Item"])


def test_frequency():
    assert tk.frequency(pd.date_range("2026-01-07", periods=10, freq="W-WED"))[0] == "weekly"
    assert tk.frequency(pd.date_range("2026-01-31", periods=10, freq="ME"))[0] == "monthly"
    assert tk.frequency(QUARTERS)[1] == {"1-quarter growth": 1, "4-quarter growth": 4}


def test_internal_weekly_data_is_compared_week_for_week():
    weeks = pd.date_range("2025-06-04", "2026-09-23", freq="W-WED")
    r = tk.analyze_internal(internal_rows(weeks), MAPPING, h8_rows(), "SM")
    t = r["tables"]["Internal benchmark"]
    assert set(t["Measure"]) == {"13-week growth", "52-week growth", "Ratio"}
    row = t[(t["Measure"] == "13-week growth") & (t["Metric"] == "Total deposits")].iloc[-1]
    assert row["Internal"] == pytest.approx(1.002**13 - 1)
    assert row["Benchmark"] == pytest.approx(1.001**13 - 1)
    assert row["H.8 date"] == row["Date"]  # data on Wednesdays: the same week
    assert not row["Significant"]  # 13 weeks: shown, not assessed
    year = t[(t["Measure"] == "52-week growth") & (t["Metric"] == "Total deposits")].iloc[-1]
    assert year["Significant"] == (abs(year["Gap"]) >= tk.GROWTH_THRESHOLD)
    assert list(r["tables"]["Mapping"].columns) == tk.SHEETS["Mapping"]


def test_reconcile_flags_definition_differences():
    q = QUARTERS[-1]
    internal = pd.DataFrame({"deposits": [100.0, 150.0]}, index=[q, q - pd.Timedelta(days=7)])
    bank = pd.DataFrame({"deposits": [101.0]}, index=[q])
    out = tk.reconcile(internal, bank)
    assert len(out) == 1 and not out["flag"].iat[0]
    out = tk.reconcile(internal * 1.1, bank)
    assert out["flag"].iat[0]


def test_fill_template_keeps_internal_sheets_when_given(tmp_path):
    r = analyze()
    weeks = pd.date_range("2025-06-04", "2026-09-23", freq="W-WED")
    i = tk.analyze_internal(internal_rows(weeks), MAPPING, h8_rows(), "SM", r["frames"]["bank"])
    tables = {**r["tables"], **i["tables"]}
    tables["Sources & methodology"] = pd.concat(
        [tables["Sources & methodology"], i["methodology_rows"]], ignore_index=True
    )
    out = tmp_path / "out.xlsx"
    tk.fill_template(TEMPLATE, out, tables, r["summary"])
    wb = load_workbook(out)
    assert wb["Mapping"].cell(row=2, column=1).value == "Cash and due"
    assert wb["Internal benchmark"].cell(row=2, column=3).value is not None
