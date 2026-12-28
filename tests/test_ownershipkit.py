"""Tests for sandbox/ownershipkit.py: the N-PORT fund ownership rules.

The module runs inside the sandbox image, but it is plain pandas + openpyxl
(the same versions as here), so the rules are tested on the host with small
hand-made frames.
"""

import sys
from pathlib import Path

import pandas as pd
import pytest
from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "sandbox"))

import ownershipkit as ok  # noqa: E402

TEMPLATE = ROOT / "skills/asset-wealth-management/fund-ownership-analysis/template.xlsx"


def filing(adsh, series, date, accepted=None, kind="NPORT-P", line_count=100, name=None):
    return {
        "ADSH": adsh,
        "SERIES_ID": series,
        "SERIES_NAME": name or f"Fund {series}",
        "FILER_CIK": "0000000102",
        "FILER_NAME": "Trust " + series[0],
        "SUBMISSION_TYPE": kind,
        "REPORTED_DATE": date,
        "ACCEPTED": accepted or f"{date[:7]}-28 12:00",
        "LINE_COUNT": line_count,
    }


def line(adsh, shares, value=None, asset="Equity-common", payoff="Long", title="Twilio Inc",
         ticker=None, measure="Number of shares", pct=0.01, loan=False):  # fmt: skip
    return {
        "ADSH": adsh,
        "ISSUER_NAME": "Twilio Inc",
        "TICKER": ticker,
        "INVESTMENT_TITLE": title,
        "ASSET_TYPE": asset,
        "BALANCE_MEASURE": measure,
        "PAYOFF_PROFILE": payoff,
        "BALANCE": float(shares),
        "VALUE": float(value if value is not None else shares * 100),
        "PCT_NAV": pct,
        "CURRENCY": "USD",
        "ON_LOAN": loan,
    }


def prices(start="2025-01-01", end="2026-12-31", close=100.0, factor=1.0):
    days = pd.bdate_range(start, end)
    return pd.DataFrame(
        {
            "DATE": days,
            "CLOSE": close,
            "CLOSE_ADJUSTED": close * factor,
            "LOW": close * 0.98,
            "HIGH": close * 1.02,
        }
    )


def test_an_amendment_replaces_the_original():
    filings = pd.DataFrame(
        [
            filing("a1", "S1", "2026-03-31", "2026-05-01 10:00"),
            filing("a2", "S1", "2026-03-31", "2026-06-01 10:00", kind="NPORT-P_A"),
        ]
    )
    lines = pd.DataFrame([line("a1", 1000), line("a2", 1500)])
    chosen = ok.pick_filings(filings)
    assert list(chosen["adsh"]) == ["a2"] and bool(chosen["amended"].iat[0])
    positions = ok.fund_positions(lines, chosen)
    assert positions["shares"].tolist() == [1500]


def test_lines_of_one_filing_are_summed_and_shorts_and_debt_kept_apart():
    chosen = ok.pick_filings(pd.DataFrame([filing("a1", "S1", "2026-03-31")]))
    lines = pd.DataFrame(
        [
            line("a1", 600, loan=True),
            line("a1", 400),
            line("a1", -50, payoff="Short"),
            line("a1", 1_000_000, asset="Debt", measure="Principal amount"),
        ]
    )
    p = ok.fund_positions(lines, chosen).iloc[0]
    assert p["shares"] == 1000 and p["short_shares"] == 50 and p["lines"] == 3
    assert bool(p["on_loan"])


def test_a_filing_with_holdings_but_no_line_is_a_zero_and_one_without_holdings_is_left_out():
    filings = pd.DataFrame(
        [
            filing("a1", "S1", "2026-03-31"),
            filing("a2", "S2", "2026-03-31"),
            filing("a3", "S3", "2026-03-31", line_count=0),  # holdings not loaded yet
        ]
    )
    lines = pd.DataFrame([line("a1", 10)])
    p = ok.fund_positions(lines, ok.pick_filings(filings))
    assert dict(zip(p["series_id"], p["shares"], strict=True)) == {"S1": 10, "S2": 0}


def test_the_panel_takes_each_funds_latest_disclosure_within_three_months():
    filings = pd.DataFrame(
        [
            filing("a1", "S1", "2026-01-31"),
            filing("a2", "S1", "2026-04-30"),
            filing("b1", "S2", "2026-03-31"),
            filing("c1", "S3", "2025-12-31"),  # too old for 2026-03
        ]
    )
    lines = pd.DataFrame([line("a1", 100), line("a2", 120), line("b1", 300), line("c1", 50)])
    positions = ok.fund_positions(lines, ok.pick_filings(filings))
    panel = ok.asof_panel(positions, ["2026-03", "2026-04"])
    march = panel[panel["panel_month"] == pd.Period("2026-03")].set_index("series_id")
    assert march["shares"].to_dict() == {"S1": 100, "S2": 300}
    assert march["age"].to_dict() == {"S1": 2, "S2": 0}
    april = panel[panel["panel_month"] == pd.Period("2026-04")].set_index("series_id")
    assert april["shares"].to_dict() == {"S1": 120, "S2": 300}
    assert april["age"].to_dict() == {"S1": 0, "S2": 1}


