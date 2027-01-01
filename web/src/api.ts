// Client for the FastAPI backend (src/data_agent/server.py).

// Mirrors agent.run_turn() events.
export type AgentEvent =
  | { type: 'text_delta'; text: string }
  | { type: 'tool_start'; id: string; name: string; input: Record<string, unknown> }
  | { type: 'tool_end'; id: string; name: string; ok: boolean; output: string; artifacts: string[]; ref?: string }
  | { type: 'answer'; text: string }
  | { type: 'error'; message: string }
  | { type: 'done' }

// One question, its attached file names and its events. A workflow run also
// stores the workflow and inputs.
export type Turn = { question: string; files?: string[]; events: AgentEvent[]; workflow?: WorkflowRun }

// scheduled: the schedule that made this run.
export type WorkflowRun = {
  industry: string
  id: string
  title: string
  inputs: Record<string, string>
  scheduled?: string
}

export type ConversationSummary = { id: string; title: string; project_id?: string | null; industry?: string | null }

// `busy`: a turn is running. `workflow`: started by a workflow (its data
// sources are fixed). `disabled_sources`: data source ids turned off.
export type Conversation = ConversationSummary & {
  busy: boolean
  turns: Turn[]
  workflow?: boolean
  disabled_sources?: string[]
  read_only?: boolean
}

// workflow: made by a prebuilt workflow (its chats have no data sources setting).
// demo: shown to every user; read_only: someone else's demo (hosted mode).
export type ProjectSummary = {
  id: string
  name: string
  industry?: string | null
  workflow?: boolean
  demo?: boolean
  read_only?: boolean
}

export type ProjectFile = {
  name: string
  kind: 'upload' | 'artifact'
  description: string
  source_conversation: string | null
  created: number // seconds since 1970
  size: number // bytes
}

export type Project = ProjectSummary & {
  instructions: string
  files: ProjectFile[]
  conversations: (ConversationSummary & { updated: number })[] // updated: last question, seconds since 1970
}

export async function listConversations(): Promise<ConversationSummary[]> {
  const response = await fetch('/api/conversations')
  if (!response.ok) throw new Error(`Could not list conversations (HTTP ${response.status})`)
  return response.json()
}

export async function getConversation(id: string): Promise<Conversation> {
  const response = await fetch(`/api/conversations/${id}`)
  if (!response.ok) throw new Error(`Could not open the conversation (HTTP ${response.status})`)
  return response.json()
}

// `industry` is required without `projectId`; project chats take the project's.
export async function createConversation(
  projectId: string | null = null,
  industry: string | null = null,
): Promise<string> {
  const response = await fetch('/api/conversations', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ project_id: projectId, industry }),
  })
  if (!response.ok) throw new Error(`Could not start a conversation (HTTP ${response.status})`)
  const body: { id: string } = await response.json()
  return body.id
}

// Send a question and yield the streamed events. Aborting `signal` closes the
// connection, which stops the turn on the server. SSE is parsed by hand
// (EventSource supports GET only).
export async function* sendMessage(
  conversationId: string,
  text: string,
  files: string[],
  signal?: AbortSignal,
  document?: string | null,
  workflow?: WorkflowRun,
  disabledSources?: string[], // omitted: unchanged
): AsyncGenerator<AgentEvent> {
  const response = await fetch(`/api/conversations/${conversationId}/messages`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      text,
      files,
      document: document ?? null,
      workflow: workflow ?? null,
      timezone: TIMEZONE,
      disabled_sources: disabledSources ?? null,
    }),
    signal,
  })
  if (!response.ok || !response.body) throw new Error(await errorDetail(response))

  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
  let buffer = ''
  while (true) {
    const { value, done } = await reader.read()
    if (done) return
    buffer += value
    // Process complete messages; keep a partial one for the next chunk.
    let end
    while ((end = buffer.indexOf('\n\n')) !== -1) {
      const message = buffer.slice(0, end)
      buffer = buffer.slice(end + 2)
      // "event: <type>\ndata: <json>"; the JSON includes the type.
      const data = message.split('\n').find((line) => line.startsWith('data: '))
      if (data) yield JSON.parse(data.slice('data: '.length)) as AgentEvent
    }
  }
}

