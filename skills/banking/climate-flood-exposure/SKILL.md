---
name: climate-flood-exposure
description: How much of a bank's deposit base sits in counties with frequent federal disasters or heavy flood insurance claims.
summary: Measure how much of a bank's deposit base sits in counties with frequent federal disasters or heavy flood insurance claims.
how_it_works:
  method: Overlays the bank's deposits by county with FEMA disaster declarations and National Flood Insurance Program (NFIP) claims since 2010.
  steps:
  - Identifies the bank and its branch deposits by county in the latest year.
  - Counts disaster declarations by type, and flood claims and amounts paid, in those counties since 2010.
  - Treats a county as high-exposure if it is in the top quarter of US counties by disaster count or by flood claims paid.
  - Reports the share of the bank's deposits in high-exposure counties, and the most exposed counties.
  - Delivers a disaster map, an exposure chart and a report.
  limitations:
  - Past events stand in for exposure; this is not a forward-looking climate risk model.
  - A disaster declaration reflects a federal decision, not the size of the damage, and flood claims cover insured properties only.
  - It measures where deposits are booked, not where the bank's loans or collateral are.
title: Climate & flood exposure
order: 6
data:
- FDIC Summary of Deposits
- FEMA disaster declarations
- NFIP flood claims
deliverables:
- Report
- Disaster map
- Exposure chart
inputs:
- name: bank
  label: Bank
  list: bank
  placeholder: Search banks
  required: true
project_name: Climate exposure – {bank}
prompt: Assess the climate and flood exposure of {bank}'s deposit base.
---

Climate & flood exposure workflow. Follow these steps:
1. Find the bank's exact name with the bank_name dimension (ILIKE). If several match, pick the largest by branch deposits and say which.
2. The bank's branch deposits by county in the latest year.
3. For those counties: major disaster declarations since 2010 (count distinct disasters, by type), and NFIP flood claims and amounts paid since 2010.
4. Share of the bank's deposits in high-exposure counties: counties in the top quarter of all US counties by disaster count, or by flood claims paid.
5. Save a county choropleth of disaster declarations since 2010 for the states where the bank has branches, and a bar chart of the bank's top 10 counties by deposits with their disaster counts.
6. Write outputs/{bank} climate and flood exposure.md with run_python: the share of deposits in high-exposure counties, a table of the most exposed counties (deposits, disasters, flood claims paid), the main hazard types, the method, with [n] citations and a ## Sources section at the end. To fix it, rewrite the file the same way, not with edit_document.
7. Answer as the workflow rules say: 3-5 one-sentence key findings.
