## Data

- **Call Report:** `SNOWFLAKE_PUBLIC_DATA_FREE.PUBLIC_DATA_FREE.FINANCIAL_INSTITUTION_TIMESERIES`. One row per (id_rssd, variable, quarter-end date). `id_rssd` is TEXT here (a number in ENTITIES). Values in USD. Quarter-end snapshots, not seasonally adjusted.
- **H.8:** `FINANCIAL_ECONOMIC_INDICATORS_TIMESERIES` with `geo_id = 'country/USA'`. Codes `H8B<item>N<group><suffix>`.
  - Groups: `LG` = 25 largest domestically chartered commercial banks, `SM` = all other domestically chartered, `DM` = all domestic, `CB` = all commercial banks.
  - `D_NSA` = weekly level, not seasonally adjusted, in USD, dated Wednesdays. `CMG_SA` = monthly growth, seasonally adjusted, **break-adjusted**, as an annualized **fraction** (0.06 = 6%; simple monthly change × 12).
  - H.8 is revised and only the latest values are in the data. Its levels jump when banks move between groups (annual re-ranking, charter changes): only the growth series remove those breaks.
- **Structure changes:** `FINANCIAL_INSTITUTION_EVENTS`. An acquired bank shows as `transformation_type = 'Charter Discontinued'` with the buyer as successor, and its category is usually 'Branch'. The acquired banks' own histories are not in the data, so no pro forma growth.

## Metrics (treasurykit.METRICS)

| Metric | Call Report | H.8 item |
|---|---|---|
| Total assets | ASSET | 1151 |
| Total deposits | DEP | 1058 |
| Total loans | LNLSGR (gross: before the allowance) | 1020 |
| C&I loans | LNCI | 1023 |
| CRE loans | LNRECONS + LNREAG + LNREMULT + LNRENRES | 3219 |
| Residential real estate loans | LNRERES | 1221 |
| Consumer loans | LNCON | 1029 |
| Treasury & agency securities | SCUS (includes agency MBS) | 1003 |
| Cash assets | CHBAL | 1048 |
| Borrowings | FREPP + OTHBRF | 3094 |

Ratios: loan-to-deposit, cash-to-assets, securities-to-assets, and C&I, CRE, residential and consumer shares of loans.

## Method (treasurykit.analyze; don't recompute by hand)

- **Dates:** each quarter-end against H.8's last Wednesday on or before it (0-6 days); the H.8 date is shown.
- **Year-over-year growth is the headline.** Bank: Call Report levels. Benchmark: the 12 monthly break-adjusted rates ending in the quarter-end month, compounded: prod(1 + g/12) - 1. Level-based benchmark growth is shown too; a difference over 1 point is noted as a break or timing effect.
- **Quarter-over-quarter:** unadjusted on both sides; shown, never assessed.
- **Significant:** a year-over-year gap of 5 points or more, or a ratio gap past its threshold (loan-to-deposit 10 points, cash 2, securities 5, loan shares 10). **Persistent:** significant with the same sign 3 quarters in a row.
- **Not assessed:** growth from a zero base or a base under 1% of assets.
- **Structure changes** are flagged, never adjusted: event quarters, and asset jumps over 5% in a quarter with no event ("possible structural change"). Growth spanning one says so.
- **Missing data stays missing.** Events after the latest quarter are listed as context.

## SQL (replace the {placeholders}; T = SNOWFLAKE_PUBLIC_DATA_FREE.PUBLIC_DATA_FREE)

A. Find the bank:
```sql
WITH latest AS (SELECT MAX(date) d FROM T.FINANCIAL_INSTITUTION_TIMESERIES
                WHERE variable = 'ASSET' AND date >= DATEADD(year, -1, CURRENT_DATE))
SELECT i.id_rssd, i.name, i.fdic_cert, i.city, i.state_abbreviation, i.charter_type,
       i.entity_type, t.date, t.value AS total_assets
FROM T.FINANCIAL_INSTITUTION_ENTITIES i
JOIN T.FINANCIAL_INSTITUTION_TIMESERIES t
  ON TRY_TO_NUMBER(t.id_rssd) = i.id_rssd AND t.variable = 'ASSET' AND t.date = (SELECT d FROM latest)
WHERE i.is_active AND i.name ILIKE '%{bank}%'
ORDER BY total_assets DESC
```

B. Rank by assets among active commercial banks (top 25 = LG):
```sql
SELECT COUNT(*) + 1 AS rank_by_assets
FROM T.FINANCIAL_INSTITUTION_TIMESERIES t
JOIN T.FINANCIAL_INSTITUTION_ENTITIES i ON i.id_rssd = TRY_TO_NUMBER(t.id_rssd)
WHERE t.variable = 'ASSET' AND t.date = '{latest_date}' AND i.is_active
  AND i.charter_type = 'Commercial Bank'
  AND t.value > (SELECT value FROM T.FINANCIAL_INSTITUTION_TIMESERIES
                 WHERE id_rssd = '{id_rssd}' AND variable = 'ASSET' AND date = '{latest_date}')
```