async function errorDetail(response: Response): Promise<string> {
  const body = await response.json().catch(() => null)
  if (typeof body?.detail === 'string') return body.detail
  // A usage limit: {"reason", "message"}.
  if (typeof body?.detail?.message === 'string') return body.detail.message
  return `HTTP ${response.status}`
}

// ---- The signed-in user, and usage limits (hosted mode) ----

// live: whether a question can be asked now, and why not.
// runs_left: a trial user's questions left (null: no per-user limit).
export type Live = { available: boolean; reason: string | null; message: string | null; runs_left: number | null }
export type Me = {
  signed_in: boolean
  hosted: boolean
  providers?: string[]
  user?: { name: string; email: string; role: 'owner' | 'trial' }
  live?: Live
}

export async function getMe(): Promise<Me> {
  const response = await fetch('/api/me', { cache: 'no-store' })
  if (!response.ok) throw new Error(await errorDetail(response))
  return response.json()
}

export async function signOut(): Promise<void> {
  await fetch('/auth/logout', { method: 'POST' })
}

export async function deleteAccount(): Promise<void> {
  const response = await fetch('/api/me', { method: 'DELETE' })
  if (!response.ok) throw new Error(await errorDetail(response))
}

export type UsageTotals = {
  runs: number
  cost_usd: number
  committed_cost_usd: number
  input_tokens: number
  cache_read_tokens: number
  cache_write_tokens: number
  output_tokens: number
  sql_queries: number
  sql_seconds: number
  est_credits: number
  running: number
  signups?: number
}
export type UsageLimit = { key: string; value: number; default: number; description: string }
export type UsageRun = {
  id: string
  user: string
  kind: string
  status: string
  started: number
  ended: number | null
  cost_usd: number
  input_tokens: number
  output_tokens: number
  sql_queries: number
  sql_seconds: number
  sandbox_runs: number
  stop_reason: string | null
  refunded: number
}
export type UsageReport = {
  enforced: boolean
  model: string
  today: UsageTotals
  lifetime: UsageTotals
  snowflake_paused: boolean
  limits: UsageLimit[]
  runs: UsageRun[]
}

export async function getUsage(): Promise<UsageReport> {
  const response = await fetch('/api/admin/usage', { cache: 'no-store' })
  if (!response.ok) throw new Error(await errorDetail(response))
  return response.json()
}

export async function changeLimits(values: Record<string, number>): Promise<UsageReport> {
  const response = await fetch('/api/admin/limits', {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ values }),
  })
  if (!response.ok) throw new Error(await errorDetail(response))
  return response.json()
}

export const UPLOAD_TYPES = '.pdf,.csv,.xlsx,.xls' // for <input accept>

// Matches UPLOAD_NAME in workspace.py: "Ventes été 2026.xlsx" -> "Ventes _t_ 2026.xlsx".
export function uploadName(name: string): string {
  return (
    name
      .replace(/[^A-Za-z0-9 ._()-]/g, '_')
      .replace(/^[^A-Za-z0-9]+/, '')
      .slice(-100) || 'file'
  )
}

// Upload to the conversation's uploads/; returns the stored name.
export async function uploadFile(conversationId: string, file: File): Promise<string> {
  const name = uploadName(file.name)
  const response = await fetch(`/api/conversations/${conversationId}/uploads/${encodeURIComponent(name)}`, {
    method: 'PUT',
    body: file,
  })
  if (!response.ok) throw new Error(await errorDetail(response))
  return name
}

// ---- Industries ---------------------------------------------------------------
// From industries.yaml. Starting a workflow returns a project and its first question.

// type 'file': the value is the uploaded file's name in the project.
export type WorkflowInput = {
  name: string
  label: string
  placeholder?: string
  required?: boolean
  type?: 'text' | 'file'
  options?: string[]
  default?: string
  advanced?: boolean
  list?: string // a pick list (searchLookup)
  multiple?: boolean // up to MAX_PICKS values, joined by PICK_SEPARATOR
  depends_on?: string // the input whose value filters the list (a county's state)
}

