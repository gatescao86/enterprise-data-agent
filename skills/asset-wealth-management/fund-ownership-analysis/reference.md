## What N-PORT is, and what it is not

- **Who files it:** every registered fund (mutual funds, ETFs, closed-end funds, insurance separate accounts) files a monthly N-PORT. One fund is a *series* (`series_id`). The *registrant* (`filer_cik` / `filer_name`, e.g. "VANGUARD INDEX FUNDS") is a trust, not the adviser.
- **Public one month per fiscal quarter.**
  - A fund's report is public for only one month in each fiscal quarter, so any single calendar month shows about a third of the funds (about 6.5k in Mar/Jun/Sep/Dec, 2.5k–4k otherwise).
  - **Never total one calendar month.** ownershipkit builds each month from every fund's latest disclosure in the last 3 months (`asof_panel`), and `Age (months)` says how old each one is.
- **Not covered:** hedge funds, pensions, SMAs and bank trust accounts. It is fund ownership, not all institutional ownership.
- **Not in the data:** shares outstanding. Show ownership in shares and as a share of fund-held shares; never as a % of shares outstanding.
- **Timing:** `reported_date` is the month-end position date. `accepted` is when the filing reached the SEC; funds file 30–60+ days later. Show both. These are snapshots, not trades: they show no intra-month moves, no buying or selling dates, and no prices paid.

## The tables

`SNOWFLAKE_PUBLIC_DATA_FREE.PUBLIC_DATA_FREE.` prefixes every table:

- **`SEC_NPORT_FILING_INDEX`** (f): one row per filing.
  - `adsh`, `series_id`, `series_name`, `filer_cik`, `filer_name`.
  - `submission_type`: NPORT-P, or NPORT-P_A for an amendment, which **restates the whole report**.
  - `reported_date` is **TEXT** 'YYYY-MM-DD'; `timestamp_accepted`.
- **`SEC_NPORT_INVESTMENTS_INDEX`** (i): one row per holding line.
  - **Identifiers:** there is no CUSIP or FIGI, and `ticker` is mostly NULL. **`issuer_lei` is the key.** One LEI covers all of an issuer's share classes.
  - **The line:** `asset_type` (Equity-common, Debt, Derivative-equity, ...); `investment_balance` with `investment_balance_measure` (Number of shares / Principal amount / Number of contracts); `payoff_profile` Long/Short.
  - **Value:** `investment_value` (USD); `percent_of_fund_net_assets` (a fraction).
  - **Other:** `is_loan_by_fund`; `investment_currency`.
- **`STOCK_PRICE_TIMESERIES`:** `post-market_close` **includes after-hours trading**, so the unit check uses the day's `all-day_low` / `all-day_high`.

## SQL

Replace `<TICKER>`, `<LEI>`, `<START>` and `<END>` (dates as 'YYYY-MM-DD').
- `<END>` = the last day of the latest complete month.
- `<START>` = the first day of the month `lookback + 5` months before it. That covers the window, the 3-month panel, and one earlier disclosure to compare with.
- 24 months to 2026-06: START 2024-01-01, END 2026-06-30.

