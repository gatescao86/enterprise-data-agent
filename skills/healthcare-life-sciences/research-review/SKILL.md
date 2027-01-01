---
name: research-review
description: The clinical trial landscape and what the published research says about a treatment, condition or mechanism, with sources.
summary: Synthesize biomedical literature and clinical trial evidence on a research topic, identifying key findings, emerging trends and evidence gaps.
how_it_works:
  method: Combines the ClinicalTrials.gov registry, which shows how much research is under way and who runs it, with open-access papers from PubMed Central, which show what the evidence says so far.
  steps:
  - Scopes the review to the MeSH condition and interventions you pick, the terms ClinicalTrials.gov and PubMed index by.
  - 'Maps the trial landscape: trials by phase and status, new trials per year over the last 10 years, the leading sponsors, and how often completed trials post results.'
  - Picks the most relevant active phase 2-3 trials and reviews their primary outcomes.
  - Searches the literature from the angles you pick (or efficacy, safety and mechanism) and keeps the most relevant papers.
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
- name: condition
  label: Condition
  list: mesh_condition
  placeholder: Search MeSH conditions, e.g. Obesity
  required: true
- name: interventions
  label: Interventions
  list: mesh_intervention
  multiple: true
  placeholder: 'Search MeSH interventions (optional, up to 5)'
- name: focus
  label: Focus
  options: [Efficacy, Safety & adverse events, Long-term outcomes, Mechanism of action, Specific populations, Comparative effectiveness, Dosing]
  multiple: true
project_name: Research review – {condition}
prompt: 'Prepare a research review on {condition}. Interventions: {interventions}. Focus: {focus}.'
---

Research review workflow. Follow these steps:
1. Load the clinical_trials and biomedical_literature domains.
2. Scope: the condition ({condition}) and interventions ({interventions}, separated by " | "; "(not given)" means all) are exact MeSH terms. Filter trials on them in SQL: study_condition.mesh_term = the condition (without is_direct, to include subtypes), and for interventions ARRAY_TO_STRING(intervention_mesh_terms, '|') ILIKE each term. Run one search_clinical_trials search to confirm the matches.
3. Trial landscape (SQL on the clinical_trials tables): trials by phase group and status group; trials started per year over the last 10 years; the top 10 lead sponsors of active trials (with sponsor class); the share of completed trials with results posted.
4. Key trials: the 5-8 most relevant active phase 2-3 trials (NCT id, title, sponsor, phase, planned enrollment, primary completion date, link). Read the primary outcomes of the top few from the study detail view.
5. Literature: run 3-4 search_pubmed searches on the condition and interventions, one per focus angle ({focus}, separated by " | "; if "(not given)", use efficacy, safety and mechanism). Keep the 6-10 most relevant papers.
6. Save a stacked bar chart of trials by phase group and status group, and a line chart of trials started per year.
7. Save the review as outputs/research_review.md: executive summary (3-5 bullets), trial landscape (with the numbers), key trials table, what the research says (each finding cited with title, citation and link), gaps and open questions, and a ## Sources section (cite with [n]) and caveats (registry data as registered; open-access papers only; search excerpts, not full papers).
8. Answer as the workflow rules say: 3-5 one-sentence key findings. Give each its citation.