def test_concentration_top_n_and_hhi():
    panel = pd.DataFrame(
        {
            "panel_month": pd.Period("2026-03"),
            "series_id": ["S1", "S2", "S3", "S4"],
            "shares": [50.0, 30.0, 20.0, 0.0],
            "value": [5000.0, 3000.0, 2000.0, 0.0],
            "age": [0, 1, 0, 0],
        }
    )
    row = ok.concentration(panel, top_n=2).iloc[0]
    assert row["funds"] == 3 and row["shares"] == 100
    assert row["top_n_share"] == pytest.approx(0.8)
    assert row["hhi"] == pytest.approx(50**2 + 30**2 + 20**2)
    assert row["fresh_share"] == pytest.approx(0.7)
    assert row["funds_reporting"] == 3  # S4 reported a zero this month


def test_changes_need_a_later_filing_to_be_an_exit():
    filings = pd.DataFrame(
        [
            filing("a1", "S1", "2025-12-31"),
            filing("a2", "S1", "2026-03-31"),  # filed, no Twilio line: exited
            filing("b1", "S2", "2025-12-31"),
            filing("b2", "S2", "2026-03-31"),
            filing("c1", "S3", "2025-12-31"),
            filing("c2", "S3", "2026-03-31"),
            filing("d1", "S4", "2025-12-31"),  # never filed again: stopped reporting
        ]
    )
    lines = pd.DataFrame(
        [
            line("a1", 100),
            line("b1", 100), line("b2", 150),
            line("c1", 100), line("c2", 100.5),
            line("d1", 70),
        ]
    )  # fmt: skip
    positions = ok.fund_positions(lines, ok.pick_filings(filings))
    changes = ok.classify_changes(positions)
    latest = changes[changes["month"] == pd.Period("2026-03")].set_index("series_id")["change"]
    assert latest.to_dict() == {"S1": "exited", "S2": "increased", "S3": "unchanged"}
    assert "S4" not in latest.index
    # S4 last reported 2025-12: by 2026-05 that is out of the 3-month window.
    stopped = ok.stopped_reporting(positions, "2026-05")
    assert stopped["series_id"].tolist() == ["S4"]
    # Within the window it is simply not stopped yet.
    assert ok.stopped_reporting(positions, "2026-02").empty


def test_a_new_position_and_zero_to_zero_is_dropped():
    filings = pd.DataFrame(
        [
            filing("a1", "S1", "2025-12-31"),
            filing("a2", "S1", "2026-03-31"),
            filing("a3", "S1", "2026-06-30"),
        ]
    )
    lines = pd.DataFrame([line("a3", 40)])
    changes = ok.classify_changes(ok.fund_positions(lines, ok.pick_filings(filings)))
    # The first disclosure (0) is not listed: nothing to compare and nothing held.
    assert changes["change"].tolist() == ["new"]
    assert changes["previous_date"].iat[0] == pd.Timestamp("2026-03-31")


def test_a_split_does_not_look_like_buying():
    filings = pd.DataFrame([filing("a1", "S1", "2025-12-31"), filing("a2", "S1", "2026-03-31")])
    lines = pd.DataFrame([line("a1", 100), line("a2", 200, value=200 * 50)])
    # A 2-for-1 split in February: before it, the adjusted close is half the close.
    before = prices("2025-12-01", "2026-01-31", close=100.0, factor=0.5)
    after = prices("2026-02-02", "2026-04-30", close=50.0)
    changes = ok.classify_changes(
        ok.fund_positions(lines, ok.pick_filings(filings)), pd.concat([before, after])
    )
    last = changes.iloc[-1]
    assert last["change"] == "unchanged" and last["split_factor"] == pytest.approx(2.0)


def test_unit_check_uses_the_days_range_and_flags_1000x():
    filings = pd.DataFrame(
        [filing(a, s, "2026-04-30") for a, s in [("a1", "S1"), ("a2", "S2"), ("a3", "S3")]]
    )
    # The day's range is 98-102 (close 100). An after-hours close would not matter.
    lines = pd.DataFrame(
        [
            line("a1", 1000, value=1000 * 99),  # inside the range
            line("a2", 1000, value=1000 * 0.1),  # a thousands slip
            line("a3", 1000, value=1000 * 130),  # off, not 1000x
        ]
    )
    units = ok.unit_check(lines, ok.pick_filings(filings), prices())
    assert units.set_index("adsh")["flag"].to_dict() == {"a1": "ok", "a2": "1000x", "a3": "outlier"}


