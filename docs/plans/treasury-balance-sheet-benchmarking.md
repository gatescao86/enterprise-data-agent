# Plan: Treasury Balance Sheet Benchmarking (Banking workflow)

**Status:** built on 2026-12-26 with the recommended decisions: a file picker in the workflow dialog (input `type: file`), and a shared `sandbox/templatekit.py`.
- One deviation: an internal file is compared, at its own frequency, with H.8's weekly level on the last Wednesday on or before each date, rather than with monthly H.8 levels.
- Quarter-over-quarter growth, and growth from a zero base or a base under 1% of assets, are shown but not assessed.

**Goal:** benchmark one bank's balance sheet against Federal Reserve H.8 industry data, and flag significant deviations in its trends.
- **Inputs:** bank name; benchmark group (default: the most suitable H.8 group); period (default 12 quarters); an optional internal balance sheet (CSV or Excel).
- **Data:** public data alone must work. An upload allows comparisons at a higher frequency than quarterly.

All facts below were verified with read-only queries on 2026-12-24.

## 1. What the data has

**Call Report:** `SNOWFLAKE_PUBLIC_DATA_FREE.PUBLIC_DATA_FREE.FINANCIAL_INSTITUTION_TIMESERIES`.
- Quarterly, 1984-03-31 to 2026-06-30. Values are in dollars.
- `id_rssd` is TEXT here; it joins to `FINANCIAL_INSTITUTION_ENTITIES.id_rssd` (a NUMBER) with `TRY_TO_NUMBER`.

| Metric | Call Report code(s) | UCB 2026-06-30 |
|---|---|---|
| Total assets | `ASSET` | $28.988B |
| Total deposits | `DEP` | $24.073B |
| Total loans | `LNLSGR` (gross, net of unearned income) | $19.987B |
| C&I loans | `LNCI` | $4.377B |
| CRE loans | `LNRECONS + LNREAG + LNREMULT + LNRENRES` | $10.035B |
| Residential real estate | `LNRERES` (includes home equity, `LNRELOC`) | $4.997B |
| Consumer loans | `LNCON` | $0.186B |
| Treasury & agency securities | `SCUS` (Treasuries + agency, including agency MBS) | $5.055B |
| Cash assets | `CHBAL` | $0.459B |
| Borrowings | `FREPP + OTHBRF` (FHLB advances, `OTHBFHLB`, are inside `OTHBRF`) | $1.160B |

- The CRE definition (construction + farmland + multifamily + nonfarm nonresidential) matches H.8's.
- `SUBND` (subordinated debt) is 0 for UCB. H.8 does not count it as borrowings.

**H.8:** `FINANCIAL_ECONOMIC_INDICATORS_ATTRIBUTES` / `_TIMESERIES`. Filter on `geo_id = 'country/USA'`; the release name is "H.8 Assets and Liabilities of Commercial Banks in the United States".
- **Code pattern:** `H8B<item>N<group><suffix>`.
- **Groups:** `CB` all commercial banks, `DM` domestically chartered, `LG` large domestic (top 25), `SM` small domestic, `FR` foreign-related.
- **Suffixes:**
  - `D_NSA`: weekly level, not seasonally adjusted. `A_SA`: weekly, seasonally adjusted.
  - `DM_NSA` / `AM_SA`: monthly.
  - `CMG_SA` / `CQG_SA` / `CAG_SA`: monthly, quarterly and annual growth.
- **Items:**

| Item | Code | Coverage |
|---|---|---|
| Total assets | 1151 | |
| Deposits | 1058 | |
| Loans and leases | 1020 | |
| C&I loans | 1023 | |
| CRE loans | 3219 | from 2004 |
| Residential real estate | 1221 | from 2004 |
| Consumer loans | 1029 | |
| Treasury & agency securities | 1003 | |
| Cash assets | 1048 | |
| Borrowings | 3094 | |

  The sub-items of CRE (1215–1218), residential, consumer and securities start in 2004, 2009 or 2015. Most other series start in 1985.
