# Enterprise Data Agent

A from-scratch, model-agnostic data agent: ask questions in plain English against curated Snowflake data, get SQL, analysis and artifacts. Built without agent frameworks, as a learning project.

## Setup

```bash
uv sync                 # create .venv and install dependencies
cp .env.example .env    # then fill in your keys
uv run pytest           # run tests
uv run ruff check .     # lint
docker build -t data-agent-sandbox sandbox/   # the Python sandbox (rebuild after changing sandbox/)
```

## Run

```bash
uv run python -m data_agent.cli       # terminal chat (CLI)

uv run python -m data_agent.server    # web: terminal 1, API on 127.0.0.1:8000
cd web && npm install && npm run dev  # web: terminal 2, open http://localhost:5173
```

Web conversations are saved in `workspace/conversations.sqlite` (their files stay in
`workspace/<conversation id>/`), so they survive a server restart. Delete both to start fresh.

In the web app, the **+** button next to the input box uploads PDF, CSV and Excel files into
the conversation's `uploads/` folder. Claude reads PDFs directly, and analyzes CSV and Excel
files with pandas in the sandbox, where `uploads/` is read-only.

## Charts and maps

The agent draws interactive charts with Altair in the sandbox and saves them with
`save_chart(chart, "name")` (`sandbox/chartkit.py`). That writes two files:

- `outputs/name.vl.json`: a Vega-Lite spec. The chat draws it with vega-embed, with
  tooltips, zoom and PNG/SVG export (`web/src/ChartView.tsx`).
- `outputs/name.png`: a picture of the same chart, made offline by vl-convert. The agent
  can look at it, and the project page uses it as the chart's thumbnail.

Saving a chart to a project saves both files. Specs are model-written, so the browser
draws them with limits: expressions are interpreted (no `eval`), and the only URLs a
chart may load are the map shapes. Data must be inside the spec (at most 5 MB).

Map shapes (US states, US counties, world countries) live in `web/public/geo/`, with ids
rewritten to the warehouse's `geo_id` values (`geoId/06`, `geoId/06037`, `country/USA`),
so a map joins on `geo_id` directly. The sandbox sees them read-only at `/geo`. To rebuild
them from the `us-atlas` and `world-atlas` npm packages:

```bash
cd web && npm install && cd .. && uv run python scripts/build_geo.py
```

## Clinical trials and research papers

A second Snowflake account (`CLINICAL_SNOWFLAKE_*` settings, set up with
`sql/setup_clinical_account.sql`) holds ClinicalTrials.gov data and the PubMed Central
open-access papers. `warehouse.py` sends a query there when it names one of that account's
databases (`CLINICAL_DATABASES`); one query can't use both accounts, so the agent combines
results in Python. Besides SQL (`semantic/clinical_trials.yaml` and
`semantic/biomedical_literature.yaml`, whose one view holds each paper's details and text
in ~4,000-character chunks), the agent has two search tools that ask Cortex Search services
by meaning: `search_clinical_trials` and `search_pubmed`. They run through
`SNOWFLAKE.CORTEX.SEARCH_PREVIEW`, so they need no extra package.

## Documents in the side pane

In a project, the project's files are in a pane on the right of the project page and of every
chat in the project (`web/src/FilesPane.tsx`). It can be maximized over the page, or collapsed
to a thin rail (remembered separately for the page and for chats). Every side pane's width can be
changed by dragging its left edge (`web/src/Resizable.tsx`; double-click it for the default width), and so can the sidebar's, by its right edge. The project page lists its
chats with the date each was last used, the most recently used first.

Markdown and text files (a chat's `outputs/*.md`, or `.md`/`.txt` files in a project's Files
pane, where they open in place of the list) open in a pane beside the chat: a rich text editor (TipTap, saved back as markdown, with
autosave). With a document open, questions name it to the agent, which changes it with the
`edit_document` tool. Its changes are proposals, kept in the database (`proposals` table,
out of the sandbox's reach) until the user accepts or rejects each one in the pane
(`documents.py`, `web/src/DocumentPane.tsx`). Every save names the version it was based on,
so a stale page never overwrites newer text.

CSV and Excel (.xlsx) files, uploads included, open in the same pane as a grid
(`web/src/SheetPane.tsx`, react-data-grid). Edits are saved as operations (set a cell, insert
or delete rows and columns; `sheets.py`) that change only the cells they touch, so a workbook
keeps its formulas, formatting and other sheets; inserted and deleted rows move formula
references and merged cells the way Excel does. The agent proposes the same operations with
`edit_sheet`, reviewed change by change. Workbooks with charts, pictures or macros open read-only
(openpyxl would drop them), as do files over 20,000 rows.

## Industries and workflows

The app is industry-first. A first visit shows a landing page where the user chooses an
industry (Asset & Wealth Management, Banking, Healthcare & Life Sciences), defined in
`industries.yaml`. The choice is remembered in the browser, and a switcher at the top of the
sidebar changes it ("All industries" goes back to the landing page). The sidebar lists the
current industry's projects and chats, plus older ones that have no industry. New chats and
projects are tagged with the industry, and the agent's system prompt says which industry the
user works in.

The workspace's new-chat page shows the industry's prebuilt **workflows**: guided analyses
with a few inputs (a bank, a state). An industry without workflows shows its example
`suggestions` instead. Running a workflow creates a project tagged with the industry, whose
instructions are the workflow's **playbook** (the steps, charts and answer the agent should
produce), and starts its first chat with the workflow's question.

Each workflow is a **skill**, in a folder of its own under its industry:

    skills/<industry id>/<skill name>/SKILL.md

A `SKILL.md` starts with YAML frontmatter (`name`, `description`, `title`, `order`, `data`,
`inputs`, `project_name`, `prompt`; see the comment at the top of `industries.yaml`), and its
body is the playbook. The agent can also use skills on its own, in any chat: its system prompt
lists each skill's name and description, and when a request matches one it calls `read_skill`
and follows the steps, taking the inputs from the user's question.

To add a workflow, create its folder and `SKILL.md`, then restart the server; the files are
checked at startup (`src/data_agent/industries.py`). Banking has six skills, Healthcare &
Life Sciences has a research review on trials and papers; Asset & Wealth Management has none yet.