def test_assign_class_by_ticker_then_title():
    lines = pd.DataFrame(
        [
            line("a", 1, ticker="GOOGL US", title="ALPHABET INC"),
            line("a", 1, title="ALPHABET INC CL C"),
            line("a", 1, title="ALPHABET INC CAP STK C"),
            line("a", 1, title="ALPHABET INC"),
        ]
    )
    patterns = {"GOOGL": ["CL A", "CLASS A"], "GOOG": ["CL C", "CLASS C", "CAP STK C"]}
    assert ok.assign_class(lines, patterns).tolist() == ["GOOGL", "GOOG", "GOOG", "unresolved"]


def test_edgar_url():
    assert (
        ok.edgar_url("0000102909", "0000102909-25-000353")
        == "https://www.sec.gov/Archives/edgar/data/102909/000010290925000353/"
    )


def sample_result(peers=False):
    filings = pd.DataFrame(
        [
            filing("a1", "S1", "2026-03-31"),
            filing("a2", "S1", "2026-06-30"),
            filing("b1", "S2", "2026-05-31"),
        ]
    )
    lines = pd.DataFrame([line("a1", 100), line("a2", 150), line("b1", 50)])
    return ok.analyze(lines, filings, prices(), top_n=20, months=4)


def test_analyze_builds_every_sheet_with_the_template_headers():
    result = sample_result()
    tables = result["tables"]
    for name, df in tables.items():
        assert list(df.columns) == ok.SHEETS[name], name
    monthly = tables["Monthly holdings"]
    assert monthly["Month"].tolist() == ["2026-03", "2026-04", "2026-05", "2026-06"]
    assert monthly["Fund-held shares"].tolist() == [100, 100, 150, 200]
    assert tables["Top holders"]["Fund"].tolist() == ["Fund S1", "Fund S2"]
    assert tables["Position changes"]["Change"].tolist() == ["increased"]
    assert result["summary"]["Funds holding"] == 2
    assert set(result["summary"]) <= set(ok.SUMMARY_LABELS)


def test_the_real_template_matches_the_sheets():
    wb = load_workbook(TEMPLATE)
    assert wb.sheetnames == ["Summary", *ok.SHEETS]
    for name, headers in ok.SHEETS.items():
        assert [c.value for c in wb[name][1] if c.value is not None] == headers
    labels = {wb["Summary"].cell(row=r, column=1).value for r in range(1, 40)}
    assert set(ok.SUMMARY_LABELS) <= labels


def test_fill_template_writes_rows_in_the_sample_style_and_drops_peers(tmp_path):
    result = sample_result()
    out = tmp_path / "out.xlsx"
    summary = {**result["summary"], "Ticker": "TWLO", "Notes": "test"}
    ok.fill_template(TEMPLATE, out, result["tables"], summary)
    wb = load_workbook(out)
    assert "Peer comparison" not in wb.sheetnames
    ws = wb["Top holders"]
    assert [ws.cell(row=r, column=2).value for r in (2, 3)] == ["Fund S1", "Fund S2"]
    shares_col = ok.SHEETS["Top holders"].index("Shares") + 1
    assert ws.cell(row=3, column=shares_col).number_format == "#,##0"
    assert ws.cell(row=4, column=2).value is None  # no leftover sample row
    rows = {wb["Summary"].cell(row=r, column=1).value: r for r in range(1, 40)}
    assert wb["Summary"].cell(row=rows["Ticker"], column=2).value == "TWLO"


def test_fill_template_keeps_peers_when_given(tmp_path):
    result = sample_result()
    tables = {**result["tables"], "Peer comparison": ok.peer_rows("OKTA", result)}
    out = tmp_path / "out.xlsx"
    ok.fill_template(TEMPLATE, out, tables, result["summary"])
    assert load_workbook(out)["Peer comparison"].cell(row=2, column=1).value == "OKTA"


def test_fill_template_refuses_mismatched_columns(tmp_path):
    result = sample_result()
    tables = dict(result["tables"])
    tables["Top holders"] = tables["Top holders"].rename(columns={"Shares": "Shares held"})
    with pytest.raises(ValueError, match="Shares"):
        ok.fill_template(TEMPLATE, tmp_path / "out.xlsx", tables, result["summary"])
    with pytest.raises(ValueError, match="Summary has no row"):
        ok.fill_template(TEMPLATE, tmp_path / "out.xlsx", result["tables"], {"Bogus": 1})
