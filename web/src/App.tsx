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
  sendMessage,
  startWorkflow,
  uploadProjectFile,
  uploadFile,
} from './api'
import Composer from './Composer'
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
import { Progress } from './ToolCard'
import WorkflowPanel, { type Draft, type Picked, type RepeatChoice, ParameterSummary } from './WorkflowPanel'

// vega is large: load it only when the first chart appears.
const ChartView = lazy(() => import('./ChartView'))
// The editor too: only when a document is opened.
const DocumentPane = lazy(() => import('./DocumentPane'))
// And the grid, for CSV and Excel files.
const SheetPane = lazy(() => import('./SheetPane'))

// The conversation on screen. `conversationId` is null for a new conversation
// that has no question yet (it is created on the server at the first one).
// `projectId`: the project it belongs to (or will be started in), else null.
// `busy`: a turn is running. `live`: and this page is receiving its stream
// (so it can show text as it arrives, and a Stop button).
type State = {
  conversationId: string | null
  projectId: string | null
  turns: Turn[]
  busy: boolean
  live: boolean
}

type Action =
  | { type: 'open'; conversation: Conversation } // show a conversation loaded from the server
  | { type: 'new'; projectId: string | null } // an empty page for a new conversation
  | { type: 'ask'; question: string; files: string[]; workflow?: WorkflowRun }
  | { type: 'event'; event: AgentEvent }

// All changes to the page's state happen here, one action at a time.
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
      // Add the event to the latest turn (copying, never changing in place).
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

// Streamed text arrives in many small text_deltas: join them into one, so it
// shows (and re-renders) as one growing block. The final answer is the same
// text again, so it replaces the streamed copy. (record() in server.py does
// exactly the same, so a replayed conversation looks like the live one.)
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

// What's open lives in the address, so reloading the page reopens it:
// #<conversation id>, #project/<project id> for a project's page, #files for
// the Files page, #workflows for the Workflows tab, #workflow/<id> for a
// workflow being set up, and #industries for the landing page (where the user
// chooses an industry). An old #industries/<id> address chooses that industry.
// replaceState changes the address without reloading.
// Where a workflow panel's Repeat task card starts: the project's schedule of
// the workflow if it has one, else off with the workflow's suggested timing.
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
const SCHEDULED_ADDRESS = /^#scheduled(?:\/[0-9a-f]+)?$/ // the list, or one schedule

// The industry the user works in: named by an old #industries/<id> address,
// else the one chosen last (kept in the browser), else none yet.
function initialIndustry(): string | null {
  const named = location.hash.match(INDUSTRY_ADDRESS)?.[1]
  if (named) localStorage.setItem('industry', named)
  return named ?? localStorage.getItem('industry')
}

// The landing page shows first when the address asks for it, or on a first
// visit (no industry yet) to the plain address. A link to a chat, project or
// the Files page opens it directly.
function initialLanding(): boolean {
  return location.hash === '#industries' || (localStorage.getItem('industry') === null && !location.hash)
}

// The first state: a project's page if the address names one, else an empty
// page (a conversation in the address is loaded by the first effect).
function initialState(): State {
  const projectId = location.hash.match(PROJECT_ADDRESS)?.[1] ?? null
  return { conversationId: null, projectId, turns: [], busy: false, live: false }
}

