---
name: expansion-market-screener
description: Counties in a state with growing population and income but few bank branches per resident, ranked as expansion candidates.
summary: Rank counties in a state with growing population and income but few bank branches per resident as candidates for expansion.
how_it_works:
  method: Combines Census population and income data with FDIC branch counts to score each county on growth and on how few branches serve its residents.
  steps:
  - Gathers each county's population and median household income, now and five years earlier, and its branches and branch deposits.
  - Computes population growth, income growth, residents per branch and deposits per resident.
  - Scores counties of more than 25,000 people by averaging their percentile ranks on population growth, income growth and residents per branch.
  - Delivers a county score map and a report on the top 10 counties.
  limitations:
  - 'A simple screen to shortlist markets, not a full market study: it does not weigh competitors'' strength, digital banking or the local economy.'
  - Census figures are 5-year estimates, so they lag and smooth recent changes.
  - Counties of 25,000 people or fewer are left out.
title: Expansion market screener
order: 5
data:
- Census ACS
- FDIC Summary of Deposits
deliverables:
- Report
- County score map
inputs:
- name: state
  label: State
  list: state
  placeholder: Search states
  required: true
project_name: Expansion screener – {state}
prompt: Screen counties in {state} for branch expansion opportunities.
---

Expansion market screener workflow. Follow these steps:
1. For every county in {state}: population and median household income from the latest ACS 5-year data, and five years earlier; branch count and total branch deposits in the latest FDIC year.
2. Compute population growth (%), income growth (%), residents per branch, and deposits per resident.
3. Rank counties with population above 25,000 by a simple score: the average of their percentile ranks on population growth, income growth and residents per branch. Explain the score in one sentence.
4. Save a county choropleth of the score for {state} (us-counties map, filtered to the state).
5. Write outputs/{state} expansion market screen.md with run_python: the top 10 counties in a table (population, growth, income, residents per branch, score), the score explained, 2-3 observations, the main caveat, with [n] citations and a ## Sources section at the end. To fix it, rewrite the file the same way, not with edit_document.
6. Answer as the workflow rules say: 3-5 one-sentence key findings.
