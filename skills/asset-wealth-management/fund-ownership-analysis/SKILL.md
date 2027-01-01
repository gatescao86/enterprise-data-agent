---
name: fund-ownership-analysis
description: Which mutual funds and ETFs own a stock, how their positions changed month by month, how concentrated fund ownership is, and how it compares with peers (SEC Form N-PORT), with an Excel workbook and a cited report.
summary: Track which mutual funds and ETFs own a stock, how their positions changed month by month, and how concentrated that ownership is.
how_it_works:
  method: Builds a monthly picture of registered-fund holdings from SEC Form N-PORT filings, using each fund's most recent disclosure, then measures how holdings changed and how concentrated they are, alone and against any peers you name.
  steps:
  - Identifies the company and the share class behind the ticker.
  - Finds the latest month with complete filings.
  - For each month in the lookback, combines every fund's latest disclosure from the prior three months into one holdings snapshot.
  - Ranks the largest holders and the biggest position increases and decreases.
  - 'Measures concentration: the top holders'' share of fund-held shares, and the Herfindahl-Hirschman Index (HHI).'
  - Compares with peer stocks if you name them, and delivers an Excel workbook, charts and a report that cites the filings.
  limitations:
  - Covers registered funds only (mutual funds, ETFs, closed-end funds), not hedge funds, pensions or other institutions.
  - Positions are month-end snapshots filed 30-60 or more days later. They show holdings, not trades.
  - Each month blends disclosures up to three months old, so a fund missing from a month has not necessarily sold out.
  - Questionable filing lines are flagged and kept as filed, with a total that leaves them out for comparison.
title: Fund ownership (N-PORT)
order: 1
data:
- SEC Form N-PORT
- Stock prices
deliverables:
- Excel workbook
- Report
- 3 charts
inputs:
- name: ticker
  label: Ticker
  list: ticker
  placeholder: Search tickers or companies
  required: true
- name: lookback_months
  label: Lookback (months)
  options: [12, 24, 36]
  default: 24
  advanced: true
- name: peers
  label: Peer tickers
  list: ticker
  multiple: true
  placeholder: 'Search tickers (optional, up to 5)'
- name: top_n
  label: Top holders
  options: [10, 20, 50]
  default: 20
  advanced: true
schedule_hint: {frequency: monthly, day: 1, time: "09:00"}
project_name: Fund ownership – {ticker}
prompt: 'Analyze registered-fund ownership of {ticker} from N-PORT. Lookback: {lookback_months} months. Peers: {peers}. Top holders: {top_n}.'
---

Fund ownership workflow (SEC Form N-PORT). Ticker: {ticker}. Lookback: {lookback_months} months (24 if "(not given)"). Peers: {peers}. Top holders: {top_n} (20 if "(not given)").
1. First call read_skill("fund-ownership-analysis"). Its Reference has the method, the exact SQL (A to F) and the outputs. Follow it; don't improvise the rules.
2. Resolve {ticker} to its issuer LEI (SQL A). If the LEI has several share-class tickers, analyze only {ticker}'s class and say so. If no LEI is found, stop and say why.
3. Find the latest complete month (SQL B). Note later months that are filed but not loaded yet.
4. Save datasets with run_sql(save_as=...): lines (C), filings (D) and prices (E) for {ticker}, then the same for each peer. Count look-alike lines with another or no LEI (F).
5. In run_python, use ownershipkit: analyze() for {ticker} and each peer, with latest_month. Print the summary, the top 10 holders, the monthly table and the data-quality table, and check them before going on.
6. Fill the Excel template with fill_template() as outputs/{ticker} fund ownership.xlsx. Add Ticker, Issuer LEI and Notes to the summary, SQL F's count as a data-quality row, and Peer comparison only if peers were given.
7. Save three charts with save_chart: fund-held shares by month, funds holding by month (a separate chart), and the top 10 holders as horizontal bars.
8. Write outputs/{ticker} fund ownership report.md with run_python (outline in the Reference); to fix it, rewrite the file the same way, not with edit_document. Cite filings with their EDGAR URLs.
9. Answer as the workflow rules say: 3-5 one-sentence key findings. Cover the largest holders, biggest changes and concentration. The report (not the chat) always says: registered funds only; each month is a rolling 3-month panel of fund disclosures; positions are month-end snapshots filed 30-60+ days later, not trades.
