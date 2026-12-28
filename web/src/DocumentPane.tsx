import { useEffect, useRef, useState } from 'react'
import { EditorContent, useEditor, useEditorState, type Editor } from '@tiptap/react'
import StarterKit from '@tiptap/starter-kit'
import { Markdown as MarkdownExtension } from '@tiptap/markdown'
import { TableKit } from '@tiptap/extension-table'
import {
  DocumentChanged,
  docName,
  getDocument,
  resolveProposal,
  saveDocument,
  type Doc,
  type DocRef,
  type DocProposal,
} from './api'
import { changes, merge } from './docDiff'
import Markdown from './Markdown'
import { CheckIcon, ChevronIcon, CrossIcon, DownloadIcon, MaximizeIcon, MinimizeIcon } from './Icons'

// A document open beside the chat: a rich text editor that saves itself as
// markdown, or, when the agent has proposed changes to it, a review of those
// changes (see ReviewView). Loaded lazily: the editor is a big library.
//
// The document text comes from a model, so it is untrusted like any answer.
// The editor only knows its own schema (paragraphs, headings, lists, tables,
// links): raw HTML in the markdown never becomes HTML on the page, there is
// no image node (an image could send data to another server), and the link
// extension refuses javascript: links.

export type Flush = () => Promise<void>

export default function DocumentPane({
  doc,
  download,
  conversationId,
  locked,
  proposal,
  refresh,
  flushRef,
  onResolved,
  onClose,
  maximized,
  onToggleMaximize,
  backLabel,
}: {
  doc: DocRef
  download: string | null // the file's download URL
  conversationId: string // for links in the review (see Markdown.tsx)
  locked: boolean // the agent is answering: no editing meanwhile
  proposal: DocProposal | null // the agent's pending changes to this document
  refresh: number // bumped after each agent turn: reload if the file changed
  flushRef: React.RefObject<Flush | null> // App calls it to save before asking
  onResolved: () => void // a review finished
  onClose: () => void
  maximized: boolean // covering the conversation
  onToggleMaximize: () => void
  backLabel?: string // set in a project: onClose goes back to this list instead of closing
}) {
  const [status, setStatus] = useState<'saved' | 'saving' | 'unsaved' | 'failed' | 'changed'>('saved')
  // Bumped to throw the editor away and start again from the file.
  const [generation, setGeneration] = useState(0)
  const base = useRef<string | null>(null) // the version on the server our text is built on
  const dirty = useRef(false)

  // Load (again) when the document or the generation changes. A result counts
  // only for the load it came from (its key): until then, show a placeholder.
  const key = `${JSON.stringify(doc)}:${generation}`
  const [result, setResult] = useState<{ key: string; doc?: Doc; error?: string } | null>(null)
  const loaded = result?.key === key ? (result.doc ?? null) : null
  const error = result?.key === key ? (result.error ?? null) : null
  useEffect(() => {
    let current = true
    getDocument(doc).then(
      (d) => {
        if (!current) return
        base.current = d.version
        dirty.current = false
        setStatus('saved')
        setResult({ key, doc: d })
      },
      (e: Error) => current && setResult({ key, error: e.message }),
    )
    return () => {
      current = false
    }
  }, [doc, key])

  // After an agent turn, the file may have changed (e.g. rewritten by code).
  // Pick that up, unless the user has edits of their own not yet saved.
  useEffect(() => {
    if (refresh === 0) return
    getDocument(doc).then(
      (d) => {
        if (d.version !== base.current && !dirty.current) setGeneration((g) => g + 1)
      },
      () => {},
    )
  }, [refresh, doc])

  const reviewing = proposal !== null

  return (
    <aside className="flex h-full min-w-0 flex-col border-l border-gray-200 bg-white" aria-label="Document">
      <header className="flex items-center gap-2 border-b border-gray-200 px-4 py-2.5">
        {backLabel && (
          <button
            onClick={onClose}
            title={`Back to ${backLabel}`}
            className="-ml-2 flex shrink-0 items-center gap-0.5 rounded-lg py-1 pr-2 pl-1 text-sm text-gray-500 hover:bg-gray-100 hover:text-gray-800"
          >
            <ChevronIcon className="size-4 rotate-180" />
            {backLabel}
          </button>
        )}
        <h2 className="min-w-0 flex-1 truncate text-sm font-medium" title={docName(doc)}>
          {docName(doc)}
        </h2>
        {!reviewing && <SaveStatus status={status} />}
        {download && (
          <a
            href={download}
            download
            aria-label="Download"
            title="Download"
            className="grid size-8 place-items-center rounded-lg text-gray-500 hover:bg-gray-100"
          >
            <DownloadIcon className="size-4" />
          </a>
        )}
        <button
          onClick={onToggleMaximize}
          aria-label={maximized ? 'Restore document size' : 'Maximize document'}
          aria-pressed={maximized}
          title={maximized ? 'Show the conversation' : 'Maximize'}
          className="grid size-8 place-items-center rounded-lg text-gray-500 hover:bg-gray-100"
        >
          {maximized ? <MinimizeIcon className="size-4" /> : <MaximizeIcon className="size-4" />}
        </button>
        {!backLabel && (
          <button
            onClick={onClose}
            aria-label="Close document"
            title="Close"
            className="grid size-8 place-items-center rounded-lg text-gray-500 hover:bg-gray-100"
          >
            <CrossIcon className="size-4" />
          </button>
        )}
      </header>
      {status === 'changed' && (
        <div className="flex items-center gap-3 border-b border-amber-200 bg-amber-50 px-4 py-2 text-sm text-amber-800">
          <span className="flex-1">This document changed since you opened it. Your latest edits weren't saved.</span>
          <button
            onClick={() => setGeneration((g) => g + 1)}
            className="rounded-full border border-amber-300 px-3 py-0.5 hover:bg-amber-100"
          >
            Reload
          </button>
        </div>
      )}
      {error ? (
        <p className="m-4 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">{error}</p>
      ) : !loaded ? (
        <div className="m-6 h-40 animate-pulse rounded-xl bg-gray-50" />
      ) : reviewing ? (
        <ReviewView
          key={proposal.id}
          proposal={proposal}
          current={loaded.text}
          conversationId={conversationId}
          onDone={() => {
            onResolved()
            setGeneration((g) => g + 1)
          }}
        />
      ) : (
        <DocEditor
          key={`${generation}:${loaded.version}`}
          doc={doc}
          initial={loaded.text}
          editable={!locked}
          baseRef={base}
          dirtyRef={dirty}
          setStatus={setStatus}
          flushRef={flushRef}
        />
      )}
    </aside>
  )
}