- **Dates and units:** weekly levels fall on Wednesdays, through 2026-09-23, in dollars (small-bank deposits on 2026-06-24, NSA: $5,584.99B).
- **Trap:** the growth series labelled "Percent" are **annualized fractions** (0.06 = 6%).

## 2. Findings that shape the method

1. **Six active banks are named "United Community Bank".** The right one is `id_rssd` 1017939, Greenville SC, FDIC cert 16889, $29.0B. The others range from $0.29B to $4.1B (Chatham IL; Raceland LA; Morganfield KY; Perham MN; Milford IA). Show the candidates; pick the largest only with a reason, or ask.
2. **H.8 levels have structural breaks.**
   - Groups are re-ranked once a year, and banks change charter, so a group's level can jump.
   - Only the Fed's growth series are break-adjusted.
   - **Size of the effect:** for small-bank deposits, year-over-year growth from levels was 4.1% in Q1 2024 against 2.1% break-adjusted. The gap narrows to about 0.1 points by 2026.
3. **UCB's benchmark is the small-bank group.** UCB ranks 68th among active commercial banks by assets at 2026-06-30, so it belongs in `SM`. H.8 covers commercial banks only: warn for savings banks.
4. **Acquisitions are recorded with predecessor category "Branch",** not "Bank" (`FINANCIAL_INSTITUTION_EVENTS`, `transformation_type = 'Charter Discontinued'`). UCB's:
   - Aquesta Bank, 2021-10-01
   - Reliant Bank, 2022-01-01
   - Progress Bank and Trust, 2023-01-03 (assets +7.8% that quarter)
   - The First National Bank of South Miami, 2023-07-01
   - American National Bank, 2025-05-01
   - Peach State Bank & Trust, 2026-08-01, after the latest Call Report
5. **The acquired banks' own Call Report history is not in the data.** So no pro forma (organic) growth: acquisition quarters are flagged, never adjusted.
6. **Different kinds of figures:** Call Report figures are quarter-end snapshots, not seasonally adjusted. H.8 has weekly and monthly figures, adjusted and unadjusted, and its growth series are based on averages.

## 3. Methodology

- **Identify the bank:** match the name with `ILIKE` among active banks, and list the candidates with city, state, cert and assets. Record `id_rssd` and the FDIC cert.
- **Choose the benchmark:** `LG` if the bank is in the top 25 domestically chartered commercial banks by assets, otherwise `SM`. The user may override. The report must say this is an aggregate benchmark, not a peer ranking.
- **Align dates:** for each quarter-end, use the H.8 weekly NSA level from the last Wednesday on or before it (0–6 days earlier), and show the date used.
- **Growth:**
  - **Year-over-year is the headline** (seasonality cancels).
  - **Bank:** Call Report year-over-year growth.
  - **Benchmark, main figure:** break-adjusted, compounded from the 12 monthly `CMG_SA` rates ending in the quarter-end month: Π(1 + g/12) − 1.
  - **Benchmark, also shown:** growth from the aligned levels. A gap of more than 1 point flags a break or timing effect.
  - **Quarter-over-quarter:** NSA for both sides, labelled as noisy.
  - **Never compare growth rates of different frequencies.**
- **Ratios:** loan-to-deposit, cash-to-assets, securities-to-assets, and the loan mix (C&I, CRE, residential and consumer as shares of loans), using aligned levels on both sides. Ratios hold up through group reshuffles.
- **Deviations:**
  - **Growth gap:** bank growth − benchmark growth, in percentage points. **Ratio gap:** bank ratio − benchmark ratio.
  - **Significant:** a year-over-year growth gap of at least 5 points, or a ratio gap past a per-metric threshold.
  - **Persistent:** the same sign for 3 or more quarters in a row.
  - Thresholds are documented and adjustable.
- **Interpretation rules:**
  - Describe what moved, not why, unless the data shows it: an acquisition flag is evidence.
  - No peer-ranking language against an aggregate.
- **Mergers:** flag acquisition quarters from the events table, and quarters where assets jump by more than 5% with no event ("possible structural change").
- **Missing data:**
  - A metric missing on either side is listed as unavailable, never filled in.
  - H.8 is revised and only the latest values exist, so give the as-of date.
  - H.8 weeks after the latest Call Report are context only.