export const PICK_SEPARATOR = ' | '
export const MAX_PICKS = 5

export type LookupItem = { value: string; label: string; detail: string }

// Search a workflow input's pick list; `state` filters counties.
export async function searchLookup(
  list: string,
  q: string,
  state?: string,
): Promise<{ built: string | null; items: LookupItem[] }> {
  const params = new URLSearchParams({ q })
  if (state) params.set('state', state)
  const response = await fetch(`/api/lookups/${list}?${params}`)
  if (!response.ok) throw new Error(await errorDetail(response))
  return response.json()
}

export type Workflow = {
  id: string
  title: string
  description: string // the agent's skill index
  summary: string // one sentence for the page
  how_it_works: { method: string; steps: string[]; limitations: string[] }
  data?: string[]
  deliverables?: string[]
  inputs: WorkflowInput[]
  schedule_hint: Repeat // the schedule offered after a run
}

// A category of data a chat can turn off (data_sources.yaml).
export type DataSource = { id: string; name: string; icon: string }

export type Industry = {
  id: string
  name: string
  description: string
  tagline: string // shown on the landing page
  icon: string
  suggestions: string[]
  workflows: Workflow[]
  data_sources: DataSource[] // the ones its chats can turn off, in order
}

export async function listIndustries(): Promise<Industry[]> {
  const response = await fetch('/api/industries')
  if (!response.ok) throw new Error(await errorDetail(response))
  return response.json()
}

export async function startWorkflow(
  industryId: string,
  workflowId: string,
  inputs: Record<string, string>,
  projectId: string | null = null, // a rerun: refill this project
): Promise<{ project_id: string; prompt: string }> {
  const response = await fetch(`/api/industries/${industryId}/workflows/${workflowId}/start`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ inputs, project_id: projectId }),
  })
  if (!response.ok) throw new Error(await errorDetail(response))
  return response.json()
}

// ---- Schedules ---------------------------------------------------------------
// Each run is a server-side chat in the workflow's project.

export const TIMEZONE = Intl.DateTimeFormat().resolvedOptions().timeZone

export type Frequency = 'daily' | 'weekly' | 'monthly' | 'quarterly'

// weekday: 0 = Monday (weekly). day: 1-31 (monthly, quarterly; clamped to the month's end). time: "HH:MM".
export type Repeat = {
  frequency: Frequency
  time: string
  weekday?: number | null
  day?: number | null
  timezone?: string
}

export type Schedule = {
  id: string
  project_id: string
  industry: string
  workflow_id: string
  title: string
  label: string // its first input, e.g. the bank
  inputs: Record<string, string>
  repeat: Repeat & { timezone: string }
  description: string // "Weekly on Monday at 9:00"
  enabled: boolean
  next_run: number // seconds since 1970
  last_run: number | null
  last_status: 'running' | 'ok' | 'failed' | null
  last_conversation: string | null
}

export async function listSchedules(): Promise<Schedule[]> {
  const response = await fetch('/api/schedules', { cache: 'no-store' })
  if (!response.ok) throw new Error(await errorDetail(response))
  return response.json()
}

export async function createSchedule(schedule: {
  industry: string
  workflow_id: string
  inputs: Record<string, string>
  project_id?: string | null // else a new project
  repeat: Repeat
}): Promise<Schedule> {
  const { repeat, ...rest } = schedule
  const response = await fetch('/api/schedules', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ...rest, ...repeat, timezone: repeat.timezone ?? TIMEZONE }),
  })
  if (!response.ok) throw new Error(await errorDetail(response))
  return response.json()
}