function SaveStatus({ status }: { status: string }) {
  const text = {
    saved: 'Saved',
    saving: 'Saving…',
    unsaved: 'Editing…',
    failed: "Couldn't save",
    changed: 'Not saved',
  }[status]
  const color = status === 'failed' || status === 'changed' ? 'text-red-600' : 'text-gray-400'
  return (
    <span className={`text-xs ${color}`} aria-live="polite">
      {text}
    </span>
  )
}

// ---- The editor -----------------------------------------------------------------

const SAVE_DELAY_MS = 1000

function DocEditor({
  doc,
  initial,
  editable,
  baseRef,
  dirtyRef,
  setStatus,
  flushRef,
}: {
  doc: DocRef
  initial: string
  editable: boolean
  baseRef: React.RefObject<string | null>
  dirtyRef: React.RefObject<boolean>
  setStatus: (s: 'saved' | 'saving' | 'unsaved' | 'failed' | 'changed') => void
  flushRef: React.RefObject<Flush | null>
}) {
  const timer = useRef<number | null>(null)
  const saving = useRef<Promise<void>>(Promise.resolve())
  const stale = useRef(false) // a save was refused: never try again on this text

  const editor = useEditor({
    extensions: [
      StarterKit.configure({ link: { openOnClick: false, autolink: true } }),
      TableKit.configure({ table: { resizable: false } }),
      MarkdownExtension,
    ],
    content: initial,
    contentType: 'markdown',
    editable,
    editorProps: { attributes: { class: 'markdown outline-none min-h-full px-8 py-6', 'aria-label': docName(doc) } },
    onUpdate: ({ transaction }) => {
      if (stale.current || !transaction.docChanged) return
      dirtyRef.current = true
      setStatus('unsaved')
      if (timer.current !== null) clearTimeout(timer.current)
      timer.current = window.setTimeout(() => void save(), SAVE_DELAY_MS)
    },
  })

  // One save at a time, each built on the version the previous one returned.
  function save(): Promise<void> {
    if (timer.current !== null) {
      clearTimeout(timer.current)
      timer.current = null
    }
    saving.current = saving.current.then(async () => {
      if (!dirtyRef.current || stale.current || !editor || baseRef.current === null) return
      const text = editor.getMarkdown()
      dirtyRef.current = false
      setStatus('saving')
      try {
        baseRef.current = await saveDocument(doc, text, baseRef.current)
        setStatus(dirtyRef.current ? 'unsaved' : 'saved')
      } catch (error) {
        if (error instanceof DocumentChanged) {
          stale.current = true
          setStatus('changed')
        } else {
          dirtyRef.current = true // keep it: the next save tries again
          setStatus('failed')
        }
      }
    })
    return saving.current
  }

  // The newest save (it sees the newest editor), for the effects below.
  const saveRef = useRef(save)
  useEffect(() => {
    saveRef.current = save
  })
  // App saves before sending a question, so the agent reads what the user sees.
  // On unmount (closing or switching documents), keep the last edits.
  useEffect(() => {
    const flush = () => saveRef.current()
    flushRef.current = flush
    return () => {
      if (flushRef.current === flush) flushRef.current = null
      void saveRef.current()
    }
  }, [flushRef])

  useEffect(() => {
    editor?.setEditable(editable, false) // false: locking is not an edit, don't autosave
  }, [editor, editable])

  if (!editor) return null
  return (
    <>
      <Toolbar editor={editor} disabled={!editable} />
      <div className="min-h-0 flex-1 overflow-y-auto">
        <EditorContent editor={editor} className="mx-auto h-full max-w-4xl" />
      </div>
    </>
  )
}