## 4. Internal balance sheet (optional)

1. **Inspect** the columns, account names, dates and frequency.
2. **Propose a mapping** from accounts to the 12 metrics, with a sign column for contra accounts. Ask the user about ambiguous matches, listing the options.
3. **Save the confirmed mapping** with `save_to_project` as `balance sheet mapping.csv` (account, metric, sign, note). Later chats reuse the newest copy in `project/`. `save_to_project` never overwrites, so a revision is saved as `(2)`.
4. **Benchmark at the same frequency:** weekly against H.8 weekly NSA on the same Wednesdays; monthly against monthly NSA. Growth is measured over the same horizon (13-week, 52-week, 12-month).
5. **Reconcile** with the Call Report at each quarter-end in the file. A difference of more than 2% flags a definition mismatch (e.g. holding company vs bank only).

## 5. Architecture

The same pattern as `skills/asset-wealth-management/fund-ownership-analysis/`.

- **`skills/banking/treasury-balance-sheet-benchmark/`:**
  - **`SKILL.md`:** the playbook, ≤ 3000 characters; it becomes the project instructions.
  - **`reference.md`:** the methodology, the exact SQL and the report outline. `read_skill` returns it.
  - **`template.xlsx`:** sheets for Executive summary, Bank metrics, H.8 benchmark, Growth & deviations, Sources & methodology, and Mapping (with an upload only).
  - **Inputs:** `bank` (required); `benchmark_group` (blank = automatic); `quarters` (blank = 12); `balance_sheet` (`type: file`, optional).
- **`sandbox/treasurykit.py`:** pure pandas functions, unit-tested on the host:
  - `METRICS` (the Call Report ↔ H.8 table) and `h8_variables(group)`;
  - `align_to_quarter_ends`, `growth`, `ratios`, `deviations`, `merger_flags`;
  - `apply_mapping`, `align_internal`, `reconcile`;
  - `analyze(...)`, which returns the tables and the summary.
  - The Dockerfile copies it beside `chartkit`.
- **`sandbox/templatekit.py`:** `fill_template` and `cell_value`, moved from `ownershipkit`, which re-exports them.
- **File input in the workflow dialog:** inputs with `type: file` get a picker. After the project is created, the browser uploads the file with the existing `PUT /api/projects/{id}/files/{name}`, and the prompt names it. Frontend only: `IndustriesPage.tsx`, `App.tsx`, `api.ts`.
- **Semantic models:**
  - `economic_indicators.yaml`: an H.8 section with the code pattern, groups, units, growth as fractions, break-adjusted growth and Wednesday dates.
  - `financial_institutions.yaml`: the extra codes, and the "acquired banks are category Branch" note.
  - One verified query for each side.
- **No new tools, endpoints, agents or infrastructure.**

## 6. Validation with United Community Bank

- **Runs:**
  - End to end through the API: UCB with the defaults, which gives Q3 2023 – Q2 2026 against `SM`.
  - A second run with an obviously fake monthly balance sheet, to exercise mapping, confirmation, saving and same-frequency comparison.
- **Check against the source:**
  - independent SQL for the 2026-06-30 values in §1;
  - the loan-to-deposit ratio: 19.987 / 24.073 = 83.0%;
  - the H.8 small-bank deposit level for 2026-06-24 ($5,584.99B);
  - one break-adjusted year-over-year figure by hand.
- **Check the rules:**
  - aligned dates are Wednesdays 0–6 days before quarter-end;
  - both sides are in dollars;
  - no weekly growth sits next to quarterly growth;
  - the 2023-07-01 and 2025-05-01 acquisition quarters are flagged;
  - no peer-ranking language and no unsupported causes.
- **Tests:**
  - `tests/test_treasurykit.py`: alignment, growth (including compounding of fractional annualized rates), ratios, thresholds and persistence, merger flags, mapping with signs, reconciliation, template fill;
  - the skill-loading test;
  - the full pytest suite, ruff, tsc, oxlint;
  - clean up test data by exact id.
