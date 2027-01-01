import { type ReactNode, Suspense, lazy, useCallback, useEffect, useReducer, useRef, useState } from 'react'
import {
  type AgentEvent,
  type Conversation,
  type ConversationSummary,
  type DocRef,
  docOf,
  type Industry,
  type Proposal,
  type ProjectSummary,
  type Schedule,
  type Turn,
  type Workflow,
  type WorkflowRun,
  anyFileUrl,
  createConversation,
  createProject,
  deleteConversation,
  deleteProject,
  renameConversation,
  updateProject,
  fileUrl,
  getConversation,
  docName,
  sameDoc,
  isChart,
  isDocument,
  isSheet,
  isImage,
  listConversations,
  listProposals,
  projectFileUrl,
  listIndustries,
  listProjects,
  listSchedules,
  createSchedule,
  updateSchedule,
  saveToProject,
  unsaveFromProject,
  sendMessage,
  setDisabledSources as saveDisabledSources,
  startWorkflow,
  uploadProjectFile,
  uploadFile,
  getMe,
  type Me,
} from './api'
import { DemoNotice, LockedNotice, SignInPage, UserMenu } from './Account'
import Composer from './Composer'
import ContextBar from './ContextBar'
import FileChip, { FileTile } from './FileChip'
import {
  BookmarkIcon,
  CheckIcon,
  ChevronIcon,
  ClockIcon,
  CrossIcon,
  DownloadIcon,
  FileIcon,
  FilesIcon,
  FolderIcon,
  NewChatIcon,
  SidebarIcon,
  WorkflowIcon,
} from './Icons'
import type { Flush } from './DocumentPane'
import { IndustryLanding, IndustrySwitcher, WorkflowCards, WorkflowsPage } from './IndustriesPage'
import Markdown from './Markdown'
import NewProjectButton from './NewProjectButton'
import FilesPage from './FilesPage'
import FilesPane from './FilesPane'
import ProjectPage from './ProjectPage'
import ScheduledPage, { ScheduleOffer } from './ScheduledPage'
import Resizable from './Resizable'
import SidebarItem from './SidebarItem'
import { Progress } from './ToolCard'
import WorkflowPanel, { type Draft, type Picked, type RepeatChoice, ParameterSummary } from './WorkflowPanel'
import UsagePage from './UsagePage'

// Lazy chunks: vega, the editor and the grid.
const ChartView = lazy(() => import('./ChartView'))
// Kept in step with ChartView's toolbar buttons (that module loads lazily).
const TOOLBAR_BUTTON =
  'grid size-8 place-items-center rounded-lg text-gray-500 hover:bg-gray-100 hover:text-gray-800 disabled:opacity-40'
const DocumentPane = lazy(() => import('./DocumentPane'))
const SheetPane = lazy(() => import('./SheetPane'))

// The conversation on screen. `conversationId` is null until the server
// creates it (first question or upload). `projectId`: its project, or null.
// `busy`: a turn is running. `live`: this page is receiving its stream.
type State = {
  conversationId: string | null
  projectId: string | null
  turns: Turn[]
  busy: boolean
  live: boolean
}

type Action =
  | { type: 'open'; conversation: Conversation }
  | { type: 'new'; projectId: string | null }
  | { type: 'ask'; question: string; files: string[]; workflow?: WorkflowRun }
  | { type: 'event'; event: AgentEvent }

function reducer(state: State, action: Action): State {
  switch (action.type) {
    case 'open': {
      const { id, turns, busy, project_id } = action.conversation
      return { conversationId: id, projectId: project_id ?? null, turns, busy, live: false }
    }
    case 'new':
      return { conversationId: null, projectId: action.projectId, turns: [], busy: false, live: false }
    case 'ask':
      return {
        ...state,
        turns: [
          ...state.turns,
          { question: action.question, files: action.files, events: [], workflow: action.workflow },
        ],
        busy: true,
        live: true,
      }
    case 'event': {
      const turns = [...state.turns]
      const last = turns[turns.length - 1]
      turns[turns.length - 1] = { ...last, events: addEvent(last.events, action.event) }
      if (action.event.type === 'done' || action.event.type === 'error') {
        return { ...state, turns, busy: false, live: false }
      }
      return { ...state, turns }
    }
  }
}

// Consecutive text_deltas are merged; the final answer replaces the streamed
// copy. Must match record() in server.py.
function addEvent(events: AgentEvent[], event: AgentEvent): AgentEvent[] {
  const last = events[events.length - 1]
  if (last?.type === 'text_delta' && event.type === 'text_delta') {
    return [...events.slice(0, -1), { ...last, text: last.text + event.text }]
  }
  if (last?.type === 'text_delta' && event.type === 'answer') {
    return [...events.slice(0, -1), event]
  }
  return [...events, event]
}

// Addresses: #<conversation id>, #project/<id>, #files, #workflows,
// #workflow/<id>, #scheduled[/<id>], #industries (landing page). A legacy
// #industries/<id> selects that industry.
// The Repeat task card's initial state: the project's schedule of the workflow,
// else off with the workflow's suggested timing.
function repeatStart(workflow: Workflow, existing?: Schedule): Draft['schedule'] {
  return existing
    ? { id: existing.id, repeat: existing.repeat, enabled: existing.enabled }
    : { id: null, repeat: workflow.schedule_hint, enabled: false }
}

function setAddress(hash: string | null) {
  history.replaceState(null, '', hash ? `#${hash}` : location.pathname)
}

const PROJECT_ADDRESS = /^#project\/([0-9a-f]+)$/
const INDUSTRY_ADDRESS = /^#industries(?:\/([\w-]+))?$/
const FILES_ADDRESS = '#files'
const WORKFLOWS_ADDRESS = '#workflows'
const WORKFLOW_ADDRESS = /^#workflow\/([\w-]+)$/
const SCHEDULED_ADDRESS = /^#scheduled(?:\/[0-9a-f]+)?$/
const USAGE_ADDRESS = '#usage'

// The data sources last turned off in an industry's chats.
function storedSources(industryId: string | null): string[] {
  try {
    const stored: unknown = JSON.parse(localStorage.getItem(`dataSources.${industryId}`) ?? '[]')
    return Array.isArray(stored) ? stored.filter((s) => typeof s === 'string') : []
  } catch {
    return []
  }
}

// From a legacy #industries/<id> address, else localStorage.
function initialIndustry(): string | null {
  const named = location.hash.match(INDUSTRY_ADDRESS)?.[1]
  if (named) localStorage.setItem('industry', named)
  return named ?? localStorage.getItem('industry')
}

// The landing page shows for #industries, or for the bare address with no saved industry.
function initialLanding(): boolean {
  return location.hash === '#industries' || (localStorage.getItem('industry') === null && !location.hash)
}

// A conversation in the address is loaded by the first effect.
function initialState(): State {
  const projectId = location.hash.match(PROJECT_ADDRESS)?.[1] ?? null
  return { conversationId: null, projectId, turns: [], busy: false, live: false }
}

