---
name: mortgage-lending-footprint
description: A lender's mortgage applications, originations and denial rates by county in a state, compared with the whole market.
summary: Show where a lender makes mortgage loans across a state, with its market share and denial rates by county against the whole market.
how_it_works:
  method: Uses Home Mortgage Disclosure Act (HMDA) data, which records nearly every US mortgage application, to profile the lender county by county.
  steps:
  - Identifies the lender in the latest HMDA year.
  - Counts its applications, loans made and denial rate in each county, against the whole market's denial rate.
  - Finds its share of loans made and its top 10 counties.
  - If the lender is also an FDIC-insured bank, compares where it lends with where it has branches.
  - Delivers a county map of its loans and a report.
  limitations:
  - HMDA data is published about a year after the fact.
  - Loans bought from other lenders are left out of application counts and denial rates.
  - Differences in denial rates can reflect the mix of applicants and products; on their own they are not evidence of unfair lending.
title: Mortgage lending footprint
order: 4
data:
- HMDA mortgage applications
- FDIC Summary of Deposits
deliverables:
- Report
- County originations map
inputs:
- name: lender
  label: Lender
  list: lender
  placeholder: Search mortgage lenders
  required: true
- name: state
  label: State
  list: state
  placeholder: Search states
  required: true
project_name: Mortgage footprint – {lender}
prompt: Review the mortgage lending footprint of {lender} in {state}.
---

Mortgage lending footprint workflow. Follow these steps:
1. Use the latest HMDA year. Find the lender with the lender_name dimension (ILIKE) and use its lender_lei from then on. If several match, list them and pick the one with the most applications.
2. In {state}, by county: the lender's applications, originations and denial rate, and the whole market's denial rate. Leave purchased loans out of application counts and denial rates.
3. The lender's share of originations in each county, and its top 10 counties by originations.
4. If the lender is also an FDIC bank, compare: counties where it lends but has no branch, and counties where it has branches but lends little.
5. Save a county choropleth of the lender's originations in {state} (us-counties map, filtered to the state).
6. Write outputs/{lender} mortgage lending footprint.md with run_python: totals and the statewide denial rate vs the market, the top-10 county table, the branch vs lending comparison if there was one, the method, with [n] citations and a ## Sources section at the end. To fix it, rewrite the file the same way, not with edit_document.
7. Answer as the workflow rules say: 3-5 one-sentence key findings.
