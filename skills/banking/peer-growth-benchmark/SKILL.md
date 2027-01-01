---
name: peer-growth-benchmark
description: A bank's deposit and branch growth against similar-sized peers in the same footprint, or against peers you name.
summary: Compare a bank's deposit and branch growth over five years with similar-sized local competitors or peers you choose.
how_it_works:
  method: Uses the FDIC Summary of Deposits to compare the bank's deposit and branch growth with its peers' over the same five years.
  steps:
  - Identifies the bank.
  - Uses the peers you name, or picks the 5 banks closest in deposits among those with at least 10 branches in the bank's largest state.
  - 'Compares deposits and branches now and five years earlier: growth, compound annual growth and deposits per branch.'
  - Ranks the bank among its peers.
  - Delivers an indexed growth chart, a 5-year growth chart and a report.
  limitations:
  - Covers branch deposits only, not loans, earnings or the rest of the balance sheet.
  - Acquisitions add to growth, and the comparison does not adjust for them.
  - The data is annual (as of June 30).
title: Peer growth benchmark
order: 3
data:
- FDIC Summary of Deposits
deliverables:
- Report
- Indexed growth chart
- 5-year growth chart
inputs:
- name: bank
  label: Bank
  list: bank
  placeholder: Search banks
  required: true
- name: peers
  label: Peers
  list: bank
  multiple: true
  placeholder: 'Search banks (optional: chosen for you if blank)'
project_name: Peer benchmark – {bank}
prompt: 'Benchmark the deposit growth of {bank} against its peers. Peers: {peers}.'
---

Peer growth benchmark workflow. Follow these steps:
1. Find the bank's exact name with the bank_name dimension (ILIKE). If several match, pick the largest by branch deposits and say which.
2. Peers: the banks given ({peers}). If "(not given)", choose the 5 banks whose total branch deposits in the latest year are closest to the bank's, among banks with at least 10 branches in the bank's largest state (real local competitors, not banks with a token presence there). List the peers you chose and why.
3. For the bank and each peer: branch deposits and branch count in the latest year and five years earlier, 5-year growth (%), compound annual growth (%), and deposits per branch.
4. Save a line chart of branch deposits by year (indexed to 100 five years ago) for the bank and its peers, and a bar chart of 5-year growth.
5. Write outputs/{bank} peer growth benchmark.md with run_python: the peers and why, the comparison table, where the bank ranks among its peers, 2-3 observations, the method, with [n] citations and a ## Sources section at the end. To fix it, rewrite the file the same way, not with edit_document.
6. Answer as the workflow rules say: 3-5 one-sentence key findings.
