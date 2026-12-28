---
name: research-review
description: The clinical trial landscape and what the published research says about a treatment, condition or mechanism, with sources.
summary: Synthesize biomedical literature and clinical trial evidence on a research topic, identifying key findings, emerging trends and evidence gaps.
how_it_works:
  method: Combines the ClinicalTrials.gov registry, which shows how much research is under way and who runs it, with open-access papers from PubMed Central, which show what the evidence says so far.
  steps:
  - Scopes the topic to the conditions and treatments it covers, and says which terms were used.
  - 'Maps the trial landscape: trials by phase and status, new trials per year over the last 10 years, the leading sponsors, and how often completed trials post results.'
  - Picks the most relevant active phase 2-3 trials and reviews their primary outcomes.
  - Searches the literature from several angles (efficacy, safety, mechanism and your focus) and keeps the most relevant papers.
  - Writes a review with an executive summary, the key trials, cited findings, and gaps and open questions.
  limitations:
  - Trials appear as their sponsors registered them; entries can be incomplete or out of date.
  - Only open-access papers are searched, and findings come from search excerpts, not a full reading of each paper.
  - It orients research; it is not a systematic review or meta-analysis.
title: Research review
order: 1
data:
- ClinicalTrials.gov
- PubMed Central
deliverables:
- Research review
- 2 charts
inputs:
- name: topic
  label: Topic
  placeholder: GLP-1 receptor agonists for obesity
  required: true
- name: focus
  label: Focus
  placeholder: Muscle loss and long-term safety (optional)
project_name: Research review – {topic}
prompt: 'Prepare a research review on: {topic}. Focus: {focus}.'
---

Research review workflow. Follow these steps:
1. Load the clinical_trials and biomedical_literature domains.
2. Scope the topic ({topic}): run search_clinical_trials to see which trials match, and use what you find to pick the MeSH condition and/or intervention terms for SQL. Say which terms you used.
3. Trial landscape (SQL on the clinical_trials tables): trials by phase group and status group; trials started per year over the last 10 years; the top 10 lead sponsors of active trials (with sponsor class); the share of completed trials with results posted.
4. Key trials: the 5-8 most relevant active phase 2-3 trials (NCT id, title, sponsor, phase, planned enrollment, primary completion date, link). Read the primary outcomes of the top few from the study detail view.
5. Literature: run 3-4 search_pubmed searches from different angles (efficacy, safety, mechanism or population, and the focus: {focus}; if the focus is "(not given)", choose the angles yourself). Keep the 6-10 most relevant papers.
6. Save a stacked bar chart of trials by phase group and status group, and a line chart of trials started per year.
7. Save the review as outputs/research_review.md: executive summary (3-5 bullets), trial landscape (with the numbers), key trials table, what the research says (each finding cited with title, citation and link), gaps and open questions, and sources and caveats (registry data as registered; open-access papers only; search excerpts, not full papers).
8. Answer as the workflow rules say: 3-5 one-sentence key findings. Give each its citation.
