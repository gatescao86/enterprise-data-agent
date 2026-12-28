// Talking to the FastAPI backend (src/data_agent/server.py).

// The events the agent yields, exactly as agent.run_turn() produces them.
export type AgentEvent =
  | { type: 'text_delta'; text: string } // a piece of Claude's text, as it is written
  | { type: 'tool_start'; id: string; name: string; input: Record<string, unknown> }
  | { type: 'tool_end'; id: string; name: string; ok: boolean; output: string; artifacts: string[] }
  | { type: 'answer'; text: string }
  | { type: 'error'; message: string }
  | { type: 'done' }

// One question (with the names of any files attached to it) and everything
// the agent did to answer it. A workflow run also keeps which workflow and
// its inputs: the page shows those instead of the long question.
export type Turn = { question: string; files?: string[]; events: AgentEvent[]; workflow?: WorkflowRun }

// scheduled: the id of the schedule that made this run (set by the server).
export type WorkflowRun = {
  industry: string
  id: string
  title: string
  inputs: Record<string, string>
  scheduled?: string
}

// `project_id`: the project the chat belongs to, or null for a loose chat.
// `industry`: the industry it was started in (a project chat: the project's).
export type ConversationSummary = { id: string; title: string; project_id?: string | null; industry?: string | null }

// A whole conversation, for showing it again. `busy`: a turn is still running.
export type Conversation = ConversationSummary & { busy: boolean; turns: Turn[] }

// `industry`: the id of the industry the project belongs to, or null.
export type ProjectSummary = { id: string; name: string; industry?: string | null }

// A file in a project: uploaded by the user, or an artifact saved from a chat.
export type ProjectFile = {
  name: string
  kind: 'upload' | 'artifact'
  description: string
  source_conversation: string | null // the chat that made an artifact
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

// `projectId`: start the chat inside this project. `industry`: the one the
// user is in (ignored in a project: its chats take the project's).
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

// Send a question and yield each event as the server streams it.
// `signal` cancels it: aborting closes the connection, and the server then
// stops the turn (see stream_turn in server.py).
//
// The browser's built-in EventSource can only make GET requests, and we need
// POST (the question goes in the body). So we read the response body
// ourselves: it arrives in chunks, and SSE ends each message with a blank
// line ("\n\n").
export async function* sendMessage(
  conversationId: string,
  text: string,
  files: string[],
  signal?: AbortSignal,
  document?: string | null, // the path of the document open in the side pane
  workflow?: WorkflowRun, // the turn is a workflow run with these inputs
): AsyncGenerator<AgentEvent> {
  const response = await fetch(`/api/conversations/${conversationId}/messages`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      text,
      files,
      document: document ?? null,
      workflow: workflow ?? null,
      timezone: TIMEZONE, // for schedules the agent sets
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
    // A chunk may hold several messages, or only part of one: handle every
    // complete message and keep the rest for the next chunk.
    let end
    while ((end = buffer.indexOf('\n\n')) !== -1) {
      const message = buffer.slice(0, end)
      buffer = buffer.slice(end + 2)
      // Each message is "event: <type>\ndata: <json>". The JSON already
      // includes the type, so the data line is all we need.
      const data = message.split('\n').find((line) => line.startsWith('data: '))
      if (data) yield JSON.parse(data.slice('data: '.length)) as AgentEvent
    }
  }
}

// FastAPI puts the reason for a 4xx in {"detail": "..."}.
async function errorDetail(response: Response): Promise<string> {
  const body = await response.json().catch(() => null)
  return typeof body?.detail === 'string' ? body.detail : `HTTP ${response.status}`
}

export const UPLOAD_TYPES = '.pdf,.csv,.xlsx,.xls' // for <input accept>

// The server only takes simple names (see UPLOAD_NAME in workspace.py), so
// replace anything else: "Ventes été 2026.xlsx" -> "Ventes _t_ 2026.xlsx".
export function uploadName(name: string): string {
  return (
    name
      .replace(/[^A-Za-z0-9 ._()-]/g, '_')
      .replace(/^[^A-Za-z0-9]+/, '')
      .slice(-100) || 'file'
  )
}

// Upload one file to the conversation's uploads/. Returns its name there,
// which is what a message refers to.
export async function uploadFile(conversationId: string, file: File): Promise<string> {
  const name = uploadName(file.name)
  const response = await fetch(`/api/conversations/${conversationId}/uploads/${encodeURIComponent(name)}`, {
    method: 'PUT',
    body: file, // the raw bytes, streamed from disk by the browser
  })
  if (!response.ok) throw new Error(await errorDetail(response))
  return name
}

// ---- Industries ---------------------------------------------------------------
// From industries.yaml on the server. Starting a workflow creates a project
// (its playbook becomes the project's instructions) and gives back the first
// question to ask in it.

// type 'file': the page uploads the chosen file to the new project, and the
// input's value is the file's name there. options: a dropdown. advanced: shown
// under Advanced settings.
export type WorkflowInput = {
  name: string
  label: string
  placeholder?: string
  required?: boolean
  type?: 'text' | 'file'
  options?: string[]
  default?: string
  advanced?: boolean
}

export type Workflow = {
  id: string
  title: string
  description: string // for the agent: which skill fits a request
  summary: string // for people: one sentence under the title
  how_it_works: { method: string; steps: string[]; limitations: string[] } // in plain business language
  data?: string[] // the data it uses, shown as chips
  deliverables?: string[] // what a run makes, e.g. Excel workbook, Report
  inputs: WorkflowInput[]
  schedule_hint: Repeat // the schedule offered after a run
}

// suggestions: example questions for the workspace page.
export type Industry = {
  id: string
  name: string
  description: string
  icon: string
  suggestions: string[]
  workflows: Workflow[]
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
  projectId: string | null = null, // a rerun: refill this project instead of making one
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
// A schedule runs a workflow again on its own: each run is a new chat in the
// workflow's project, made by the server (no page needs to be open).

export const TIMEZONE = Intl.DateTimeFormat().resolvedOptions().timeZone

export type Frequency = 'daily' | 'weekly' | 'monthly' | 'quarterly'

// weekday: 0 = Monday (weekly). day: 1-31 (monthly, quarterly; a shorter month runs on its last day). time: "HH:MM".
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
  title: string // the workflow's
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

// One run of a schedule's workflow in its project (a chat), newest first.
export type ScheduleRun = {
  conversation_id: string
  at: number // seconds since 1970
  status: 'ok' | 'failed' | 'running'
  answer: string // the run's final answer (Markdown)
  scheduled: boolean // false: started by hand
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

export async function createProject(name: string, industry: string | null = null): Promise<string> {
  const response = await fetch('/api/projects', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name, industry }),
  })
  if (!response.ok) throw new Error(await errorDetail(response))
  const body: { id: string } = await response.json()
  return body.id
}

