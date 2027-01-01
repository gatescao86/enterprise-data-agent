---
name: branch-network-review
description: Where a bank's branches and deposits are, its share of each county, and how its footprint changed over five years.
summary: Map where a bank's branches and deposits are, its share of each local market, and how its footprint changed over five years.
how_it_works:
  method: Uses the FDIC Summary of Deposits, an annual census of deposits at every bank branch as of June 30, to measure the bank's footprint county by county.
  steps:
  - Identifies the bank (the largest one, if several share the name).
  - Covers the state you choose, or every state where the bank has branches.
  - Counts branches and deposits, and finds the top 10 counties with the bank's share of deposits and its rank in each.
  - Compares with five years earlier, including counties entered or left.
  - Delivers a county map, a deposit trend chart and a report.
  limitations:
  - Deposits are counted where banks book them, which may not be where customers live.
  - The data is annual (as of June 30), so recent changes may not show yet.
  - Covers FDIC-insured banks only; credit unions are not included.
title: Branch network review
order: 1
data:
- FDIC Summary of Deposits
deliverables:
- Report
- County map
- Deposits chart
inputs:
- name: bank
  label: Bank
  list: bank
  placeholder: Search banks
  required: true
- name: state
  label: State
  list: state
  placeholder: 'Search states (optional: all states if blank)'
project_name: Branch review – {bank}
prompt: 'Review the branch network of {bank}. State: {state}.'
---

Branch network review workflow. Follow these steps:
1. Find the bank's exact name with the bank_name dimension (ILIKE). If several banks match, pick the largest by branch deposits and say which one you picked.
2. Scope: the state given ({state}); if it is "(not given)", cover every state where the bank has branches.
3. Latest year (deposits are as of June 30): number of branches, total branch deposits, and the top 10 counties by the bank's deposits, with the bank's share of all branch deposits in each county and its rank there.
4. Five-year change: branches and deposits now vs five years earlier, and the counties it entered or left.
5. Save a county choropleth of the bank's deposits in scope (us-counties map), and a line chart of its total branch deposits by year since five years ago.
6. Write outputs/{bank} branch network review.md with run_python: a one-line summary, a table of the top counties (deposits, share, rank), the five-year change, 2-3 observations (concentration, growth, markets where its share is small), the method, with [n] citations and a ## Sources section at the end. To fix it, rewrite the file the same way, not with edit_document.
7. Answer as the workflow rules say: 3-5 one-sentence key findings.
