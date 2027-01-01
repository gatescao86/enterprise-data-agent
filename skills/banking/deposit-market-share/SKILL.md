---
name: deposit-market-share
description: Who holds the deposits in a state or county, how concentrated the market is (HHI), and who gained or lost share over five years.
summary: Rank who holds the deposits in a state or county, measure how concentrated the market is, and show who gained or lost share over five years.
how_it_works:
  method: Uses the FDIC Summary of Deposits to total branch deposits in the market by banking group (the holding company, or the bank if it has none).
  steps:
  - 'Defines the market: the county you name, or the whole state.'
  - Ranks the top 10 groups by deposits, with their share and branch count.
  - 'Measures concentration with the Herfindahl-Hirschman Index (HHI): below 1,000 is unconcentrated, 1,000-1,800 moderately concentrated, above 1,800 highly concentrated.'
  - Compares each top group's share with five years earlier.
  - Delivers a market share chart, a share trend chart and a report.
  limitations:
  - Deposits are counted where branches book them; a bank that books online or national deposits at one office can look larger in that market.
  - The data is annual (as of June 30), and credit unions are not included.
  - The HHI here is a screening measure, not a regulatory merger analysis.
title: Deposit market share
order: 2
data:
- FDIC Summary of Deposits
deliverables:
- Report
- Market share chart
- Share trend chart
inputs:
- name: state
  label: State
  list: state
  placeholder: Search states
  required: true
- name: county
  label: County
  list: county
  depends_on: state
  placeholder: 'Search counties (optional: whole state if blank)'
project_name: Deposit market share – {state}
prompt: 'Analyze deposit market share in {state}. County: {county}.'
---

Deposit market share workflow. Follow these steps:
1. The market is the county given ({county}) in {state}; if the county is "(not given)", the market is the whole state. Find the geo_id(s) first.
2. Rank banking groups by branch deposits in the latest year, using COALESCE(holding_company_name, institution_name) as the group. Show the top 10 with deposits, share, and branch count.
3. Concentration: HHI = sum of squared percentage shares over all groups in the market. Say what it means (below 1,000 unconcentrated, 1,000-1,800 moderate, above 1,800 highly concentrated).
4. Five-year change: each top-10 group's share now vs five years earlier, in percentage points; total market deposits then and now.
5. Save a horizontal bar chart of the top 10 shares, and a line chart of the top 5 groups' shares by year over the five years.
6. Write outputs/{state} deposit market share.md with run_python: market size and HHI, the top-10 table, the biggest share gainers and losers, the method (HHI bands), with [n] citations and a ## Sources section at the end. To fix it, rewrite the file the same way, not with edit_document.
7. Answer as the workflow rules say: 3-5 one-sentence key findings.