export async function updateProject(id: string, change: { name?: string; instructions?: string }) {
  const response = await fetch(`/api/projects/${id}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(change),
  })
  if (!response.ok) throw new Error(await errorDetail(response))
}

export function projectFileUrl(projectId: string, name: string): string {
  return `/api/projects/${projectId}/files/${encodeURIComponent(name)}`
}

// Upload a document to the project. Same name again: replaced.
export async function uploadProjectFile(projectId: string, file: File): Promise<string> {
  const name = uploadName(file.name)
  const response = await fetch(projectFileUrl(projectId, name), { method: 'PUT', body: file })
  if (!response.ok) throw new Error(await errorDetail(response))
  return name
}

// The "Save to project" button: copies one of the chat's outputs into its
// project. Returns the name it got there ("chart (2).png" if taken).
export async function saveToProject(conversationId: string, path: string): Promise<string> {
  const response = await fetch(`/api/conversations/${conversationId}/save-to-project`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ path }),
  })
  if (!response.ok) throw new Error(await errorDetail(response))
  const body: { name: string } = await response.json()
  return body.name
}

export async function deleteProjectFile(projectId: string, name: string) {
  const response = await fetch(projectFileUrl(projectId, name), { method: 'DELETE' })
  if (!response.ok) throw new Error(await errorDetail(response))
}

// The URL of an artifact such as "outputs/chart.png", or null if the path is
// not one of this conversation's output files. Used to decide what counts as
// "ours": only our own files may be shown as images (see Markdown.tsx).
// (The server checks the path again; this is not the security boundary.)
export function fileUrl(conversationId: string, path: string): string | null {
  const parts = path.replace(/^\.\//, '').split('/')
  if (parts[0] !== 'outputs' || parts.length < 2 || parts.some((p) => p === '' || p === '.' || p === '..')) {
    return null
  }
  return `/api/conversations/${conversationId}/files/${parts.map(encodeURIComponent).join('/')}`
}

// An interactive chart spec written by chartkit.save_chart (see ChartView.tsx).
export function isChart(path: string): boolean {
  return /\.vl\.json$/i.test(path)
}

// A saved chart (x.vl.json) comes with its picture (x.png): the picture is the
// chart's thumbnail, not a file row of its own.
export function pictureOf(file: ProjectFile, files: ProjectFile[]): string | undefined {
  const picture = file.name.replace(/\.vl\.json$/i, '.png')
  return isChart(file.name) && files.some((f) => f.name === picture) ? picture : undefined
}

export function shownFiles(files: ProjectFile[]): ProjectFile[] {
  const pictures = new Set(files.map((f) => pictureOf(f, files)))
  return files.filter((f) => !pictures.has(f.name))
}

// Only these are shown inline; the server sends everything else as a download.
export function isImage(path: string): boolean {
  return /\.(png|jpe?g|webp)$/i.test(path)
}

// ---- Documents in the side pane ----------------------------------------------
// Markdown and text files: a chat's outputs/x.md (or project/x.md in a project
// chat), or a file on the project page.

export type DocRef =
  { kind: 'chat'; conversationId: string; path: string } | { kind: 'project'; projectId: string; name: string }

export type Doc = { text: string; version: string }

// The agent's proposed changes to one file, waiting for review. A
// spreadsheet's come described, with the file as it would be (preview) and
// the cells set and rows inserted marked as [sheet, row, col] / [sheet, row],
// counted from 1.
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

// CSV and Excel files open in the side pane as a grid (.xls is too old to edit).
export function isSheet(path: string): boolean {
  return /\.(csv|xlsx)$/i.test(path)
}

// A spreadsheet as the server sends it: each sheet's cells as text, and the
// formulas as [row, col, formula] counted from 1. editable is false (with
// the reason) for files too big, or Excel files with charts or macros.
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

// Thrown while the agent is answering: nothing is wrong, save again later.
export class AgentBusy extends Error {}

// Saves edits (operations, see sheetOps.ts) made on `baseVersion`; returns the new version.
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

// Thrown when the file changed since it was read: never overwrite it.
export class DocumentChanged extends Error {}

// Saves text written on top of `baseVersion`; returns the new version.
export async function saveDocument(doc: DocRef, text: string, baseVersion: string): Promise<string> {
  const response = await fetch(documentUrl(doc), {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ text, base_version: baseVersion }),
    keepalive: text.length < 60_000, // lets a save on close finish (browsers cap it at 64 KB)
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

// Finish a review. A document: the text the user accepted, or null if they
// rejected it all. A spreadsheet: the positions of the changes accepted.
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
// Every file in every project and chat. `path`: a project file's name, or a
// chat's uploads/<name> or outputs/<path>.

export type AnyFile = {
  name: string
  path: string
  origin: 'upload' | 'generated'
  project_id: string | null
  project_name: string | null
  conversation_id: string | null // null: a project file
  conversation_title: string | null
  source_conversation: string | null // the chat that made a saved artifact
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

// Where to download it (and, for pictures, to show it).
export function anyFileUrl(file: AnyFile): string {
  if (!file.conversation_id) return projectFileUrl(file.project_id!, file.path)
  return `/api/conversations/${file.conversation_id}/files/${file.path.split('/').map(encodeURIComponent).join('/')}`
}

export async function deleteAnyFile(file: AnyFile) {
  const response = await fetch(anyFileUrl(file), { method: 'DELETE' })
  if (!response.ok) throw new Error(await errorDetail(response))
}

// Only project files can be renamed: a chat's history refers to its files by name.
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

// The side pane's document for a file, or null if it can't be opened there.
export function docOf(file: AnyFile): DocRef | null {
  if (!isDocument(file.name) && !isSheet(file.name)) return null
  if (!file.conversation_id) return { kind: 'project', projectId: file.project_id!, name: file.path }
  return { kind: 'chat', conversationId: file.conversation_id, path: file.path }
}
