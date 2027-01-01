---
name: treasury-balance-sheet-benchmark
description: A bank's balance sheet (Call Report) against the Federal Reserve's H.8 aggregate for banks of its size, with significant and persistent deviations flagged, an Excel workbook and a cited report. Optionally benchmarks an uploaded internal balance sheet too.
summary: Benchmark a bank's balance sheet growth and mix against the Federal Reserve's aggregate for banks of its size, flagging significant and persistent deviations.
how_it_works:
  method: Compares the bank's quarterly Call Report balance sheet with the Federal Reserve's H.8 data for all commercial banks in its size group (small or large), on year-over-year growth and key ratios.
  steps:
  - 'Identifies the bank and its H.8 group: large if it is among the 25 largest commercial banks, otherwise small (or the group you choose).'
  - Lines up each quarter-end with the matching H.8 period and compares year-over-year growth in loans, deposits, securities, cash and assets, using H.8 growth adjusted for breaks in the series.
  - Compares balance sheet ratios such as loans to deposits, cash and securities as shares of assets, and the loan mix.
  - Flags a gap as significant (5 points or more on growth, or past a ratio's threshold) and persistent (significant in the same direction 3 quarters in a row).
  - Notes structural events, such as acquisitions, that explain jumps.
  - Optionally benchmarks an internal balance sheet you upload, once you confirm how its lines map.
  - Delivers an Excel workbook, two charts and a report.
  limitations:
  - H.8 is an aggregate of all commercial banks in the group, not a peer group, so the bank is not ranked against it.
  - H.8 leaves out savings institutions and is revised over time; only its latest values are used.
  - Call Report figures are quarter-end snapshots, while H.8 is built from weekly data.
  - It describes what moved, not why, unless the data shows a cause such as an acquisition.
title: Treasury balance sheet benchmark
order: 7
data:
- Call Reports
- Federal Reserve H.8
deliverables:
- Excel workbook
- Report
- Growth chart
- Loan-to-deposit chart
inputs:
- name: bank
  label: Bank
  list: bank
  placeholder: Search banks
  required: true
- name: balance_sheet
  label: Internal balance sheet
  type: file
  placeholder: 'CSV or Excel (optional)'
- name: benchmark_group
  label: H.8 group
  options: [Auto, SM, LG]
  default: Auto
  advanced: true
- name: quarters
  label: Quarters
  options: [8, 12, 20]
  default: 12
  advanced: true
schedule_hint: {frequency: quarterly, day: 15, time: "08:00"}
project_name: Balance sheet benchmark – {bank}
prompt: 'Benchmark the balance sheet of {bank} against the Federal Reserve H.8. H.8 group: {benchmark_group}. Quarters: {quarters}. Internal balance sheet: {balance_sheet}.'
---

Treasury balance sheet benchmark (Call Report vs Federal Reserve H.8). Bank: {bank}. H.8 group: {benchmark_group} (chosen for you if "Auto" or "(not given)"). Quarters: {quarters} (12 if "(not given)"). Internal balance sheet: {balance_sheet}.
1. First call read_skill("treasury-balance-sheet-benchmark"). Its Reference has the method, the exact SQL (A to E), the mapping flow and the outputs. Follow it; don't improvise the rules.
2. Find the bank (SQL A). If several active banks match, list them with city, state, cert and assets; pick the largest only if the name clearly means it, and say so. Warn if it is not a commercial bank (H.8 covers commercial banks only).
3. Group: the one given (SM or LG), else rank the bank (SQL B): top 25 = LG, otherwise SM. The report says it is an aggregate benchmark, not a peer group.
4. Save datasets with run_sql(save_as=...): bank (C), h8 (D) and events (E).
5. In run_python, use treasurykit.analyze(). Print the summary, the latest quarter's deviations and the methodology's data-quality rows, and check them before going on.
6. Internal balance sheet: only if one was uploaded (project/ or uploads/) or a mapping exists. Follow the Reference's mapping flow: propose a mapping, ask the user to confirm it and stop until they do, then save it with save_to_project and run analyze_internal().
7. Fill the template with fill_template() as outputs/{bank} balance sheet benchmark.xlsx.
8. Save two charts with save_chart: year-over-year growth, bank vs benchmark, for loans and deposits (one chart, 4 lines), and the loan-to-deposit ratio, bank vs benchmark.
9. Write outputs/{bank} balance sheet benchmark.md with run_python (outline in the Reference); to fix it, rewrite the file the same way, not with edit_document.
10. Answer as the workflow rules say: 3-5 one-sentence key findings. Cover the significant deviations and structure changes. Describe what moved, never why, unless the data shows it (an acquisition flag does). Never rank the bank against H.8: it is an aggregate.