function Toolbar({ editor, disabled }: { editor: Editor; disabled: boolean }) {
  // Redraw the buttons when the selection's formatting changes.
  const active = useEditorState({
    editor,
    selector: ({ editor: e }) => ({
      h1: e.isActive('heading', { level: 1 }),
      h2: e.isActive('heading', { level: 2 }),
      h3: e.isActive('heading', { level: 3 }),
      bold: e.isActive('bold'),
      italic: e.isActive('italic'),
      bullet: e.isActive('bulletList'),
      ordered: e.isActive('orderedList'),
      link: e.isActive('link'),
      table: e.isActive('table'),
      undo: e.can().undo(),
      redo: e.can().redo(),
    }),
  })
  const chain = () => editor.chain().focus()

  function link() {
    if (active.link) {
      chain().unsetLink().run()
      return
    }
    const url = window.prompt('Link to (https://…)')
    if (url) chain().extendMarkRange('link').setLink({ href: url }).run()
  }

  const buttons: [string, string, boolean, () => void, boolean?][] = [
    ['H1', 'Heading 1', active.h1, () => chain().toggleHeading({ level: 1 }).run()],
    ['H2', 'Heading 2', active.h2, () => chain().toggleHeading({ level: 2 }).run()],
    ['H3', 'Heading 3', active.h3, () => chain().toggleHeading({ level: 3 }).run()],
    ['B', 'Bold', active.bold, () => chain().toggleBold().run()],
    ['I', 'Italic', active.italic, () => chain().toggleItalic().run()],
    ['•', 'Bulleted list', active.bullet, () => chain().toggleBulletList().run()],
    ['1.', 'Numbered list', active.ordered, () => chain().toggleOrderedList().run()],
    ['Link', active.link ? 'Remove link' : 'Add link', active.link, link],
    [
      'Table',
      active.table ? 'Delete table' : 'Insert table',
      active.table,
      () =>
        active.table
          ? chain().deleteTable().run()
          : chain().insertTable({ rows: 3, cols: 3, withHeaderRow: true }).run(),
    ],
  ]
  const tableButtons: [string, string, () => void][] = active.table
    ? [
        ['+ Row', 'Add row', () => chain().addRowAfter().run()],
        ['+ Col', 'Add column', () => chain().addColumnAfter().run()],
        ['− Row', 'Delete row', () => chain().deleteRow().run()],
        ['− Col', 'Delete column', () => chain().deleteColumn().run()],
      ]
    : []
  const style = (on: boolean) =>
    `h-7 min-w-7 rounded-md px-1.5 text-xs font-medium disabled:opacity-40 ${
      on ? 'bg-gray-200 text-gray-900' : 'text-gray-600 hover:bg-gray-100'
    }`

  return (
    <div
      role="toolbar"
      aria-label="Formatting"
      className="flex flex-wrap items-center gap-0.5 border-b border-gray-100 px-3 py-1.5"
    >
      {buttons.map(([label, title, on, run], i) => (
        <button
          key={title}
          type="button"
          title={title}
          aria-label={title}
          aria-pressed={on}
          disabled={disabled}
          onClick={run}
          className={`${style(on)} ${label === 'B' ? 'font-bold' : ''} ${label === 'I' ? 'italic' : ''} ${
            i === 3 || i === 5 || i === 7 ? 'ml-1.5' : ''
          }`}
        >
          {label}
        </button>
      ))}
      {tableButtons.map(([label, title, run]) => (
        <button key={title} type="button" title={title} disabled={disabled} onClick={run} className={style(false)}>
          {label}
        </button>
      ))}
      <span className="flex-1" />
      <button
        type="button"
        title="Undo"
        aria-label="Undo"
        disabled={disabled || !active.undo}
        onClick={() => chain().undo().run()}
        className={style(false)}
      >
        ↶
      </button>
      <button
        type="button"
        title="Redo"
        aria-label="Redo"
        disabled={disabled || !active.redo}
        onClick={() => chain().redo().run()}
        className={style(false)}
      >
        ↷
      </button>
    </div>
  )
}