C. Bank rows (save_as="bank"; {quarters} + 6 quarters back):
```sql
SELECT date, variable, value FROM T.FINANCIAL_INSTITUTION_TIMESERIES
WHERE id_rssd = '{id_rssd}' AND date >= DATEADD(quarter, -({quarters} + 6), CURRENT_DATE)
  AND variable IN ('ASSET','DEP','LNLSGR','LNCI','LNRECONS','LNREAG','LNREMULT','LNRENRES',
                   'LNRERES','LNCON','SCUS','CHBAL','FREPP','OTHBRF')
ORDER BY date, variable
```

D. H.8 rows (save_as="h8"; {group} = LG or SM; 10 more quarters for the growth window):
```sql
SELECT variable, date, value FROM T.FINANCIAL_ECONOMIC_INDICATORS_TIMESERIES
WHERE geo_id = 'country/USA' AND date >= DATEADD(quarter, -({quarters} + 10), CURRENT_DATE)
  AND REGEXP_LIKE(variable,
      'H8B(1151|1058|1020|1023|3219|1221|1029|1003|1048|3094)N{group}(D_NSA|CMG_SA)')
ORDER BY variable, date
```

E. Structure changes (save_as="events"):
```sql
SELECT transaction_date, name_predecessor, category_predecessor, transformation_type
FROM T.FINANCIAL_INSTITUTION_EVENTS
WHERE id_rssd_successor = {id_rssd} AND transformation_type = 'Charter Discontinued'
  AND transaction_date >= DATEADD(quarter, -({quarters} + 6), CURRENT_DATE)
ORDER BY transaction_date
```

## Python

```python
import pandas as pd, treasurykit as tk
r = tk.analyze(pd.read_parquet("data/bank.parquet"), pd.read_parquet("data/h8.parquet"),
               pd.read_parquet("data/events.parquet"), group="SM", quarters=12,
               bank_info={"name": ..., "id_rssd": ..., "fdic_cert": ..., "charter": ...})
# r["tables"]: the sheets; r["summary"]: Executive summary cells (add "Notes");
# r["frames"]: bank, benchmark, benchmark_yoy_adjusted, deviations, structure_changes
tk.fill_template(tk.TEMPLATE, "outputs/<bank> balance sheet benchmark.xlsx", r["tables"], r["summary"])
```

## Internal balance sheet (only when uploaded)

1. Read the file from project/ (or uploads/). Find the date, account and amount columns; wide files (one column per date or per account) become long rows: date, account, amount. Print the accounts, dates and frequency.
2. If project/ has a `balance sheet mapping*.csv`, reuse the newest (highest number) and say so; only ask about accounts it doesn't cover.
3. Otherwise propose a mapping table (account, metric, sign, note). metric is a METRICS key (total_assets, deposits, loans, ci_loans, cre_loans, residential_loans, consumer_loans, treasury_agency, cash, borrowings) or ignore; sign -1 only for an account that reduces the metric as the Call Report defines it (e.g. unearned income on loans). The allowance for credit losses is ignore (Call Report and H.8 loans are gross); so are fed funds sold (not cash assets), premises and other assets or liabilities. With no total loans account, map the loan categories and analyze_internal sums them as a lower bound. List ambiguous accounts with the options. **Ask the user to confirm or correct it, and stop until they answer.**
4. Once confirmed, write the CSV in outputs/ and save it with save_to_project as `balance sheet mapping.csv` (a revision is saved with a number; that's fine).
5. `i = tk.analyze_internal(long_rows, mapping, h8_rows, group, r["frames"]["bank"])`. Add `i["tables"]` to the tables and append `i["methodology_rows"]` to "Sources & methodology" before fill_template. Internal growth is compared over the same horizon as H.8 (13 and 52 weeks, 3 and 12 months, or 1 and 4 quarters), never across frequencies. Significant: the year-over-year horizon (52 weeks, 12 months, 4 quarters) with a gap of 5 points or more, or a ratio past its threshold; the short horizon is shown, not assessed. Reconciliation differences over 2% against the Call Report suggest a definition difference (e.g. holding company vs bank).

## Report outline (outputs/<bank> balance sheet benchmark.md)

1. Executive summary (3-5 sentences): the bank, group, period, the main significant and persistent deviations.
2. Balance sheet composition vs H.8: the latest quarter's ratios, bank vs benchmark.
3. Growth vs H.8: a table of year-over-year growth for the latest quarter, with the charts.
4. Deviations: significant and persistent ones, quarter by quarter, in plain words.
5. Structure changes: acquisitions by quarter and which growth figures they affect.
6. Internal balance sheet (only if uploaded): mapping summary, reconciliation, deviations.
7. Method and limitations: the alignment, break-adjusted growth, thresholds, H.8 as an aggregate of commercial banks (no savings institutions), revisions, quarter-end snapshots vs weekly data.
8. Sources: Call Report (FFIEC, via the Snowflake public dataset, id_rssd), Federal Reserve H.8 release with the latest week used.

**Wording:** "grew faster than the small-bank aggregate", never "outperformed peers" or a rank. Describe what moved, not why; an acquisition flag is evidence, a guess is not. Gaps are in percentage points.