export async function updateSchedule(
  id: string,
  change: Partial<Repeat> & { inputs?: Record<string, string>; enabled?: boolean },
): Promise<Schedule> {
  const response = await fetch(`/api/schedules/${id}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(change),
  })
  if (!response.ok) throw new Error(await errorDetail(response))
  return response.json()
}

export async function deleteSchedule(id: string) {
  const response = await fetch(`/api/schedules/${id}`, { method: 'DELETE' })
  if (!response.ok) throw new Error(await errorDetail(response))
}

export async function runScheduleNow(id: string) {
  const response = await fetch(`/api/schedules/${id}/run`, { method: 'POST' })
  if (!response.ok) throw new Error(await errorDetail(response))
}

// One run of a schedule's workflow in its project.
export type ScheduleRun = {
  conversation_id: string
  at: number // seconds since 1970
  status: 'ok' | 'failed' | 'running'
  answer: string // the run's final answer (Markdown)
  scheduled: boolean // false: manual run
}

export async function listScheduleRuns(id: string): Promise<ScheduleRun[]> {
  const response = await fetch(`/api/schedules/${id}/runs`, { cache: 'no-store' })
  if (!response.ok) throw new Error(await errorDetail(response))
  return response.json()
}

// ---- Projects ----------------------------------------------------------------

export async function listProjects(): Promise<ProjectSummary[]> {
  const response = await fetch('/api/projects')
  if (!response.ok) throw new Error(await errorDetail(response))
  return response.json()
}

export async function getProject(id: string): Promise<Project> {
  const response = await fetch(`/api/projects/${id}`)
  if (!response.ok) throw new Error(await errorDetail(response))
  return response.json()
}

export async function createProject(name: string, industry: string | null = null, instructions = ''): Promise<string> {
  const response = await fetch('/api/projects', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name, industry, instructions }),
  })
  if (!response.ok) throw new Error(await errorDetail(response))
  const body: { id: string } = await response.json()
  return body.id
}

export async function updateProject(id: string, change: { name?: string; instructions?: string; demo?: boolean }) {
  const response = await fetch(`/api/projects/${id}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(change),
  })
  if (!response.ok) throw new Error(await errorDetail(response))
}

// Deletes the project with its files, chats and schedules.
export async function deleteProject(id: string) {
  const response = await fetch(`/api/projects/${id}`, { method: 'DELETE' })
  if (!response.ok) throw new Error(await errorDetail(response))
}

// An empty title restores the default (the first question).
export async function renameConversation(id: string, title: string) {
  const response = await fetch(`/api/conversations/${id}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ title }),
  })
  if (!response.ok) throw new Error(await errorDetail(response))
}

// Refused (409) while a turn is running.
export async function setDisabledSources(id: string, disabledSources: string[]) {
  const response = await fetch(`/api/conversations/${id}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ disabled_sources: disabledSources }),
  })
  if (!response.ok) throw new Error(await errorDetail(response))
}

// Refused (409) while a turn is running.
export async function deleteConversation(id: string) {
  const response = await fetch(`/api/conversations/${id}`, { method: 'DELETE' })
  if (!response.ok) throw new Error(await errorDetail(response))
}

export function projectFileUrl(projectId: string, name: string): string {
  return `/api/projects/${projectId}/files/${encodeURIComponent(name)}`
}

// Replaces a same-named file.
export async function uploadProjectFile(projectId: string, file: File): Promise<string> {
  const name = uploadName(file.name)
  const response = await fetch(projectFileUrl(projectId, name), { method: 'PUT', body: file })
  if (!response.ok) throw new Error(await errorDetail(response))
  return name
}

// Copy a chat output into its project; returns the stored name ("chart (2).png" if taken).
// name: what the file is called in the project. names: every file the save
// copied (a chart's picture too), for unsaveFromProject.
export async function saveToProject(conversationId: string, path: string): Promise<{ name: string; names: string[] }> {
  const response = await fetch(`/api/conversations/${conversationId}/save-to-project`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ path }),
  })
  if (!response.ok) throw new Error(await errorDetail(response))
  return response.json()
}

// Undo a save: removes those files from the chat's project.
export async function unsaveFromProject(conversationId: string, names: string[]) {
  const response = await fetch(`/api/conversations/${conversationId}/unsave-from-project`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ names }),
  })
  if (!response.ok) throw new Error(await errorDetail(response))
}