export default function App() {
  const [state, dispatch] = useReducer(reducer, undefined, initialState)
  const [conversations, setConversations] = useState<ConversationSummary[]>([])
  const [projects, setProjects] = useState<ProjectSummary[]>([])
  const [industries, setIndustries] = useState<Industry[]>([])
  // The industry whose workspace this is, and whether the landing page (choose
  // an industry) covers the whole screen instead.
  const [industryId, setIndustryId] = useState<string | null>(initialIndustry)
  const [landing, setLanding] = useState(initialLanding)
  // The Files page is on screen (every file, in every project and chat).
  const [filesPage, setFilesPage] = useState(() => location.hash === FILES_ADDRESS)
  // The Workflows tab is on screen; or a workflow is being set up (its
  // configuration panel replaces the empty chat).
  const [workflowsPage, setWorkflowsPage] = useState(() => location.hash === WORKFLOWS_ADDRESS)
  const [draft, setDraft] = useState<Draft | null>(null)
  // The Scheduled tab is on screen; and every schedule (also for the offer
  // to schedule a workflow run once it ends).
  const [scheduledPage, setScheduledPage] = useState(() => SCHEDULED_ADDRESS.test(location.hash))
  const [schedules, setSchedules] = useState<Schedule[]>([])
  // The document open in the side pane, if any; the agent's changes waiting
  // for review in this chat; and a counter bumped after each turn, so the
  // pane reloads a document the agent's code may have rewritten.
  const [doc, setDoc] = useState<DocRef | null>(null)
  // The document maximized over the conversation, if it is the open one.
  const [maximizedDoc, setMaximizedDoc] = useState<DocRef | null>(null)
  const [proposals, setProposals] = useState<Proposal[]>([])
  const [docRefresh, setDocRefresh] = useState(0)
  // Bumped when the project's files may have changed (a turn ended, or a
  // "Save to project" click), so the Files pane reloads its list.
  const [filesRefresh, setFilesRefresh] = useState(0)
  // In a project, the Files pane: maximized over the page or chat, and whether
  // it is collapsed to a rail, remembered separately for the project page
  // (open at first) and its chats (collapsed at first, to leave room).
  const [maximizedFiles, setMaximizedFiles] = useState(false)
  // Which lists in the sidebar are open; closed ones are remembered.
  const [sections, setSections] = useState(() => ({
    projects: localStorage.getItem('sidebar.projects') !== 'closed',
    chats: localStorage.getItem('sidebar.chats') !== 'closed',
  }))
  function toggleSection(name: 'projects' | 'chats') {
    localStorage.setItem(`sidebar.${name}`, sections[name] ? 'closed' : 'open')
    setSections((s) => ({ ...s, [name]: !s[name] }))
  }
  // The side pane's width in px, set by dragging its edge (null: the default).
  // One width for every pane, remembered across reloads.
  const [paneWidth, setPaneWidth] = useStoredWidth('paneWidth')
  // The sidebar's width, also set by dragging (its right edge).
  const [sidebarWidth, setSidebarWidth] = useStoredWidth('sidebarWidth')
  const [filesCollapsed, setFilesCollapsed] = useState(() => ({
    page: localStorage.getItem('filesPane.page') === 'collapsed',
    chat: localStorage.getItem('filesPane.chat') !== 'open',
  }))
  // Saves the pane's unsaved edits (set by the pane while it is open).
  const flushDoc = useRef<Flush | null>(null)

  // Refs: values the code checks later, which don't need to redraw the page.
  // - selected: the conversation the user picked last. A slow response for an
  //   earlier pick must not replace it.
  // - streaming: the conversation whose live stream this page is showing.
  //   Switching away stops showing it, but the turn keeps running on the
  //   server (it isn't cancelled) and its events are still recorded there.
  const selected = useRef<string | null>(null)
  const streaming = useRef<string | null>(null)
  // Cancels the request this page is streaming (the Stop button).
  const stopper = useRef<AbortController | null>(null)
  // A new conversation being created (see ensureConversation).
  const creating = useRef<Promise<string> | null>(null)
  // Changing it gives a fresh, empty input box: done when the user switches
  // conversations, so text and files never carry over to another one.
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
    newConversation() // leave the chat (a running turn goes on)
    setAddress('files')
    setFilesPage(true)
  }
  // The landing page chose an industry, or the sidebar's switcher did: its
  // workspace opens on a new chat.
  function chooseIndustry(id: string) {
    localStorage.setItem('industry', id)
    setIndustryId(id)
    setLanding(false)
    switchTo(null)
  }
  // "All industries": back to the landing page.
  function showLanding() {
    switchTo(null)
    setAddress('industries')
    setLanding(true)
  }
  // An item opened from another industry (a link, the Files page): switch
  // to its industry so the sidebar matches. Items without one change nothing.
  function adoptIndustry(id: string | null | undefined) {
    if (!id) return
    localStorage.setItem('industry', id)
    setIndustryId(id)
  }

  const refreshSchedules = useCallback(async () => {
    setSchedules(await listSchedules().catch(() => []))
  }, [])
  // The Scheduled tab; given an id, with that schedule open.
  function openScheduled(id?: string | null) {
    setComposerKey((k) => k + 1)
    setFilesPage(false)
    newConversation()
    setAddress(id ? `scheduled/${id}` : 'scheduled')
    setScheduledPage(true)
    refreshSchedules()
  }
  // A workflow's panel set up to schedule it: a new schedule (in a new
  // project), or, given one, that schedule with its inputs and timing.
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
  // Save the panel's schedule: create it (the server makes its project) or
  // change it. Chosen files go into its project, where its runs find them.
  // The switch off saves it paused.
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

  function openWorkflows() {
    setComposerKey((k) => k + 1)
    setFilesPage(false)
    newConversation()
    setAddress('workflows')
    setWorkflowsPage(true)
  }
  // A workflow's configuration panel, in a new chat. values and projectId:
  // a rerun of an earlier run, with its inputs, in its project; its Repeat
  // task card then shows the project's schedule of the workflow, if any.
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

  // Run: the server makes the project (a rerun: refills the one it ran in),
  // then its new chat starts with the workflow's question, as if the user had
  // typed it, and the inputs kept on the turn. Chosen files go into the
  // project first, so the agent finds them.
  // With the Repeat task switch on, it also runs on that schedule from now on
  // (the project's schedule is created or updated); turned off, an existing
  // schedule is paused.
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

  // Files chosen in a workflow's panel go into its project. One already in
  // the project stays; one from another project or chat is copied in.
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
    setMaximizedDoc(null) // a new page starts with the conversation in view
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
      }
    } catch {
      // e.g. the server restarted and forgot it (conversations live in memory)
      if (selected.current === id) newConversation()
    }
  }

  // An empty page for a new chat: a loose one, or (with projectId) the
  // project's page, where the first question starts a chat in the project.
  function newConversation(projectId: string | null = null) {
    setDraft(null)
    setWorkflowsPage(false)
    setScheduledPage(false)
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

  // On first load: fill the sidebar, and reopen the conversation in the address.
  useEffect(() => {
    listConversations()
      .then(setConversations)
      .catch(() => {})
    listProjects()
      .then((list) => {
        setProjects(list)
        // Reloaded on #project/<id>: that project's industry is the one shown.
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
        // Reloaded on #workflow/<id>: set it up again (blank).
        const current = localStorage.getItem('industry')
        const workflow = list.find((i) => i.id === current)?.workflows.find((w) => w.id === drafted)
        if (workflow) setDraft({ workflow, values: {}, projectId: null, schedule: repeatStart(workflow) })
      })
      .catch(() => {})
    const id = location.hash.slice(1)
    if (/^#industries\/./.test(location.hash)) setAddress(null) // chosen: its workspace
    const page =
      PROJECT_ADDRESS.test(location.hash) ||
      INDUSTRY_ADDRESS.test(location.hash) ||
      WORKFLOW_ADDRESS.test(location.hash) ||
      location.hash === WORKFLOWS_ADDRESS ||
      SCHEDULED_ADDRESS.test(location.hash)
    if (id && !page && location.hash !== FILES_ADDRESS) open(id)
  }, [])


  // When a chat opens or its turn ends: the agent's changes waiting for review.
  // At the end of a turn, show the first one if the pane isn't already
  // reviewing changes, and let the pane reload a document that changed.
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

  // A turn that is running, but not streaming to this page (opened after a
  // reload, or after switching away and back): check back every 1.5 seconds
  // until it finishes. (Reattaching to the live stream would be smoother;
  // polling is much simpler.)
  useEffect(() => {
    const id = state.conversationId
    if (!state.busy || id === null || streaming.current === id) return
    const timer = setInterval(async () => {
      const conversation = await getConversation(id).catch(() => null)
      if (conversation && selected.current === id) dispatch({ type: 'open', conversation })
    }, 1500)
    return () => clearInterval(timer)
  }, [state.conversationId, state.busy])

  // Keep the newest event in view: scroll down whenever the turns change.
  const bottom = useRef<HTMLDivElement>(null)
  // Braces matter: an effect may only return a cleanup function, so don't
  // return scrollIntoView's result.
  useEffect(() => {
    bottom.current?.scrollIntoView({ behavior: 'smooth' })
  }, [state.turns])

  // The open conversation's id. A new conversation only exists on the server
  // once it is needed: at the first question, or the first file upload.
  // inProject: start a new chat in this project now, whatever the page state
  // says (a workflow run starts one before the page has redrawn).
  function ensureConversation(inProject?: string): Promise<string> {
    if (inProject === undefined && state.conversationId !== null) return Promise.resolve(state.conversationId)
    // Several files picked at once all wait for the same new conversation.
    const projectId = inProject ?? state.projectId
    creating.current ??= createConversation(projectId, industryId).then(
      (id) => {
        selected.current = id
        setAddress(id)
        const conversation = { id, title: '', busy: false, turns: [], project_id: projectId, industry: industryId }
        dispatch({ type: 'open', conversation })
        refreshList()
        return id
      },
      (error) => {
        creating.current = null // let the next attempt try again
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
      await flushDoc.current?.() // the agent must read what the user sees
      id = await ensureConversation(inProject)
      // The open document, by the path the agent uses. A project document
      // opened on the project's page becomes this new chat's document.
      let document: string | null = null
      if (doc?.kind === 'chat' && doc.conversationId === id) document = doc.path
      if (doc?.kind === 'project' && inProject === undefined && doc.projectId === state.projectId) {
        document = `project/${doc.name}`
        setDoc({ kind: 'chat', conversationId: id, path: document })
      }
      streaming.current = id // before 'ask', so the polling effect skips it
      stopper.current = new AbortController()
      dispatch({ type: 'ask', question, files, workflow })
      asked = true
      let first = true
      const events: AgentEvent[] = []
      for await (const agentEvent of sendMessage(id, question, files, stopper.current.signal, document, workflow)) {
        if (first) {
          first = false
          refreshList() // the server now has the question, i.e. the title
        }
        events.push(agentEvent)
        if (streaming.current === id) dispatch({ type: 'event', event: agentEvent })
      }
      // A workflow run ends with its report open beside the answer.
      const report = workflow && finalFiles(events).findLast((f) => /\.md$/i.test(f.path))
      if (report && streaming.current === id) setDoc({ kind: 'chat', conversationId: id, path: report.path })
    } catch (error) {
      // Stop pressed, or: network failure, server down, 404 after a server
      // restart, 409 ...
      const stopped = error instanceof DOMException && error.name === 'AbortError'
      const message = stopped ? 'Stopped.' : String(error)
      if (!asked) {
        // Failed before the question was shown (e.g. the chat couldn't be
        // created): show it now, so the error has a turn to appear under.
        dispatch({ type: 'ask', question, files, workflow })
        dispatch({ type: 'event', event: { type: 'error', message } })
      } else if (streaming.current === id) {
        dispatch({ type: 'event', event: { type: 'error', message } })
      }
    } finally {
      if (streaming.current === id) streaming.current = null
      refreshList()
      refreshSchedules() // the agent may have changed one
    }
  }

  // Shown in the input box of a project's page.
  const projectName =
    state.projectId && state.turns.length === 0 ? projects.find((p) => p.id === state.projectId)?.name : undefined

  const composer = (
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
    setMaximizedDoc(null) // reopened, it starts beside the conversation again
    setMaximizedFiles(false)
    setFilesRefresh((n) => n + 1) // an edit changed its size and date in the file lists
  }

  function openDocument(path: string) {
    if (state.conversationId) setDoc({ kind: 'chat', conversationId: state.conversationId, path })
  }

  // The pane on the right, or nothing: the open document or sheet, else (in
  // a project) the project's Files. Its download link points at the file itself.
  let pane = null
  // The pane's frame: the whole main area when maximized; else a width set by
  // dragging its left edge (default: 46%, at most 760 px), always leaving
  // 360 px for the page beside it, even when the window gets narrower.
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
        // In a chat, a project file opens as the chat's project/<name>, so
        // the agent can be asked to edit it too.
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

  // The current industry's projects and chats. Every chat, project and
  // schedule belongs to one industry, and is listed there only.
  const industry = industries.find((i) => i.id === industryId)
  const inIndustry = (item: { industry?: string | null }) => item.industry === industryId
  const sidebarProjects = projects.filter(inIndustry)
  // Chats in a project are listed on the project's page, not here.
  const looseChats = conversations.filter((c) => !c.project_id && inIndustry(c))
  // The workflow a turn ran (from any industry), if it still exists.
  const findWorkflow = (run?: WorkflowRun) =>
    run && industries.find((i) => i.id === run.industry)?.workflows.find((w) => w.id === run.id)

  // Under a workflow run that finished well (not itself a scheduled run): the
  // offer to run it on a schedule, or, once there is one, what it is.
  const scheduleOffer = (turn: Turn) => {
    const run = turn.workflow
    const workflow = findWorkflow(run)
    const ended = turn.events.some((e) => e.type === 'done')
    const failed = turn.events.some((e) => e.type === 'error')
    if (!run || !workflow || run.scheduled || !state.projectId || !ended || failed) return null
    const existing = schedules.find((s) => s.project_id === state.projectId && s.workflow_id === run.id)
    return (
      <ScheduleOffer
        // Fresh when the saved schedule changes (loaded, saved, or changed elsewhere).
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

  // Before any workspace: choose an industry (also when the saved one is gone).
  if (landing || (industryId !== null && industries.length > 0 && !industry)) {
    return <IndustryLanding industries={industries} onChoose={chooseIndustry} />
  }

  return (
    <div className="flex h-screen">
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
          <div className="mb-2 border-b border-white/10 pb-2">
            <IndustrySwitcher
              industries={industries}
              current={industry}
              onChoose={chooseIndustry}
              onAll={showLanding}
            />
          </div>
          <button
            onClick={() => switchTo(null)}
            className="flex items-center gap-2 rounded-lg px-3 py-2 text-left text-sm text-white/80 hover:bg-white/10 hover:text-white"
          >
            <NewChatIcon />
            New chat
          </button>
          <button
            onClick={openWorkflows}
            className={`flex items-center gap-2 rounded-lg px-3 py-2 text-left text-sm ${
              workflowsPage ? 'bg-snowflake/20 text-white' : 'text-white/80 hover:bg-white/10 hover:text-white'
            }`}
          >
            <WorkflowIcon />
            Workflows
          </button>
          <button
            onClick={() => openScheduled()}
            className={`flex items-center gap-2 rounded-lg px-3 py-2 text-left text-sm ${
              scheduledPage ? 'bg-snowflake/20 text-white' : 'text-white/80 hover:bg-white/10 hover:text-white'
            }`}
          >
            <ClockIcon />
            Scheduled
          </button>
          <button
            onClick={openFiles}
            className={`flex items-center gap-2 rounded-lg px-3 py-2 text-left text-sm ${
              filesPage ? 'bg-snowflake/20 text-white' : 'text-white/80 hover:bg-white/10 hover:text-white'
            }`}
          >
            <FilesIcon />
            Files
          </button>
          <nav className="flex-1 space-y-0.5 overflow-y-auto">
            <SectionToggle name="Projects" open={sections.projects} onToggle={() => toggleSection('projects')} />
            {sections.projects && (
              <>
                <NewProjectButton
                  onCreate={async (name) => {
                    const id = await createProject(name, industryId)
                    await refreshProjects()
                    openProject(id)
                  }}
                />
                {sidebarProjects.map((p) => (
                  <button
                    key={p.id}
                    onClick={() => openProject(p.id)}
                    title={p.name}
                    className={`flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-sm ${
                      p.id === state.projectId ? 'bg-snowflake/20 text-white' : 'text-white/80 hover:bg-white/10 hover:text-white'
                    }`}
                  >
                    <FolderIcon className="size-4 shrink-0 text-snowflake" />
                    <span className="truncate">{p.name}</span>
                  </button>
                ))}
              </>
            )}
            {looseChats.length > 0 && (
              <SectionToggle name="Chats" open={sections.chats} onToggle={() => toggleSection('chats')} />
            )}
            {sections.chats &&
              looseChats.map((c) => (
                <button
                  key={c.id}
                  onClick={() => switchTo(c.id)}
                  title={c.title}
                  className={`block w-full truncate rounded-lg px-3 py-2 text-left text-sm ${
                    c.id === state.conversationId ? 'bg-snowflake/20 text-white' : 'text-white/80 hover:bg-white/10 hover:text-white'
                  }`}
                >
                  {c.title}
                </button>
              ))}
          </nav>
        </aside>
      </Resizable>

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
            // A project's page (key: a fresh page, and a fresh load, per project).
            <ProjectPage
              key={state.projectId}
              projectId={state.projectId}
              composer={composer}
              onOpenChat={(id) => switchTo(id)}
              onRenamed={refreshProjects}
              industries={industries}
            />
          ) : state.turns.length === 0 ? (
            // The industry's workspace, on a new chat: the input box, then its
            // prebuilt workflows (or, until it has some, example questions).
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
            // A conversation with messages: they scroll, the input box stays at the bottom.
            <>
              {state.projectId && (
                // Which project this chat is in, with a way back to the project's page.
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
              {/* The ::before strip fades messages out as they scroll under the box. */}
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

// One turn: the question, one progress line for the agent's work (see
// Progress), the answer, then the files it made: shown only once the turn is
// over, each in its final version, so drafts never appear.
// A workflow run shows its inputs instead of the question, its tool calls in
// a live activity log, and its deliverables (reports, workbooks) before the
// answer, which holds the key findings; charts follow.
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
  after?: ReactNode // shown at the end (the offer to schedule a workflow run)
  workflow?: Workflow // the workflow this turn ran, if it is a run
  onEditParameters?: (workflow: Workflow) => void
  conversationId: string
  inProject: boolean
  onOpenDocument: (path: string) => void
  onSavedToProject: () => void // a file was copied into the project
}) {
  const finished = turn.events.some((e) => e.type === 'done' || e.type === 'error')
  const lastTool = turn.events.findLastIndex((e) => e.type === 'tool_start')
  const files = finished ? finalFiles(turn.events) : []
  const artifacts = (only?: 'deliverables' | 'rest') => (
    <Artifacts
      files={files}
      only={only}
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
      {turn.workflow && deliverables.length > 0 && (
        <div className="space-y-2 pt-1">
          <h3 className="text-sm font-medium text-gray-500">Deliverables</h3>
          <div className="grid gap-2 sm:grid-cols-2">{artifacts('deliverables')}</div>
        </div>
      )}
      {turn.events.map((event, i) => {
        switch (event.type) {
          case 'text_delta':
            // Notes Claude wrote before a later step are working notes, not the
            // answer: the progress line already says what it is doing.
            if (i < lastTool) return null
            return <Markdown key={i} text={event.text} conversationId={conversationId} />
          case 'answer':
            return <Markdown key={i} text={event.text} conversationId={conversationId} />
          case 'error':
            // A stop is something the user chose: say so quietly, not in red.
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
            return null // tool steps are in Progress; done shows nothing
        }
      })}
      {finished && artifacts(turn.workflow ? 'rest' : undefined)}
      {after}
    </section>
  )
}

// Every file the turn's tools made, once each, with the id of the last tool
// call that wrote it (its version: a redrawn chart gets a fresh URL).
function finalFiles(events: AgentEvent[]): { path: string; version: string }[] {
  const latest = new Map<string, string>()
  for (const event of events) {
    if (event.type !== 'tool_end') continue
    for (const path of event.artifacts) {
      latest.delete(path) // keep the order in which files were last written
      latest.set(path, event.id)
    }
  }
  return [...latest].map(([path, version]) => ({ path, version }))
}

// Interactive charts and pictures shown inline; any other file as a download
// link. In a project chat, each one gets a "Save to project" button.
// A chart (x.vl.json) comes with a picture of itself (x.png, for the agent and
// for thumbnails): the chat shows only the chart, and saving it saves both.
// only: 'deliverables' (reports and tables, a workflow's centerpiece) or
// 'rest' (everything else); all of them if not given.
function Artifacts({
  files,
  only,
  conversationId,
  inProject,
  onOpenDocument,
  onSavedToProject,
}: {
  files: { path: string; version: string }[]
  only?: 'deliverables' | 'rest'
  conversationId: string
  inProject: boolean
  onOpenDocument: (path: string) => void
  onSavedToProject: () => void // a file was copied into the project
}) {
  const paths = files.map((f) => f.path)
  const pictures = new Set(paths.filter(isChart).map((p) => p.replace(/\.vl\.json$/i, '.png')))
  return files.map(({ path, version }) => {
    const url = fileUrl(conversationId, path)
    if (!url || pictures.has(path)) return null
    const deliverable = isDocument(path) || isSheet(path)
    if ((only === 'deliverables' && !deliverable) || (only === 'rest' && deliverable)) return null
    const save = inProject && <SaveButton conversationId={conversationId} path={path} onSaved={onSavedToProject} />
    if (isChart(path)) {
      const name = path
        .split('/')
        .pop()!
        .replace(/\.vl\.json$/i, '')
      return (
        <figure key={path} className="space-y-1.5">
          <Suspense fallback={<div className="h-72 animate-pulse rounded-xl border border-gray-200 bg-gray-50" />}>
            <ChartView url={`${url}?v=${version}`} name={name} />
          </Suspense>
          {save}
        </figure>
      )
    }
    if (isImage(path)) {
      // "?v=<tool call id>": if a later turn overwrites chart.png, the browser
      // sees a new URL and fetches the new picture instead of reusing the old.
      return (
        <figure key={path} className="space-y-1.5">
          <img src={`${url}?v=${version}`} alt={path} className="max-w-full rounded-xl border border-gray-200" />
          {save}
        </figure>
      )
    }
    if (isDocument(path) || isSheet(path)) {
      // A report or a table: a card that opens it in the side pane to read and edit.
      return (
        <div key={path} className="space-y-1.5">
          <div
            className={`flex w-full items-center gap-3 rounded-2xl border border-gray-200 p-2 pr-3 ${only ? '' : 'max-w-md'}`}
          >
            <button onClick={() => onOpenDocument(path)} className="flex min-w-0 flex-1 items-center gap-3 text-left">
              <FileTile name={path} />
              <span className="min-w-0" title={path.split('/').pop()}>
                <span className={`block text-sm font-medium ${only ? 'line-clamp-2 break-words' : 'truncate'}`}>
                  {path.split('/').pop()}
                </span>
                <span className="block truncate text-xs text-gray-500">
                  {isSheet(path) ? 'Spreadsheet' : 'Document'}
                  {only ? '' : ' · Open to read and edit'}
                </span>
              </span>
            </button>
            <a
              href={url}
              download
              aria-label={`Download ${path.split('/').pop()}`}
              title="Download"
              className="grid size-8 place-items-center rounded-lg text-gray-500 hover:bg-gray-100"
            >
              <DownloadIcon className="size-4" />
            </a>
            <button
              onClick={() => onOpenDocument(path)}
              className="rounded-full border border-gray-200 px-3 py-1 text-xs hover:bg-gray-50"
            >
              Open
            </button>
          </div>
          {save}
        </div>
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

type SaveStatus =
  { state: 'idle' } | { state: 'saving' } | { state: 'saved'; name: string } | { state: 'failed'; message: string }

// Copies one artifact into the chat's project (the same as asking the agent).
function SaveButton({ conversationId, path, onSaved }: { conversationId: string; path: string; onSaved: () => void }) {
  const [status, setStatus] = useState<SaveStatus>({ state: 'idle' })

  async function save() {
    setStatus({ state: 'saving' })
    try {
      setStatus({ state: 'saved', name: await saveToProject(conversationId, path) })
      onSaved() // the project's Files pane shows it now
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

// A sidebar list's heading: click it to show or hide the list. The chevron
// shows on hover, and always while the list is hidden.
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

// A width in px kept in localStorage under `key` (null: the default width).
function useStoredWidth(key: string): [number | null, (width: number | null) => void] {
  const [width, setWidth] = useState<number | null>(() => Number(localStorage.getItem(key)) || null)
  function change(next: number | null) {
    setWidth(next)
    if (next) localStorage.setItem(key, String(next))
    else localStorage.removeItem(key)
  }
  return [width, change]
}