// ---- Reviewing the agent's changes ------------------------------------------------

function ReviewView({
  proposal,
  current,
  conversationId,
  onDone,
}: {
  proposal: DocProposal
  current: string // the file now: if it moved on, the proposal is out of date
  conversationId: string
  onDone: () => void
}) {
  const parts = changes(proposal.base_text, proposal.proposed_text)
  const count = parts.filter((p) => p.kind === 'change').length
  const [decisions, setDecisions] = useState<(boolean | undefined)[]>(() => Array(count).fill(undefined))
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const outdated = current !== proposal.base_text

  async function finish(final: boolean[]) {
    setBusy(true)
    setError(null)
    try {
      const anyAccepted = final.some(Boolean)
      await resolveProposal(conversationId, proposal.id, { text: anyAccepted ? merge(parts, final) : null })
      onDone()
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
      setBusy(false)
    }
  }

  function decide(index: number, accept: boolean) {
    const next = decisions.map((d, i) => (i === index ? accept : d))
    setDecisions(next)
    if (next.every((d) => d !== undefined)) void finish(next as boolean[])
  }

  const decided = decisions.filter((d) => d !== undefined).length
  // Each change's number among the changes (parts also hold unchanged runs).
  const numbers = parts.map((_, i) => parts.slice(0, i).filter((p) => p.kind === 'change').length)

  return (
    <>
      <div className="flex flex-wrap items-center gap-2 border-b border-gray-200 bg-blue-50/60 px-4 py-2 text-sm">
        <span className="flex-1 text-gray-700">
          {outdated
            ? 'The document changed after these edits were proposed.'
            : `The agent proposed ${count} change${count === 1 ? '' : 's'}${decided ? ` · ${decided} reviewed` : ''}`}
        </span>
        {!outdated && (
          <button
            disabled={busy}
            onClick={() => finish(Array(count).fill(true))}
            className="rounded-full bg-gray-900 px-3 py-1 text-xs text-white hover:bg-gray-700 disabled:opacity-50"
          >
            Accept all
          </button>
        )}
        <button
          disabled={busy}
          onClick={() => finish(Array(count).fill(false))}
          className="rounded-full border border-gray-300 bg-white px-3 py-1 text-xs hover:bg-gray-50 disabled:opacity-50"
        >
          {outdated ? 'Dismiss' : 'Reject all'}
        </button>
      </div>
      {error && <p className="border-b border-red-200 bg-red-50 px-4 py-2 text-sm text-red-700">{error}</p>}
      <div className="min-h-0 flex-1 overflow-y-auto px-8 py-6">
        <div className="mx-auto max-w-4xl space-y-4">
          {parts.map((part, i) => {
            if (part.kind === 'same') {
              return <Markdown key={i} text={part.blocks.join('')} conversationId={conversationId} />
            }
            const index = numbers[i]
            const decision = decisions[index]
            return (
              <div key={i} className="group relative rounded-xl border border-gray-200 p-3">
                {part.removed.length > 0 && decision !== true && (
                  <div
                    className={`rounded-lg px-3 py-1 ${decision === false ? '' : 'bg-red-50 text-red-900 line-through decoration-red-400'}`}
                    aria-label="Removed"
                  >
                    <Markdown text={part.removed.join('')} conversationId={conversationId} />
                  </div>
                )}
                {part.added.length > 0 && decision !== false && (
                  <div
                    className={`mt-1 rounded-lg px-3 py-1 ${decision === true ? '' : 'bg-green-50 text-green-900'}`}
                    aria-label="Added"
                  >
                    <Markdown text={part.added.join('')} conversationId={conversationId} />
                  </div>
                )}
                <div className="mt-2 flex items-center justify-end gap-1.5 text-xs">
                  {decision === undefined ? (
                    <>
                      <button
                        disabled={busy || outdated}
                        onClick={() => decide(index, false)}
                        className="flex items-center gap-1 rounded-full border border-gray-300 px-2.5 py-0.5 hover:bg-gray-50 disabled:opacity-50"
                      >
                        <CrossIcon className="size-3" /> Reject
                      </button>
                      <button
                        disabled={busy || outdated}
                        onClick={() => decide(index, true)}
                        className="flex items-center gap-1 rounded-full bg-gray-900 px-2.5 py-0.5 text-white hover:bg-gray-700 disabled:opacity-50"
                      >
                        <CheckIcon className="size-3" /> Accept
                      </button>
                    </>
                  ) : (
                    <button
                      disabled={busy}
                      onClick={() => setDecisions(decisions.map((d, j) => (j === index ? undefined : d)))}
                      className="text-gray-500 hover:underline"
                    >
                      {decision ? 'Accepted' : 'Rejected'} · Undo
                    </button>
                  )}
                </div>
              </div>
            )
          })}
        </div>
      </div>
    </>
  )
}