export async function deleteProjectFile(projectId: string, name: string) {
  const response = await fetch(projectFileUrl(projectId, name), { method: 'DELETE' })
  if (!response.ok) throw new Error(await errorDetail(response))
}

// The URL of an artifact such as "outputs/chart.png", or null if the path is
// not one of this conversation's outputs (Markdown.tsx shows only those as
// images). The server validates the path again.
export function fileUrl(conversationId: string, path: string): string | null {
  const parts = path.replace(/^\.\//, '').split('/')
  if (parts[0] !== 'outputs' || parts.length < 2 || parts.some((p) => p === '' || p === '.' || p === '..')) {
    return null
  }
  return `/api/conversations/${conversationId}/files/${parts.map(encodeURIComponent).join('/')}`
}

// A chart spec from chartkit.save_chart.
export function isChart(path: string): boolean {
  return /\.vl\.json$/i.test(path)
}

// A chart's picture (x.png beside x.vl.json): a thumbnail with no file row of its own.
export function pictureOf(file: ProjectFile, files: ProjectFile[]): string | undefined {
  const picture = file.name.replace(/\.vl\.json$/i, '.png')
  return isChart(file.name) && files.some((f) => f.name === picture) ? picture : undefined
}

export function shownFiles(files: ProjectFile[]): ProjectFile[] {
  const pictures = new Set(files.map((f) => pictureOf(f, files)))
  return files.filter((f) => !pictures.has(f.name))
}

// Served inline; everything else is an attachment.
export function isImage(path: string): boolean {
  return /\.(png|jpe?g|webp)$/i.test(path)
}

// ---- Documents in the side pane ----------------------------------------------
// Markdown and text files: outputs/x.md or project/x.md in a chat, or a project file.

export type DocRef =
  { kind: 'chat'; conversationId: string; path: string } | { kind: 'project'; projectId: string; name: string }

export type Doc = { text: string; version: string }

// The agent's pending changes to one file. A spreadsheet's include a preview
// and the cells set / rows inserted as [sheet, row, col] / [sheet, row], from 1.
export type DocProposal = { id: string; path: string; kind: 'document'; base_text: string; proposed_text: string }
export type SheetProposal = {
  id: string
  path: string
  kind: 'sheet'
  changes: string[]
  cells: [string, number, number][]
  inserted: [string, number][]
  preview: SheetData['sheets']
  outdated: boolean
}
export type Proposal = DocProposal | SheetProposal

export function isDocument(path: string): boolean {
  return /\.(md|txt)$/i.test(path)
}

// .xls is not editable.
export function isSheet(path: string): boolean {
  return /\.(csv|xlsx)$/i.test(path)
}

// Cells as text; formulas as [row, col, formula] from 1. editable is false
// (with a reason) for large files and workbooks with charts or macros.
export type SheetData = {
  sheets: { name: string; rows: string[][]; formulas: [number, number, string][] }[]
  version: string
  editable: boolean
  reason: string | null
}

function sheetUrl(doc: DocRef): string {
  if (doc.kind === 'project') return `/api/projects/${doc.projectId}/sheets/${encodeURIComponent(doc.name)}`
  return `/api/conversations/${doc.conversationId}/sheets/${doc.path.split('/').map(encodeURIComponent).join('/')}`
}

export async function getSheet(doc: DocRef): Promise<SheetData> {
  const response = await fetch(sheetUrl(doc), { cache: 'no-store' })
  if (!response.ok) throw new Error(await errorDetail(response))
  return response.json()
}

// The agent is answering (423); retry later.
export class AgentBusy extends Error {}

// Saves operations (sheetOps.ts) made on `baseVersion`; returns the new version.
export async function saveSheet(doc: DocRef, ops: unknown[], baseVersion: string): Promise<string> {
  const response = await fetch(sheetUrl(doc), {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ops, base_version: baseVersion }),
  })
  if (response.status === 409) throw new DocumentChanged(await errorDetail(response))
  if (response.status === 423) throw new AgentBusy(await errorDetail(response))
  if (!response.ok) throw new Error(await errorDetail(response))
  const body: { version: string } = await response.json()
  return body.version
}