export default function App() {
  const [state, dispatch] = useReducer(reducer, undefined, initialState)
  const [conversations, setConversations] = useState<ConversationSummary[]>([])
  const [projects, setProjects] = useState<ProjectSummary[]>([])
  const [industries, setIndustries] = useState<Industry[]>([])
  const [industryId, setIndustryId] = useState<string | null>(initialIndustry)
  const [landing, setLanding] = useState(initialLanding)
  const [filesPage, setFilesPage] = useState(() => location.hash === FILES_ADDRESS)
  // A workflow being set up: its panel replaces the empty chat.
  const [workflowsPage, setWorkflowsPage] = useState(() => location.hash === WORKFLOWS_ADDRESS)
  const [draft, setDraft] = useState<Draft | null>(null)
  // The data sources turned off in the open chat (see shownSources).
  const [disabledSources, setDisabledSources] = useState<string[]>([])
  const [scheduledPage, setScheduledPage] = useState(() => SCHEDULED_ADDRESS.test(location.hash))
  const [usagePage, setUsagePage] = useState(() => location.hash === USAGE_ADDRESS)
  // Who is signed in, and whether a question can be asked (hosted mode).
  const [me, setMe] = useState<Me | null>(null)
  const refreshMe = useCallback(() => {
    getMe()
      .then(setMe)
      .catch(() => setMe({ signed_in: true, hosted: false }))
  }, [])
  const [schedules, setSchedules] = useState<Schedule[]>([])
  // `docGeneration` is bumped after each turn: the pane reloads a changed file.
  const [doc, setDoc] = useState<DocRef | null>(null)
  const [maximizedDoc, setMaximizedDoc] = useState<DocRef | null>(null)
  const [proposals, setProposals] = useState<Proposal[]>([])
  const [docRefresh, setDocRefresh] = useState(0)
  // Bumped when the project's files may have changed.
  const [filesRefresh, setFilesRefresh] = useState(0)
  // Bumped when a project is renamed from the sidebar: the project page reloads.
  const [projectsVersion, setProjectsVersion] = useState(0)
  // The project Files pane: collapsed state is kept separately for the project
  // page (open by default) and its chats (collapsed by default).
  const [maximizedFiles, setMaximizedFiles] = useState(false)
  const [sections, setSections] = useState(() => ({
    projects: localStorage.getItem('sidebar.projects') !== 'closed',
    chats: localStorage.getItem('sidebar.chats') !== 'closed',
  }))
  function toggleSection(name: 'projects' | 'chats') {
    localStorage.setItem(`sidebar.${name}`, sections[name] ? 'closed' : 'open')
    setSections((s) => ({ ...s, [name]: !s[name] }))
  }
  // The sidebar collapsed to an icon rail, persisted.
  const [sidebarCollapsed, setSidebarCollapsed] = useState(() => localStorage.getItem('sidebar') === 'collapsed')
  function toggleSidebar() {
    localStorage.setItem('sidebar', sidebarCollapsed ? 'open' : 'collapsed')
    setSidebarCollapsed(!sidebarCollapsed)
  }
  // Pane and sidebar widths in px (null: default), persisted.
  const [paneWidth, setPaneWidth] = useStoredWidth('paneWidth')
  const [sidebarWidth, setSidebarWidth] = useStoredWidth('sidebarWidth')
  const [filesCollapsed, setFilesCollapsed] = useState(() => ({
    page: localStorage.getItem('filesPane.page') === 'collapsed',
    chat: localStorage.getItem('filesPane.chat') !== 'open',
  }))
  // Set by the open pane: saves its pending edits.
  const flushDoc = useRef<Flush | null>(null)

  // selected: the last picked conversation; stale responses are ignored.
  // streaming: the conversation this page is streaming. Switching away stops
  // rendering the stream; the turn continues on the server.
  const selected = useRef<string | null>(null)
  const streaming = useRef<string | null>(null)
  const stopper = useRef<AbortController | null>(null)
  const creating = useRef<Promise<string> | null>(null)
  // Changing it remounts the composer (cleared on conversation switch).
  const [composerKey, setComposerKey] = useState(0)
  function switchTo(id: string | null) {
    setComposerKey((k) => k + 1)
    setFilesPage(false)
    if (id === null) newConversation()
    else open(id)
  }
  function openProject(projectId: string) {
    setComposerKey((k) => k + 1)
    setFilesPage(false)
    adoptIndustry(projects.find((p) => p.id === projectId)?.industry)
    newConversation(projectId)
  }
  function openFiles() {
    newConversation()
    setAddress('files')
    setFilesPage(true)
  }
  function chooseIndustry(id: string) {
    localStorage.setItem('industry', id)
    setIndustryId(id)
    setLanding(false)
    switchTo(null)
  }
  function showLanding() {
    switchTo(null)
    setAddress('industries')
    setLanding(true)
  }
  // Switch to an opened item's industry, if it has one.
  function adoptIndustry(id: string | null | undefined) {
    if (!id) return
    localStorage.setItem('industry', id)
    setIndustryId(id)
  }

  const refreshSchedules = useCallback(async () => {
    setSchedules(await listSchedules().catch(() => []))
  }, [])
  function openScheduled(id?: string | null) {
    setComposerKey((k) => k + 1)
    setFilesPage(false)
    newConversation()
    setAddress(id ? `scheduled/${id}` : 'scheduled')
    setScheduledPage(true)
    refreshSchedules()
  }
  // The workflow panel in save-only mode: a new schedule, or the given one.
  function openScheduleDraft(workflow: Workflow, schedule?: Schedule) {
    setComposerKey((k) => k + 1)
    setFilesPage(false)
    newConversation()
    setAddress('scheduled')
    setDraft({
      workflow,
      values: schedule?.inputs ?? {},
      projectId: schedule?.project_id ?? null,
      schedule: {
        id: schedule?.id ?? null,
        repeat: schedule?.repeat ?? workflow.schedule_hint,
        enabled: schedule?.enabled ?? true,
      },
      saveOnly: true,
    })
  }
  // Create or update the panel's schedule; chosen files go into its project.
  // Saved paused when the switch is off.
  async function saveSchedule(run: Draft, values: Record<string, string>, picked: Picked[], choice: RepeatChoice) {
    const { workflow } = run
    const industryOf = industries.find((i) => i.workflows.some((w) => w.id === workflow.id))
    if (!industryOf) return
    let saved = run.schedule.id
      ? await updateSchedule(run.schedule.id, { ...choice.repeat, inputs: values, enabled: choice.on })
      : await createSchedule({
          industry: industryOf.id,
          workflow_id: workflow.id,
          inputs: values,
          repeat: choice.repeat,
        })
    if (!choice.on && saved.enabled) saved = await updateSchedule(saved.id, { enabled: false })
    await addFilesToProject(saved.project_id, picked)
    await refreshProjects()
    openScheduled(saved.id)
  }

  function openUsage() {
    setComposerKey((k) => k + 1)
    setFilesPage(false)
    newConversation()
    setAddress('usage')
    setUsagePage(true)
  }
  function openWorkflows() {
    setComposerKey((k) => k + 1)
    setFilesPage(false)
    newConversation()
    setAddress('workflows')
    setWorkflowsPage(true)
  }
  // A workflow's panel in a new chat. values and projectId: a rerun of an
  // earlier run in its project.
  function openDraft(workflow: Workflow, values: Record<string, string> = {}, projectId: string | null = null) {
    setComposerKey((k) => k + 1)
    setFilesPage(false)
    newConversation(projectId)
    setAddress(`workflow/${workflow.id}`)
    const existing = projectId
      ? schedules.find((s) => s.project_id === projectId && s.workflow_id === workflow.id)
      : undefined
    setDraft({ workflow, values, projectId, schedule: repeatStart(workflow, existing) })
  }

  // The server creates (or, for a rerun, refills) the project; chosen files are
  // added; then a new chat asks the workflow's question. With Repeat task on,
  // the project's schedule is created or updated; off, an existing one is paused.
  async function runWorkflow(run: Draft, values: Record<string, string>, picked: Picked[], choice: RepeatChoice) {
    if (!industry) return
    const { workflow } = run
    const { project_id, prompt } = await startWorkflow(industry.id, workflow.id, values, run.projectId)
    await refreshProjects()
    try {
      await addFilesToProject(project_id, picked)
      const { id, enabled } = run.schedule
      if (id && choice.on) await updateSchedule(id, { ...choice.repeat, inputs: values, enabled: true })
      else if (id && enabled) await updateSchedule(id, { enabled: false })
      else if (!id && choice.on) {
        const schedule = { industry: industry.id, workflow_id: workflow.id, inputs: values, project_id }
        await createSchedule({ ...schedule, repeat: choice.repeat })
      }
      if (id || choice.on) refreshSchedules()
    } finally {
      openProject(project_id)
    }
    ask(prompt, [], project_id, { industry: industry.id, id: workflow.id, title: workflow.title, inputs: values })
  }

  // Files from other projects or chats are copied into the project.
  async function addFilesToProject(projectId: string, picked: Picked[]) {
    for (const choice of picked) {
      if (choice.kind === 'upload') await uploadProjectFile(projectId, choice.file)
      else if (!(choice.file.project_id === projectId && choice.file.conversation_id === null)) {
        const response = await fetch(anyFileUrl(choice.file))
        if (!response.ok) throw new Error(`Could not read ${choice.file.name}`)
        await uploadProjectFile(projectId, new File([await response.blob()], choice.file.name))
      }
    }
  }

  async function refreshList() {
    setConversations(await listConversations().catch(() => []))
  }
  async function refreshProjects() {
    setProjects(await listProjects().catch(() => []))
  }

  async function open(id: string) {
    setDraft(null)
    setWorkflowsPage(false)
    setScheduledPage(false)
    // Only this chat's documents stay open.
    setDoc((d) => (d?.kind === 'chat' && d.conversationId === id ? d : null))
    setMaximizedDoc(null)
    setMaximizedFiles(false)
    setProposals([])
    selected.current = id
    streaming.current = null
    creating.current = null
    setAddress(id)
    try {
      const conversation = await getConversation(id)
      if (selected.current === id) {
        dispatch({ type: 'open', conversation })
        adoptIndustry(conversation.industry)
        setDisabledSources(conversation.disabled_sources ?? [])
      }
    } catch {
      if (selected.current === id) newConversation()
    }
  }

  // An empty chat, or (with projectId) the project's page.
  function newConversation(projectId: string | null = null) {
    setDraft(null)
    setWorkflowsPage(false)
    setScheduledPage(false)
    setUsagePage(false)
    // A project's document stays open on its page; anything else closes.
    setDoc((d) => (d?.kind === 'project' && d.projectId === projectId ? d : null))
    setMaximizedDoc(null)
    setMaximizedFiles(false)
    setProposals([])
    selected.current = null
    streaming.current = null
    creating.current = null
    setAddress(projectId ? `project/${projectId}` : null)
    dispatch({ type: 'new', projectId })
  }

  useEffect(() => {
    getMe()
      .then(setMe)
      .catch(() => setMe({ signed_in: true, hosted: false }))
    listConversations()
      .then(setConversations)
      .catch(() => {})
    listProjects()
      .then((list) => {
        setProjects(list)
        adoptIndustry(list.find((p) => p.id === location.hash.match(PROJECT_ADDRESS)?.[1])?.industry)
      })
      .catch(() => {})
    listSchedules()
      .then(setSchedules)
      .catch(() => {})
    const drafted = location.hash.match(WORKFLOW_ADDRESS)?.[1]
    listIndustries()
      .then((list) => {
        setIndustries(list)
        const current = localStorage.getItem('industry')
        const workflow = list.find((i) => i.id === current)?.workflows.find((w) => w.id === drafted)
        if (workflow) setDraft({ workflow, values: {}, projectId: null, schedule: repeatStart(workflow) })
      })
      .catch(() => {})
    const id = location.hash.slice(1)
    if (/^#industries\/./.test(location.hash)) setAddress(null)
    const page =
      PROJECT_ADDRESS.test(location.hash) ||
      INDUSTRY_ADDRESS.test(location.hash) ||
      WORKFLOW_ADDRESS.test(location.hash) ||
      location.hash === WORKFLOWS_ADDRESS ||
      location.hash === USAGE_ADDRESS ||
      SCHEDULED_ADDRESS.test(location.hash)
    if (id && !page && location.hash !== FILES_ADDRESS) open(id)
  }, [])


  // A new chat starts from the last data sources setting used in its industry.
  const shownSources = state.conversationId === null ? storedSources(industryId) : disabledSources
  // Workflow chats, and every chat in a project a workflow made, use the
  // workflow's data: no setting.
  const fixedSources =
    Boolean(state.turns[0]?.workflow) || Boolean(projects.find((p) => p.id === state.projectId)?.workflow)
  function changeSources(next: string[]) {
    setDisabledSources(next)
    if (industryId) localStorage.setItem(`dataSources.${industryId}`, JSON.stringify(next))
    const id = state.conversationId
    if (id !== null && !fixedSources) saveDisabledSources(id, next).catch(() => {})
  }

  // Load pending proposals when a chat opens or a turn ends; after a turn, open
  // the first one unless the pane is already reviewing.
  const wasBusy = useRef(false)
  useEffect(() => {
    const id = state.conversationId
    const turnEnded = wasBusy.current && !state.busy
    wasBusy.current = state.busy
    if (id === null || state.busy) return
    if (turnEnded) {
      setDocRefresh((n) => n + 1)
      setFilesRefresh((n) => n + 1)
    }
    listProposals(id).then(
      (list) => {
        if (selected.current !== id && state.conversationId !== id) return
        setProposals(list)
        if (turnEnded && list.length > 0) {
          setDoc((d) =>
            d?.kind === 'chat' && list.some((p) => p.path === d.path)
              ? d
              : { kind: 'chat', conversationId: id, path: list[0].path },
          )
        }
      },
      () => {},
    )
  }, [state.conversationId, state.busy])

  // Poll a running turn this page isn't streaming, every 1.5 s.
  useEffect(() => {
    const id = state.conversationId
    if (!state.busy || id === null || streaming.current === id) return
    const timer = setInterval(async () => {
      const conversation = await getConversation(id).catch(() => null)
      if (conversation && selected.current === id) dispatch({ type: 'open', conversation })
    }, 1500)
    return () => clearInterval(timer)
  }, [state.conversationId, state.busy])

  const bottom = useRef<HTMLDivElement>(null)
  useEffect(() => {
    bottom.current?.scrollIntoView({ behavior: 'smooth' })
  }, [state.turns])

  // The open conversation's id, creating it on the server if needed.
  // inProject: create it in this project regardless of page state (a workflow
  // run calls this before the page re-renders).
  function ensureConversation(inProject?: string): Promise<string> {
    if (inProject === undefined && state.conversationId !== null) return Promise.resolve(state.conversationId)
    // Concurrent callers share one creation request.
    const projectId = inProject ?? state.projectId
    creating.current ??= createConversation(projectId, industryId).then(
      (id) => {
        selected.current = id
        setAddress(id)
        const conversation = { id, title: '', busy: false, turns: [], project_id: projectId, industry: industryId }
        dispatch({ type: 'open', conversation })
        setDisabledSources(storedSources(industryId))
        refreshList()
        return id
      },
      (error) => {
        creating.current = null
        throw error
      },
    )
    return creating.current
  }

  async function upload(file: File): Promise<string> {
    return uploadFile(await ensureConversation(), file)
  }

  // inProject: see ensureConversation.
  // workflow: the run this question starts (kept on the turn).
  async function ask(question: string, files: string[] = [], inProject?: string, workflow?: WorkflowRun) {
    if (state.busy && inProject === undefined) return
    let id = state.conversationId
    let asked = false
    try {
      await flushDoc.current?.()
      id = await ensureConversation(inProject)
      // The open document by the agent's path (project/<name> in a project chat).
      let document: string | null = null
      if (doc?.kind === 'chat' && doc.conversationId === id) document = doc.path
      if (doc?.kind === 'project' && inProject === undefined && doc.projectId === state.projectId) {
        document = `project/${doc.name}`
        setDoc({ kind: 'chat', conversationId: id, path: document })
      }
      streaming.current = id // before 'ask': the polling effect skips streamed conversations
      stopper.current = new AbortController()
      dispatch({ type: 'ask', question, files, workflow })
      asked = true
      let first = true
      const events: AgentEvent[] = []
      // A workflow's data sources are fixed: none are sent.
      const sources = workflow || fixedSources ? undefined : shownSources
      const stream = sendMessage(id, question, files, stopper.current.signal, document, workflow, sources)
      for await (const agentEvent of stream) {
        if (first) {
          first = false
          refreshList() // refresh titles
        }
        events.push(agentEvent)
        if (streaming.current === id) dispatch({ type: 'event', event: agentEvent })
      }
      // A workflow run ends with its report open beside the answer.
      const report = workflow && finalFiles(events).findLast((f) => /\.md$/i.test(f.path))
      if (report && streaming.current === id) setDoc({ kind: 'chat', conversationId: id, path: report.path })
    } catch (error) {
      // Stop, network failure, or an HTTP error.
      const stopped = error instanceof DOMException && error.name === 'AbortError'
      const message = stopped ? 'Stopped.' : String(error)
      if (!asked) {
        // Failed before the turn was added: add it to show the error.
        dispatch({ type: 'ask', question, files, workflow })
        dispatch({ type: 'event', event: { type: 'error', message } })
      } else if (streaming.current === id) {
        dispatch({ type: 'event', event: { type: 'error', message } })
      }
    } finally {
      if (streaming.current === id) streaming.current = null
      refreshList()
      refreshSchedules()
      refreshMe() // the question may have used the last one
    }
  }

  const projectName =
    state.projectId && state.turns.length === 0 ? projects.find((p) => p.id === state.projectId)?.name : undefined

  const sources = industries.find((i) => i.id === industryId)?.data_sources ?? []
  // Hosted mode: why no question can be asked now (a usage limit), and whether
  // the open project is someone else's demo.
  const lockedMessage = me?.hosted && me.live && !me.live.available ? me.live.message : null
  const viewingDemo = Boolean(projects.find((p) => p.id === state.projectId)?.read_only)
  const canSchedule = !me?.hosted || me.user?.role === 'owner'
  const composer = viewingDemo ? (
    <DemoNotice />
  ) : lockedMessage ? (
    <LockedNotice message={lockedMessage} />
  ) : (
    <div>
      <div className="relative z-[1]">
        <Composer
          key={composerKey}
          onSend={ask}
          onStop={() => stopper.current?.abort()}
          upload={upload}
          live={state.live}
          disabled={state.busy}
          placeholder={projectName ? `New chat in ${projectName}` : undefined}
          context={
            doc && (
              <span className="inline-flex max-w-full items-center gap-1.5 rounded-full bg-gray-100 px-2.5 py-1 text-xs text-gray-600">
                <FileIcon className="size-3.5 shrink-0" />
                <span className="truncate">Editing {docName(doc)}</span>
                <button
                  type="button"
                  onClick={closeDoc}
                  aria-label="Close document"
                  className="rounded-full p-0.5 hover:bg-gray-200"
                >
                  <CrossIcon className="size-3" />
                </button>
              </span>
            )
          }
        />
      </div>
      {!fixedSources && (
        <ContextBar sources={sources} disabled={shownSources} onChange={changeSources} locked={state.busy} />
      )}
      {me?.hosted && me.live?.runs_left != null && (
        <p className="mt-2 text-center text-xs text-gray-500">
          {me.live.runs_left === 1 ? '1 free question' : `${me.live.runs_left} free questions`} in this demo
        </p>
      )}
    </div>
  )

  // Changes waiting for review in documents that aren't on screen.
  const unseen = proposals.filter((p) => !(doc?.kind === 'chat' && doc.path === p.path))
  const reviewBanner = unseen.length > 0 && state.conversationId && (
    <div className="mb-2 flex flex-wrap items-center gap-2 rounded-2xl border border-blue-200 bg-blue-50 px-4 py-2 text-sm text-blue-900">
      {unseen.map((p) => (
        <span key={p.id} className="flex items-center gap-2">
          The agent proposed changes to {p.path.split('/').pop()}
          <button
            onClick={() => setDoc({ kind: 'chat', conversationId: state.conversationId!, path: p.path })}
            className="rounded-full bg-blue-600 px-3 py-0.5 text-xs text-white hover:bg-blue-700"
          >
            Review
          </button>
        </span>
      ))}
    </div>
  )

  function closeDoc() {
    setDoc(null)
    setMaximizedDoc(null)
    setMaximizedFiles(false)
    setFilesRefresh((n) => n + 1)
  }

  function openDocument(path: string) {
    if (state.conversationId) setDoc({ kind: 'chat', conversationId: state.conversationId, path })
  }

  // The right pane: the open document or sheet, else (in a project) its Files.
  let pane = null
  // Maximized: the whole main area. Else draggable (default 46%, max 760 px),
  // leaving at least 360 px beside it.
  const frame = (content: ReactNode) =>
    maximized ? (
      <div className="h-full min-w-0 flex-1">{content}</div>
    ) : (
      <Resizable
        edge="left"
        width={paneWidth}
        onWidth={setPaneWidth}
        min={320}
        max={(space) => space - 360}
        style={{
          width: '46%',
          maxWidth: paneWidth ? 'calc(100% - 360px)' : 'min(760px, calc(100% - 360px))',
        }}
        className="h-full"
      >
        {content}
      </Resizable>
    )
  const projectId = filesPage ? null : state.projectId
  const filesKey = state.turns.length === 0 ? 'page' : 'chat'
  const maximized = doc ? sameDoc(doc, maximizedDoc) : projectId !== null && maximizedFiles
  if (doc) {
    let download: string | null = null
    if (doc.kind === 'project') download = projectFileUrl(doc.projectId, doc.name)
    else if (doc.path.startsWith('project/') && state.projectId)
      download = projectFileUrl(state.projectId, doc.path.slice('project/'.length))
    else if (doc.path.startsWith('uploads/'))
      download = `/api/conversations/${doc.conversationId}/files/${doc.path.split('/').map(encodeURIComponent).join('/')}`
    else download = fileUrl(doc.conversationId, doc.path)
    const proposal = doc.kind === 'chat' ? (proposals.find((p) => p.path === doc.path) ?? null) : null
    const shared = {
      doc,
      download,
      conversationId: doc.kind === 'chat' ? doc.conversationId : '',
      locked: state.busy,
      refresh: docRefresh,
      flushRef: flushDoc,
      onResolved: () => setProposals((list) => list.filter((p) => p.id !== proposal?.id)),
      onClose: closeDoc, // in a project: back to the Files list
      backLabel: projectId ? 'Files' : undefined,
      maximized,
      onToggleMaximize: () => setMaximizedDoc(maximized ? null : doc),
    }
    pane = frame(
      <Suspense fallback={<div className="h-full border-l border-gray-200 bg-gray-50/50" />}>
        {isSheet(docName(doc)) ? (
          <SheetPane key={JSON.stringify(doc)} {...shared} proposal={proposal?.kind === 'sheet' ? proposal : null} />
        ) : (
          <DocumentPane {...shared} proposal={proposal?.kind === 'document' ? proposal : null} />
        )}
      </Suspense>,
    )
  } else if (projectId) {
    const collapsed = filesCollapsed[filesKey]
    const conversationId = state.conversationId
    const files = (
      <FilesPane
        key={projectId}
        projectId={projectId}
        refresh={filesRefresh}
        collapsed={collapsed}
        onToggleCollapsed={() => {
          localStorage.setItem(`filesPane.${filesKey}`, collapsed ? 'open' : 'collapsed')
          setFilesCollapsed((c) => ({ ...c, [filesKey]: !collapsed }))
        }}
        maximized={maximized}
        onToggleMaximize={() => setMaximizedFiles(!maximized)}
        // In a chat, a project file opens as project/<name>, editable by the agent.
        onOpenDocument={(name) =>
          setDoc(
            conversationId && state.turns.length > 0
              ? { kind: 'chat', conversationId, path: `project/${name}` }
              : { kind: 'project', projectId, name },
          )
        }
        onOpenChat={(id) => switchTo(id)}
      />
    )
    pane = collapsed ? <div className="h-full w-11 shrink-0">{files}</div> : frame(files)
  }

  const industry = industries.find((i) => i.id === industryId)
  const inIndustry = (item: { industry?: string | null }) => item.industry === industryId
  const sidebarProjects = projects.filter((p) => inIndustry(p) && !p.read_only)
  const demoProjects = projects.filter((p) => inIndustry(p) && p.read_only)
  // Project chats are listed on the project page.
  const looseChats = conversations.filter((c) => !c.project_id && inIndustry(c))
  // The workflow a turn ran (from any industry), if it still exists.
  const findWorkflow = (run?: WorkflowRun) =>
    run && industries.find((i) => i.id === run.industry)?.workflows.find((w) => w.id === run.id)

  // Under a successful, unscheduled workflow run: the schedule offer.
  const scheduleOffer = (turn: Turn) => {
    const run = turn.workflow
    const workflow = findWorkflow(run)
    const ended = turn.events.some((e) => e.type === 'done')
    const failed = turn.events.some((e) => e.type === 'error')
    if (!run || !workflow || run.scheduled || !state.projectId || !ended || failed || !canSchedule) return null
    const existing = schedules.find((s) => s.project_id === state.projectId && s.workflow_id === run.id)
    return (
      <ScheduleOffer
        // Remounted when the saved schedule changes.
        key={JSON.stringify([state.projectId, existing?.id, existing?.enabled, existing?.repeat])}
        industryId={run.industry}
        workflow={workflow}
        projectId={state.projectId}
        inputs={run.inputs}
        existing={existing}
        onSaved={refreshSchedules}
      />
    )
  }

  // The sidebar's top links, also shown on the collapsed rail.
  const navItems = [
    { id: 'chat', label: 'New chat', icon: <NewChatIcon />, active: false },
    { id: 'workflows', label: 'Workflows', icon: <WorkflowIcon />, active: workflowsPage },
    ...(canSchedule ? [{ id: 'scheduled', label: 'Scheduled', icon: <ClockIcon />, active: scheduledPage }] : []),
    { id: 'files', label: 'Files', icon: <FilesIcon />, active: filesPage },
  ]
  function navigate(id: string) {
    if (id === 'chat') switchTo(null)
    else if (id === 'workflows') openWorkflows()
    else if (id === 'scheduled') openScheduled()
    else openFiles()
  }

  if (me === null) return null // a moment: is anyone signed in?
  if (me.hosted && !me.signed_in) return <SignInPage me={me} />

  // Also shown when the saved industry no longer exists.
  if (landing || (industryId !== null && industries.length > 0 && !industry)) {
    return <IndustryLanding industries={industries} onChoose={chooseIndustry} />
  }

  return (
    <div className="flex h-screen">
      {sidebarCollapsed ? (
        <aside className="flex h-screen w-14 shrink-0 flex-col items-center gap-1 bg-snowflake-navy py-2 text-white">
          <button
            onClick={toggleSidebar}
            title="Expand sidebar"
            aria-label="Expand sidebar"
            className="mb-2 grid size-10 place-items-center rounded-lg text-white/80 hover:bg-white/10 hover:text-white"
          >
            <SidebarIcon className="size-5" />
          </button>
          {navItems.map((item) => (
            <button
              key={item.label}
              onClick={() => navigate(item.id)}
              title={item.label}
              aria-label={item.label}
              className={`grid size-10 place-items-center rounded-lg ${
                item.active ? 'bg-snowflake/20 text-white' : 'text-white/80 hover:bg-white/10 hover:text-white'
              }`}
            >
              {item.icon}
            </button>
          ))}
        </aside>
      ) : (
        <Resizable
          edge="right"
          width={sidebarWidth}
          onWidth={setSidebarWidth}
          min={200}
          max={(space) => Math.min(480, space / 3)}
          style={{ width: 256 }}
          className="h-screen"
        >
          <aside className="flex h-full flex-col bg-snowflake-navy p-2 text-white">
            <div className="mb-2 flex items-center gap-1 border-b border-white/10 pb-2">
              <div className="min-w-0 flex-1">
                <IndustrySwitcher
                  industries={industries}
                  current={industry}
                  onChoose={chooseIndustry}
                  onAll={showLanding}
                />
              </div>
              <button
                onClick={toggleSidebar}
                title="Collapse sidebar"
                aria-label="Collapse sidebar"
                className="grid size-9 shrink-0 place-items-center rounded-lg text-white/70 hover:bg-white/10 hover:text-white"
              >
                <SidebarIcon className="size-[18px]" />
              </button>
            </div>
            {navItems.map((item) => (
              <button
                key={item.label}
                onClick={() => navigate(item.id)}
                className={`flex items-center gap-2 rounded-lg px-3 py-2 text-left text-sm ${
                  item.active ? 'bg-snowflake/20 text-white' : 'text-white/80 hover:bg-white/10 hover:text-white'
                }`}
              >
                {item.icon}
                {item.label}
              </button>
            ))}
            <nav className="flex-1 space-y-0.5 overflow-y-auto">
              <SectionToggle name="Projects" open={sections.projects} onToggle={() => toggleSection('projects')} />
              {sections.projects && (
                <>
                  <NewProjectButton
                    onCreate={async (name, instructions) => {
                      const id = await createProject(name, industryId, instructions)
                      await refreshProjects()
                      openProject(id)
                    }}
                  />
                  {sidebarProjects.map((p) => (
                    <SidebarItem
                      key={p.id}
                      label={p.name}
                      icon={<FolderIcon className="size-4 shrink-0 text-snowflake" />}
                      active={p.id === state.projectId}
                      menuLabel="Project options"
                      deleteTitle="Delete project?"
                      deleteMessage={`"${p.name}" will be permanently deleted, with its chats, files and schedules.`}
                      onOpen={() => openProject(p.id)}
                      onRename={async (name) => {
                        await updateProject(p.id, { name })
                        await refreshProjects()
                        setProjectsVersion((v) => v + 1)
                      }}
                      onDelete={async () => {
                        await deleteProject(p.id)
                        if (state.projectId === p.id) switchTo(null)
                        await Promise.all([refreshProjects(), refreshList(), refreshSchedules()])
                        setFilesRefresh((n) => n + 1)
                      }}
                      // Hosted owners: show the project to every user, read-only.
                      extraItems={
                        me.hosted && me.user?.role === 'owner'
                          ? [
                              {
                                label: p.demo ? 'Stop showing as demo' : 'Show as demo',
                                onClick: async () => {
                                  await updateProject(p.id, { demo: !p.demo })
                                  await refreshProjects()
                                },
                              },
                            ]
                          : []
                      }
                    />
                  ))}
                </>
              )}
              {demoProjects.length > 0 && (
                <h3 className="mt-5 mb-1 px-3 py-0.5 text-xs font-medium tracking-wide text-white/65 uppercase">
                  Demo projects
                </h3>
              )}
              {demoProjects.map((p) => (
                <SidebarItem
                  key={p.id}
                  label={p.name}
                  icon={<FolderIcon className="size-4 shrink-0 text-snowflake" />}
                  active={p.id === state.projectId}
                  menuLabel="Project options"
                  deleteTitle=""
                  deleteMessage=""
                  onOpen={() => openProject(p.id)}
                  onRename={async () => {}}
                  onDelete={async () => {}}
                  readOnly
                />
              ))}
              {looseChats.length > 0 && (
                <SectionToggle name="Chats" open={sections.chats} onToggle={() => toggleSection('chats')} />
              )}
              {sections.chats &&
                looseChats.map((c) => (
                  <SidebarItem
                    key={c.id}
                    label={c.title}
                    active={c.id === state.conversationId}
                    menuLabel="Chat options"
                    deleteTitle="Delete chat?"
                    deleteMessage={`"${c.title}" will be permanently deleted, with its files.`}
                    onOpen={() => switchTo(c.id)}
                    onRename={async (title) => {
                      await renameConversation(c.id, title)
                      await refreshList()
                    }}
                    onDelete={async () => {
                      await deleteConversation(c.id)
                      if (state.conversationId === c.id) switchTo(null)
                      await refreshList()
                      setFilesRefresh((n) => n + 1)
                    }}
                  />
                ))}
            </nav>
            {me.hosted && me.signed_in && me.user && <UserMenu me={me} onUsage={openUsage} />}
          </aside>
        </Resizable>
      )}

      <main className="flex h-screen min-w-0 flex-1">
        <div className={`min-w-0 flex-1 flex-col ${maximized ? 'hidden' : 'flex'}`}>
          {filesPage ? (
            <FilesPage
              projects={sidebarProjects}
              industryId={industryId}
              openDoc={doc}
              refresh={filesRefresh}
              onOpenDocument={(d) => {
                setMaximizedDoc(null)
                setDoc(d)
              }}
              onDeleted={(file) => {
                if (sameDoc(docOf(file), doc)) closeDoc()
              }}
              onOpenChat={(id) => switchTo(id)}
              onOpenProject={openProject}
            />
          ) : usagePage ? (
            <UsagePage />
          ) : workflowsPage ? (
            <WorkflowsPage industry={industry} onOpen={(workflow) => openDraft(workflow)} />
          ) : scheduledPage ? (
            <ScheduledPage
              schedules={schedules.filter(inIndustry)}
              industry={industry}
              onRefresh={refreshSchedules}
              onNew={(workflow) => openScheduleDraft(workflow)}
              onEdit={(schedule) => {
                const workflow = findWorkflow({ ...schedule, id: schedule.workflow_id, title: '' })
                if (workflow) openScheduleDraft(workflow, schedule)
              }}
              onOpenChat={(id) => switchTo(id)}
            />
          ) : draft && state.turns.length === 0 ? (
            <WorkflowPanel
              key={JSON.stringify([draft.workflow.id, draft.projectId, draft.schedule.id, draft.saveOnly])}
              draft={draft}
              canRepeat={canSchedule}
              locked={lockedMessage}
              onRun={(values, picked, choice) =>
                draft.saveOnly
                  ? saveSchedule(draft, values, picked, choice)
                  : runWorkflow(draft, values, picked, choice)
              }
              onCancel={() =>
                draft.saveOnly ? openScheduled(draft.schedule.id) : draft.projectId ? openProject(draft.projectId) : switchTo(null)
              }
            />
          ) : state.turns.length === 0 && state.projectId ? (
            <ProjectPage
              key={state.projectId}
              projectId={state.projectId}
              version={projectsVersion}
              composer={composer}
              onOpenChat={(id) => switchTo(id)}
              onRenamed={refreshProjects}
              industries={industries}
            />
          ) : state.turns.length === 0 ? (
            // New chat: the composer, then the industry's workflows (or example questions).
            <div className="flex-1 overflow-y-auto">
              <div className="mx-auto flex max-w-3xl flex-col items-center px-4 pt-[16vh] pb-12">
                <h2 className="mb-8 text-3xl font-medium text-gray-800">What would you like to work on?</h2>
                <div className="w-full">{composer}</div>
                {industry && industry.workflows.length > 0 ? (
                  <section className="mt-12 w-full">
                    <div className="mb-3 flex items-baseline justify-between">
                      <h3 className="text-sm font-medium text-gray-500">Workflows</h3>
                      {industry.workflows.length > 3 && (
                        <button onClick={openWorkflows} className="text-sm text-gray-500 hover:text-gray-800">
                          View all
                        </button>
                      )}
                    </div>
                    <WorkflowCards
                      workflows={industry.workflows.slice(0, 3)}
                      onOpen={(workflow) => openDraft(workflow)}
                    />
                  </section>
                ) : (
                  <div className="mt-4 flex flex-wrap justify-center gap-2">
                    {(industry?.suggestions ?? []).map((suggestion) => (
                      <button
                        key={suggestion}
                        onClick={() => ask(suggestion)}
                        className="rounded-full border border-gray-200 px-4 py-2 text-sm text-gray-600 hover:bg-gray-50"
                      >
                        {suggestion}
                      </button>
                    ))}
                  </div>
                )}
              </div>
            </div>
          ) : (
            <>
              {state.projectId && (
                <div className="flex min-w-0 items-center gap-1.5 px-5 py-3 text-sm text-gray-500">
                  <button
                    onClick={() => openProject(state.projectId!)}
                    className="flex shrink-0 items-center gap-1.5 rounded-lg px-1.5 py-0.5 hover:bg-gray-100 hover:text-gray-800"
                  >
                    <FolderIcon className="size-4" />
                    {projects.find((p) => p.id === state.projectId)?.name ?? 'Project'}
                  </button>
                  <span>/</span>
                  <span className="truncate px-1.5 text-gray-800">
                    {conversations.find((c) => c.id === state.conversationId)?.title ?? state.turns[0]?.question}
                  </span>
                </div>
              )}
              <div className="flex-1 overflow-y-auto">
                <div className="mx-auto max-w-3xl space-y-10 px-4 py-8">
                  {state.turns.map((turn, i) => (
                    <TurnView
                      key={i}
                      turn={turn}
                      workflow={findWorkflow(turn.workflow)}
                      onEditParameters={
                        turn.workflow && state.projectId
                          ? (workflow) => openDraft(workflow, turn.workflow!.inputs, state.projectId)
                          : undefined
                      }
                      conversationId={state.conversationId ?? ''}
                      inProject={state.projectId !== null}
                      onOpenDocument={openDocument}
                      onSavedToProject={() => setFilesRefresh((n) => n + 1)}
                      after={i === state.turns.length - 1 ? scheduleOffer(turn) : null}
                    />
                  ))}
                  <div ref={bottom} />
                </div>
              </div>
              {/* ::before fades messages scrolling under the composer. */}
              <div className="relative mx-auto w-full max-w-3xl px-4 pb-3 before:pointer-events-none before:absolute before:inset-x-0 before:-top-8 before:h-8 before:bg-linear-to-t before:from-white">
                {reviewBanner}
                {composer}
                <p className="mt-2 text-center text-xs text-gray-400">
                  The agent can make mistakes. Check important numbers.
                </p>
              </div>
            </>
          )}
        </div>
        {pane}
      </main>
    </div>
  )
}

// One turn: the question, progress, the answer, then its files (shown once the
// turn is over). A workflow run shows its inputs in place of the question, an
// activity log, and its deliverables before the answer.
function TurnView({
  turn,
  workflow,
  onEditParameters,
  conversationId,
  inProject,
  onOpenDocument,
  onSavedToProject,
  after,
}: {
  turn: Turn
  after?: ReactNode
  workflow?: Workflow
  onEditParameters?: (workflow: Workflow) => void
  conversationId: string
  inProject: boolean
  onOpenDocument: (path: string) => void
  onSavedToProject: () => void // a file was copied into the project
}) {
  const finished = turn.events.some((e) => e.type === 'done' || e.type === 'error')
  const lastTool = turn.events.findLastIndex((e) => e.type === 'tool_start')
  const files = finished ? finalFiles(turn.events) : []
  const artifacts = (only?: 'deliverables' | 'rest', heading?: string) => (
    <Artifacts
      files={files}
      only={only}
      heading={heading}
      conversationId={conversationId}
      inProject={inProject}
      onOpenDocument={onOpenDocument}
      onSavedToProject={onSavedToProject}
    />
  )
  const deliverables = files.filter((f) => isDocument(f.path) || isSheet(f.path))
  return (
    <section className="space-y-3">
      {turn.workflow ? (
        <ParameterSummary
          run={turn.workflow}
          workflow={workflow}
          onEdit={onEditParameters && workflow ? () => onEditParameters(workflow) : undefined}
        />
      ) : (
      <div className="flex flex-col items-end gap-2">
        {turn.files && turn.files.length > 0 && (
          <div className="flex flex-wrap justify-end gap-2">
            {turn.files.map((name) =>
              isSheet(name) ? (
                <button
                  key={name}
                  onClick={() => onOpenDocument(`uploads/${name}`)}
                  title="Open to view and edit"
                  className="rounded-2xl text-left hover:opacity-80"
                >
                  <FileChip name={name} />
                </button>
              ) : (
                <FileChip key={name} name={name} />
              ),
            )}
          </div>
        )}
        <p className="max-w-[75%] rounded-3xl bg-gray-100 px-5 py-2.5 whitespace-pre-wrap">{turn.question}</p>
      </div>
      )}
      <Progress events={turn.events} finished={finished} activity={Boolean(turn.workflow)} />
      {turn.workflow && deliverables.length > 0 && artifacts('deliverables', 'Deliverables')}
      {turn.events.map((event, i) => {
        switch (event.type) {
          case 'text_delta':
            // Text before a later tool call is hidden (working notes).
            if (i < lastTool) return null
            return <Markdown key={i} text={event.text} conversationId={conversationId} />
          case 'answer':
            return <Markdown key={i} text={event.text} conversationId={conversationId} />
          case 'error':
            // Stop is shown in gray.
            if (event.message.startsWith('Stopped')) {
              return (
                <p key={i} className="text-sm text-gray-400 italic">
                  Stopped
                </p>
              )
            }
            return (
              <p key={i} className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">
                {event.message}
              </p>
            )
          default:
            return null
        }
      })}
      {finished && artifacts(turn.workflow ? 'rest' : undefined)}
      {after}
    </section>
  )
}

// Each file the turn's tools made, with the id of the last call that wrote it.
function finalFiles(events: AgentEvent[]): { path: string; version: string }[] {
  const latest = new Map<string, string>()
  for (const event of events) {
    if (event.type !== 'tool_end') continue
    for (const path of event.artifacts) {
      latest.delete(path) // ordered by last write
      latest.set(path, event.id)
    }
  }
  return [...latest].map(([path, version]) => ({ path, version }))
}

// Charts and pictures inline, reports and tables as cards, other files as
// links. A chart's x.png is hidden. only: 'deliverables' (reports and tables)
// or 'rest'; all if omitted. heading: the deliverables' heading, shown with
// their cards in a grid.
function Artifacts({
  files,
  only,
  heading,
  conversationId,
  inProject,
  onOpenDocument,
  onSavedToProject,
}: {
  files: { path: string; version: string }[]
  only?: 'deliverables' | 'rest'
  heading?: string
  conversationId: string
  inProject: boolean
  onOpenDocument: (path: string) => void
  onSavedToProject: () => void // a file was copied into the project
}) {
  // The save state of each report and table card.
  const [saves, setSaves] = useState<Record<string, SaveStatus>>({})
  const paths = files.map((f) => f.path)
  const pictures = new Set(paths.filter(isChart).map((p) => p.replace(/\.vl\.json$/i, '.png')))
  const shown = files.filter(({ path }) => {
    if (!fileUrl(conversationId, path) || pictures.has(path)) return false
    const deliverable = isDocument(path) || isSheet(path)
    return !((only === 'deliverables' && !deliverable) || (only === 'rest' && deliverable))
  })
  const documents = shown.filter(({ path }) => isDocument(path) || isSheet(path))
  const unsaved = documents.filter(({ path }) => saves[path]?.state !== 'saved')

  async function save(path: string) {
    const before = saves[path] ?? { state: 'idle' }
    setSaves((all) => ({ ...all, [path]: { state: 'saving' } }))
    const after = await toggleSave(conversationId, path, before)
    setSaves((all) => ({ ...all, [path]: after }))
    if (after.state !== 'failed') onSavedToProject()
  }
  // Save the rest, or, when all are saved, remove them all from the project.
  async function saveAll() {
    const targets = unsaved.length ? unsaved : documents
    for (const { path } of targets) if (saves[path]?.state !== 'saving') await save(path)
  }

  const saveAllButton = inProject && documents.length > 1 && (
    <button
      type="button"
      onClick={saveAll}
      disabled={documents.some(({ path }) => saves[path]?.state === 'saving')}
      title={unsaved.length === 0 ? 'Saved to the project. Click to remove them.' : 'Save all to project'}
      className="flex items-center gap-1.5 rounded-full border border-gray-200 px-3 py-1 text-xs text-gray-600 hover:bg-gray-50 disabled:opacity-60 disabled:hover:bg-transparent"
    >
      <BookmarkIcon className={`size-3.5 ${unsaved.length === 0 ? 'fill-current' : ''}`} />
      {unsaved.length === 0 ? 'All saved' : 'Save all'}
    </button>
  )

  // A report or table: the whole card opens it in the side pane.
  const card = (path: string) => {
    const url = fileUrl(conversationId, path)!
    const name = path.split('/').pop()!
    const title = name.replace(/\.[^.]+$/, '')
    return (
      <div
        key={path}
        role="button"
        tabIndex={0}
        aria-label={`Open ${title}`}
        onClick={() => onOpenDocument(path)}
        onKeyDown={(event) => {
          if (event.target === event.currentTarget && (event.key === 'Enter' || event.key === ' ')) {
            event.preventDefault()
            onOpenDocument(path)
          }
        }}
        className={`flex w-full cursor-pointer items-center gap-3 rounded-2xl border border-gray-200 bg-white p-2 pr-3 transition hover:border-gray-300 hover:bg-gray-50 ${
          heading ? '' : 'max-w-md'
        }`}
      >
        <FileTile name={path} />
        <span className="min-w-0 flex-1">
          <span className={`block text-sm font-medium ${heading ? 'line-clamp-2 break-words' : 'truncate'}`}>
            {title}
          </span>
          <span className="block truncate text-xs text-gray-500">{isSheet(path) ? 'Spreadsheet' : 'Document'}</span>
        </span>
        <a
          href={url}
          download
          onClick={(event) => event.stopPropagation()}
          aria-label={`Download ${name}`}
          title="Download"
          className="grid size-8 shrink-0 place-items-center rounded-lg text-gray-500 hover:bg-gray-200/60 hover:text-gray-800"
        >
          <DownloadIcon className="size-4" />
        </a>
        {inProject && <SaveChip status={saves[path] ?? { state: 'idle' }} onToggle={() => save(path)} />}
      </div>
    )
  }

  if (heading) {
    return (
      <div className="space-y-2 pt-1">
        <div className="flex items-center justify-between gap-2">
          <h3 className="text-sm font-medium text-gray-500">{heading}</h3>
          {saveAllButton}
        </div>
        <div className="grid gap-2 sm:grid-cols-2">{documents.map(({ path }) => card(path))}</div>
      </div>
    )
  }

  const firstDocument = documents[0]?.path
  return shown.map(({ path, version }) => {
    const url = fileUrl(conversationId, path)!
    if (isDocument(path) || isSheet(path)) {
      // The reports and tables together, where the first one is.
      if (path !== firstDocument) return null
      return (
        <div key={path} className="space-y-2">
          {saveAllButton && <div className="flex max-w-md justify-end">{saveAllButton}</div>}
          {documents.map((d) => card(d.path))}
        </div>
      )
    }
    const save = inProject && <SaveButton conversationId={conversationId} path={path} onSaved={onSavedToProject} />
    if (isChart(path)) {
      const name = path
        .split('/')
        .pop()!
        .replace(/\.vl\.json$/i, '')
      return (
        <figure key={path} className="space-y-1.5">
          <Suspense fallback={<div className="h-72 animate-pulse rounded-xl border border-gray-200 bg-gray-50" />}>
            <ChartView
              url={`${url}?v=${version}`}
              name={name}
              actions={
                inProject && <SaveIconButton conversationId={conversationId} path={path} onSaved={onSavedToProject} />
              }
            />
          </Suspense>
        </figure>
      )
    }
    if (isImage(path)) {
      // "?v=<tool call id>" busts the cache when a later turn overwrites the file.
      return (
        <figure key={path} className="space-y-1.5">
          <img src={`${url}?v=${version}`} alt={path} className="max-w-full rounded-xl border border-gray-200" />
          {save}
        </figure>
      )
    }
    return (
      <div key={path} className="flex flex-wrap items-center gap-2">
        <a
          href={url}
          download
          className="flex w-fit items-center gap-3 rounded-xl border border-gray-200 px-4 py-2.5 text-sm hover:bg-gray-50"
        >
          <DownloadIcon className="size-4 text-gray-500" />
          {path.split('/').pop()}
        </a>
        {save}
      </div>
    )
  })
}

// A chart toolbar's Save to project button: a bookmark, filled once saved.
function SaveIconButton({
  conversationId,
  path,
  onSaved,
}: {
  conversationId: string
  path: string
  onSaved: () => void // the project's files changed
}) {
  const [status, setStatus] = useState<SaveStatus>({ state: 'idle' })
  async function toggle() {
    const before = status
    setStatus({ state: 'saving' })
    const after = await toggleSave(conversationId, path, before)
    setStatus(after)
    if (after.state !== 'failed') onSaved()
  }
  const saved = status.state === 'saved'
  return (
    <button
      type="button"
      onClick={toggle}
      disabled={status.state === 'saving'}
      aria-label={saveLabel(status)}
      aria-pressed={saved}
      title={saveLabel(status)}
      className={`${TOOLBAR_BUTTON} ${saved ? 'text-gray-800' : ''} ${status.state === 'failed' ? 'text-red-600' : ''}`}
    >
      <BookmarkIcon className={`size-4 ${saved ? 'fill-current' : ''}`} />
    </button>
  )
}

// A report or table card's save button (in place of the old Open button).
function SaveChip({ status, onToggle }: { status: SaveStatus; onToggle: () => void }) {
  const saved = status.state === 'saved'
  return (
    <button
      type="button"
      onClick={(event) => {
        event.stopPropagation()
        onToggle()
      }}
      disabled={status.state === 'saving'}
      aria-pressed={saved}
      title={saveLabel(status)}
      className={`flex shrink-0 items-center gap-1.5 rounded-full border bg-white px-3 py-1 text-xs hover:bg-gray-100 disabled:opacity-60 ${
        status.state === 'failed' ? 'border-red-200 text-red-600' : 'border-gray-200 text-gray-600'
      }`}
    >
      <BookmarkIcon className={`size-3.5 ${saved ? 'fill-current' : ''}`} />
      {saved ? 'Saved' : status.state === 'saving' ? 'Saving…' : status.state === 'failed' ? 'Retry' : 'Save'}
    </button>
  )
}

// saved: names are the files the save copied (to unsave them).
type SaveStatus =
  | { state: 'idle' }
  | { state: 'saving' }
  | { state: 'saved'; name: string; names: string[] }
  | { state: 'failed'; message: string }

// Save the file to the chat's project, or, if `status` is saved, undo that.
async function toggleSave(conversationId: string, path: string, status: SaveStatus): Promise<SaveStatus> {
  try {
    if (status.state === 'saved') {
      await unsaveFromProject(conversationId, status.names)
      return { state: 'idle' }
    }
    return { state: 'saved', ...(await saveToProject(conversationId, path)) }
  } catch (error) {
    return { state: 'failed', message: error instanceof Error ? error.message : String(error) }
  }
}

function saveLabel(status: SaveStatus): string {
  if (status.state === 'saved') return `Saved to the project as ${status.name}. Click to remove it.`
  if (status.state === 'failed') return `Couldn't save: ${status.message}`
  return status.state === 'saving' ? 'Saving…' : 'Save to project'
}

function SaveButton({ conversationId, path, onSaved }: { conversationId: string; path: string; onSaved: () => void }) {
  const [status, setStatus] = useState<SaveStatus>({ state: 'idle' })

  async function save() {
    setStatus({ state: 'saving' })
    try {
      setStatus({ state: 'saved', ...(await saveToProject(conversationId, path)) })
      onSaved()
    } catch (error) {
      setStatus({ state: 'failed', message: error instanceof Error ? error.message : String(error) })
    }
  }

  if (status.state === 'saved') {
    return (
      <p className="flex w-fit items-center gap-1.5 px-1 text-xs text-gray-500">
        <CheckIcon className="size-3.5 text-green-600" />
        Saved to the project as {status.name}
      </p>
    )
  }
  return (
    <button
      onClick={save}
      disabled={status.state === 'saving'}
      title={status.state === 'failed' ? status.message : undefined}
      className={`flex w-fit items-center gap-1.5 rounded-full border px-3 py-1 text-xs hover:bg-gray-50 disabled:opacity-60 ${
        status.state === 'failed' ? 'border-red-200 text-red-600' : 'border-gray-200 text-gray-600'
      }`}
    >
      <BookmarkIcon className="size-3.5" />
      {status.state === 'saving'
        ? 'Saving…'
        : status.state === 'failed'
          ? `Couldn't save: ${status.message}`
          : 'Save to project'}
    </button>
  )
}

// A collapsible sidebar heading. The chevron shows on hover and while collapsed.
function SectionToggle({ name, open, onToggle }: { name: string; open: boolean; onToggle: () => void }) {
  return (
    <button
      onClick={onToggle}
      aria-expanded={open}
      className="group mt-5 mb-1 flex w-full items-center gap-1 rounded-md px-3 py-0.5 text-left text-xs font-medium tracking-wide text-white/65 uppercase hover:text-white"
    >
      {name}
      <ChevronIcon
        className={`size-3 transition-transform ${open ? 'rotate-90 opacity-0 group-hover:opacity-100' : ''}`}
      />
    </button>
  )
}

// A width in px persisted under `key` (null: default).
function useStoredWidth(key: string): [number | null, (width: number | null) => void] {
  const [width, setWidth] = useState<number | null>(() => Number(localStorage.getItem(key)) || null)
  function change(next: number | null) {
    setWidth(next)
    if (next) localStorage.setItem(key, String(next))
    else localStorage.removeItem(key)
  }
  return [width, change]
}