**A. Resolve the ticker to the issuer LEI** (and its share-class tickers):
```sql
SELECT i.issuer_lei, MODE(i.issuer_name) AS issuer_name, COUNT(*) AS lines,
       ARRAY_AGG(DISTINCT UPPER(SPLIT_PART(TRIM(i.ticker), ' ', 1))) AS tickers
FROM SNOWFLAKE_PUBLIC_DATA_FREE.PUBLIC_DATA_FREE.SEC_NPORT_INVESTMENTS_INDEX i
JOIN SNOWFLAKE_PUBLIC_DATA_FREE.PUBLIC_DATA_FREE.SEC_NPORT_FILING_INDEX f ON f.adsh = i.adsh
WHERE UPPER(SPLIT_PART(TRIM(i.ticker), ' ', 1)) = '<TICKER>' AND i.asset_type = 'Equity-common'
  AND f.reported_date >= TO_VARCHAR(DATEADD(month, -12, CURRENT_DATE), 'YYYY-MM-DD')
GROUP BY 1 ORDER BY lines DESC LIMIT 5
```
- Take the top non-NULL LEI and check that the issuer name matches the company.
- Then list the tickers on that LEI's equity lines: `GROUP BY UPPER(SPLIT_PART(TRIM(ticker), ' ', 1))`.
- **More than one class ticker** (Alphabet's GOOGL and GOOG share an LEI): pass `share_class='<TICKER>'` and `class_patterns`, e.g. `{"GOOGL": ["CL A", "CLASS A"], "GOOG": ["CL C", "CLASS C", "CAP STK C"]}`. Build the phrases from the titles you see.

**B. Latest complete month:** the newest month where at least 95% of filings have their holdings loaded.
```sql
WITH f AS (
  SELECT adsh, LEFT(reported_date, 7) AS month
  FROM SNOWFLAKE_PUBLIC_DATA_FREE.PUBLIC_DATA_FREE.SEC_NPORT_FILING_INDEX
  WHERE submission_type = 'NPORT-P'
    AND reported_date >= TO_VARCHAR(DATEADD(month, -12, CURRENT_DATE), 'YYYY-MM-DD')
), loaded AS (
  SELECT DISTINCT adsh FROM SNOWFLAKE_PUBLIC_DATA_FREE.PUBLIC_DATA_FREE.SEC_NPORT_INVESTMENTS_INDEX
  WHERE adsh IN (SELECT adsh FROM f)
)
SELECT f.month, COUNT(*) AS filings, COUNT(loaded.adsh) AS loaded,
       ROUND(COUNT(loaded.adsh) / COUNT(*), 3) AS loaded_share
FROM f LEFT JOIN loaded ON loaded.adsh = f.adsh
GROUP BY 1 ORDER BY 1 DESC
```

**C. Lines** (save as `<ticker>_lines`): every line of the issuer, all asset types; ownershipkit separates them.
```sql
SELECT i.adsh, i.issuer_name, i.ticker, i.investment_title, i.asset_type,
       i.investment_balance_measure AS balance_measure, i.payoff_profile,
       i.investment_balance AS balance, i.investment_value AS value,
       i.percent_of_fund_net_assets AS pct_nav, i.investment_currency AS currency,
       i.is_loan_by_fund AS on_loan
FROM SNOWFLAKE_PUBLIC_DATA_FREE.PUBLIC_DATA_FREE.SEC_NPORT_INVESTMENTS_INDEX i
JOIN SNOWFLAKE_PUBLIC_DATA_FREE.PUBLIC_DATA_FREE.SEC_NPORT_FILING_INDEX f ON f.adsh = i.adsh
WHERE i.issuer_lei = '<LEI>' AND f.reported_date BETWEEN '<START>' AND '<END>'
```

**D. Filings** (save as `<ticker>_filings`): every filing, originals and amendments, of the funds that held the stock.
- Includes the filings **without** the stock: an exit needs them.
- `line_count` = 0 means the holdings aren't loaded yet.
```sql
WITH held AS (
  SELECT DISTINCT f.series_id
  FROM SNOWFLAKE_PUBLIC_DATA_FREE.PUBLIC_DATA_FREE.SEC_NPORT_INVESTMENTS_INDEX i
  JOIN SNOWFLAKE_PUBLIC_DATA_FREE.PUBLIC_DATA_FREE.SEC_NPORT_FILING_INDEX f ON f.adsh = i.adsh
  WHERE i.issuer_lei = '<LEI>' AND f.reported_date BETWEEN '<START>' AND '<END>'
), fl AS (
  SELECT f.* FROM SNOWFLAKE_PUBLIC_DATA_FREE.PUBLIC_DATA_FREE.SEC_NPORT_FILING_INDEX f
  JOIN held ON held.series_id = f.series_id
  WHERE f.reported_date BETWEEN '<START>' AND '<END>'
), counts AS (
  SELECT adsh, COUNT(*) AS line_count
  FROM SNOWFLAKE_PUBLIC_DATA_FREE.PUBLIC_DATA_FREE.SEC_NPORT_INVESTMENTS_INDEX
  WHERE adsh IN (SELECT adsh FROM fl) GROUP BY adsh
)
SELECT fl.adsh, fl.series_id, fl.series_name, fl.filer_cik, fl.filer_name, fl.submission_type,
       TO_DATE(fl.reported_date) AS reported_date, fl.timestamp_accepted AS accepted,
       COALESCE(counts.line_count, 0) AS line_count
FROM fl LEFT JOIN counts ON counts.adsh = fl.adsh
```

**E. Prices** (save as `<ticker>_prices`): start a month before `<START>`.
```sql
SELECT date,
  MAX(IFF(variable = 'post-market_close', value, NULL)) AS close,
  MAX(IFF(variable = 'post-market_close_adjusted', value, NULL)) AS close_adjusted,
  MAX(IFF(variable = 'all-day_low', value, NULL)) AS low,
  MAX(IFF(variable = 'all-day_high', value, NULL)) AS high
FROM SNOWFLAKE_PUBLIC_DATA_FREE.PUBLIC_DATA_FREE.STOCK_PRICE_TIMESERIES
WHERE ticker = '<TICKER>' AND date BETWEEN DATEADD(month, -1, '<START>') AND '<END>'
GROUP BY date ORDER BY date
```

**F. Look-alike lines missed by the LEI.** Report the count; don't add them.
```sql
SELECT COALESCE(i.issuer_lei, '(none)') AS lei, i.asset_type, COUNT(*) AS lines,
       SUM(i.investment_balance) AS balance
FROM SNOWFLAKE_PUBLIC_DATA_FREE.PUBLIC_DATA_FREE.SEC_NPORT_INVESTMENTS_INDEX i
JOIN SNOWFLAKE_PUBLIC_DATA_FREE.PUBLIC_DATA_FREE.SEC_NPORT_FILING_INDEX f ON f.adsh = i.adsh
WHERE (i.issuer_name ILIKE '%<company name word>%' OR UPPER(SPLIT_PART(TRIM(i.ticker), ' ', 1)) = '<TICKER>')
  AND COALESCE(i.issuer_lei, '') <> '<LEI>'
  AND f.reported_date BETWEEN '<START>' AND '<END>'
GROUP BY ALL ORDER BY lines DESC
```

**Size limits:**
- A pull over 50,000 rows fails. TWLO's 24 months are about 6.5k lines and 10k filings.
- For a very widely held peer (e.g. a mega-cap), shorten that peer's window (a later `<START>`), and say so in the report and in Data quality.

## Python (the rules are in ownershipkit; don't re-implement them)

```python
import pandas as pd
from ownershipkit import analyze, fill_template, peer_rows, TEMPLATE
read = lambda name: pd.read_parquet(f"data/{name}.parquet")
r = analyze(read("twlo_lines"), read("twlo_filings"), read("twlo_prices"),
            top_n=20, months=24, latest_month="2026-06")
tables, summary = dict(r["tables"]), dict(r["summary"])
peers = [peer_rows("OKTA", analyze(read("okta_lines"), read("okta_filings"), read("okta_prices"),
                                   top_n=20, months=24, latest_month="2026-06"))]
if peers:
    tables["Peer comparison"] = pd.concat([peer_rows("TWLO", r), *peers])
extra = pd.DataFrame([["Look-alike lines with another or no LEI", "excluded", 49, "..."]],
                     columns=tables["Data quality & limitations"].columns)
tables["Data quality & limitations"] = pd.concat([tables["Data quality & limitations"], extra])
summary |= {"Ticker": "TWLO", "Issuer LEI": "5493004W8TRGD63APX93", "Notes": "..."}
fill_template(TEMPLATE, "outputs/TWLO fund ownership.xlsx", tables, summary)
```
- `r["frames"]` has the rows behind the tables (`panel`, `changes`, `positions`, `units`, `stopped`) for charts and checks.
- Each run_python call is a fresh process: save what later calls need to `data/` (e.g. `tables["Monthly holdings"].to_parquet("data/twlo_monthly.parquet")`).

**What analyze applies:**
1. **Pick filings:** per fund and month, the latest accepted filing. An amendment replaces its original.
2. **Positions:** a fund's long common shares on that filing, summing several lines.
   - A filing that has holdings but no line of the stock = 0 shares, which is the evidence for an exit.
   - Short shares, debt and converts, preferred and derivatives are counted in Data quality, never added.
3. **Monthly panel:** each month uses each fund's latest disclosure from the last 3 months. A fund missing from the panel is "not current", not an exit.
4. **Concentration:** top-N share of fund-held shares; HHI = Σ (% share)² across funds, from 0 to 10,000.
5. **Changes:** between a fund's consecutive disclosures, usually 3 months apart, on split-adjusted shares.
   - **new:** 0 → >0. **increased / reduced:** beyond ±1%. **unchanged:** within ±1%.
   - **exited:** >0 → 0, and only when the later filing exists.
   - **Stopped reporting:** a fund with no later filing (merged, liquidated or late). Listed, never an exit.
   - **Monthly New/Increased/Reduced/Exited:** counts for the funds that disclosed in that month.
6. **Data quality:**
   - implied price (value ÷ shares) vs the day's trading range ±10%, and possible 1000× unit slips;
   - duplicate lines; non-USD lines; % NAV out of range;
   - filings without holdings; stale (2-month-old) positions; split adjustments.
   - **Values are never changed:** flagged lines stay in the totals as filed, with a sensitivity total that excludes them.

## Outputs

- **Workbook sheets:**
  - **Summary.**
  - **Top holders:** in the latest month.
  - **Top registrants:** a trust, not the adviser.
  - **Position changes:** each current fund's latest change, largest first.
  - **Monthly holdings.**
  - **Peer comparison:** only with peers.
  - **Data quality & limitations.**
  - **Source filing references:** EDGAR URLs.
- **Charts** (save_chart; no dual axis):
  - fund-held shares by month (line);
  - funds holding by month (line);
  - top 10 holders (horizontal bars).
- **report.md:**
  1. **Executive summary:** 3–5 sentences with the latest month, funds holding, fund-held shares and their 24-month change, top-N share and HHI, and the biggest movers.
  2. **Historical positioning:** embed the chart PNGs, e.g. `![Fund-held shares](twlo_fund_shares.png)`, since the report sits in outputs/ beside them. Explain the rolling panel and the fresh share.
  3. **Largest holders:** a top-10 table with fund, registrant, shares, % of fund-held shares, reported date and age.
  4. **Notable changes:** new positions, exits and the largest increases or reductions, with dates. Say "between its <date> and <date> disclosures", never "bought" or "sold on". Take both dates from the same row of the changes (`previous_date`, `reported_date`); don't read them off neighbouring rows.
  5. **Concentration trends:** top-N share and HHI over time, and what drives them (e.g. index-fund weight).
  6. **Peer comparison** (if peers were given): funds holding, fund-held shares, top-N share and HHI, side by side.
  7. **Data quality and limitations:** from the sheet; coverage, the panel, timing, no shares outstanding.
  8. **Sources:** the EDGAR URLs of the filings cited, at least the top 10 holders.

## Reading the numbers

- **Fund-held shares** can move because funds report in different months. Check the `Fresh share` and `Funds reporting this month` columns before calling a move a trend. Quarter-end months carry the most fresh data.
- **Index funds** dominate holder lists. Say when a change follows an index event (a stock joining the S&P MidCap 400 brings many new ETF holders) rather than active buying. Only say so if the evidence is in the data: fund names, many index funds starting the same month.
- **Value columns** use each fund's own reported date and price, so their months mix prices. Prefer shares for trends.