export function docName(doc: DocRef): string {
  return (doc.kind === 'chat' ? doc.path : doc.name).split('/').pop()!
}

export function sameDoc(a: DocRef | null, b: DocRef | null): boolean {
  return JSON.stringify(a) === JSON.stringify(b)
}

function documentUrl(doc: DocRef): string {
  if (doc.kind === 'project') return `/api/projects/${doc.projectId}/documents/${encodeURIComponent(doc.name)}`
  return `/api/conversations/${doc.conversationId}/documents/${doc.path.split('/').map(encodeURIComponent).join('/')}`
}

export async function getDocument(doc: DocRef): Promise<Doc> {
  const response = await fetch(documentUrl(doc), { cache: 'no-store' })
  if (!response.ok) throw new Error(await errorDetail(response))
  return response.json()
}

// The file changed since it was read (409).
export class DocumentChanged extends Error {}

// Saves text written on top of `baseVersion`; returns the new version.
export async function saveDocument(doc: DocRef, text: string, baseVersion: string): Promise<string> {
  const response = await fetch(documentUrl(doc), {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ text, base_version: baseVersion }),
    keepalive: text.length < 60_000, // lets a save on close complete (64 KB limit)
  })
  if (response.status === 409) throw new DocumentChanged(await errorDetail(response))
  if (!response.ok) throw new Error(await errorDetail(response))
  const body: { version: string } = await response.json()
  return body.version
}

export async function listProposals(conversationId: string): Promise<Proposal[]> {
  const response = await fetch(`/api/conversations/${conversationId}/proposals`, { cache: 'no-store' })
  if (!response.ok) throw new Error(await errorDetail(response))
  return response.json()
}

// Finish a review: a document's accepted text (null: all rejected), or a
// spreadsheet's accepted change positions.
export async function resolveProposal(
  conversationId: string,
  proposalId: string,
  decision: { text: string | null } | { accepted: number[] },
) {
  const response = await fetch(`/api/conversations/${conversationId}/proposals/${proposalId}/resolve`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(decision),
  })
  if (!response.ok) throw new Error(await errorDetail(response))
}

// ---- The Files page ------------------------------------------------------------
// `path`: a project file's name, or a chat's uploads/<name> or outputs/<path>.

export type AnyFile = {
  name: string
  path: string
  origin: 'upload' | 'generated'
  project_id: string | null
  project_name: string | null
  conversation_id: string | null // null: a project file
  conversation_title: string | null
  source_conversation: string | null
  description: string
  size: number // bytes
  created: number // seconds since 1970
  modified: number // seconds since 1970 (shown as Updated)
  industry: string | null // its project's or chat's industry
}

export async function listAllFiles(): Promise<AnyFile[]> {
  const response = await fetch('/api/files', { cache: 'no-store' })
  if (!response.ok) throw new Error(await errorDetail(response))
  return response.json()
}

export function anyFileUrl(file: AnyFile): string {
  if (!file.conversation_id) return projectFileUrl(file.project_id!, file.path)
  return `/api/conversations/${file.conversation_id}/files/${file.path.split('/').map(encodeURIComponent).join('/')}`
}

export async function deleteAnyFile(file: AnyFile) {
  const response = await fetch(anyFileUrl(file), { method: 'DELETE' })
  if (!response.ok) throw new Error(await errorDetail(response))
}

// Only project files can be renamed (chat histories refer to files by name).
export async function renameProjectFile(projectId: string, name: string, newName: string): Promise<string> {
  const response = await fetch(projectFileUrl(projectId, name), {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name: newName }),
  })
  if (!response.ok) throw new Error(await errorDetail(response))
  const body: { name: string } = await response.json()
  return body.name
}

export function docOf(file: AnyFile): DocRef | null {
  if (!isDocument(file.name) && !isSheet(file.name)) return null
  if (!file.conversation_id) return { kind: 'project', projectId: file.project_id!, name: file.path }
  return { kind: 'chat', conversationId: file.conversation_id, path: file.path }
}
