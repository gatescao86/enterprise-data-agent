import { useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { UPLOAD_TYPES, uploadName } from './api'
import FileChip from './FileChip'
import { ArrowUpIcon, PlusIcon, StopIcon } from './Icons'

// A file picked with "+": it uploads right away (like ChatGPT), so it is
// usually ready by the time the question is typed.
type Attachment = {
  key: number
  name: string // the name it gets on the server
  status: 'uploading' | 'ready' | 'failed'
  error?: string
}

// The message box: grows with its text, Enter sends, Shift+Enter adds a line.
// While this page streams a turn (`live`), the send button becomes Stop.
export default function Composer({
  onSend,
  onStop,
  upload,
  live,
  disabled,
  placeholder = 'Ask anything about your data',
  context,
}: {
  placeholder?: string
  context?: ReactNode // shown above the text, e.g. which document the agent will edit
  onSend: (question: string, files: string[]) => void
  onStop: () => void
  upload: (file: File) => Promise<string> // resolves to the name on the server
  live: boolean
  disabled: boolean
}) {
  const [text, setText] = useState('')
  const [attachments, setAttachments] = useState<Attachment[]>([])
  const box = useRef<HTMLTextAreaElement>(null)
  const picker = useRef<HTMLInputElement>(null)
  const nextKey = useRef(0)

  // Fit the height to the text (up to 200px, then it scrolls). A layout
  // effect runs before the browser paints, so the box never visibly jumps.
  useLayoutEffect(() => {
    const el = box.current
    if (!el) return
    el.style.height = 'auto'
    el.style.height = `${Math.min(el.scrollHeight, 200)}px`
  }, [text])

  function update(key: number, change: Partial<Attachment>) {
    setAttachments((list) => list.map((a) => (a.key === key ? { ...a, ...change } : a)))
  }

  function addFiles(files: FileList) {
    for (const file of Array.from(files)) {
      const key = nextKey.current++
      const name = uploadName(file.name)
      // Same name twice: the server replaces the file, so keep one chip.
      setAttachments((list) => [...list.filter((a) => a.name !== name), { key, name, status: 'uploading' }])
      upload(file).then(
        () => update(key, { status: 'ready' }),
        (error: Error) => update(key, { status: 'failed', error: error.message }),
      )
    }
  }

  const uploading = attachments.some((a) => a.status === 'uploading')

  function send() {
    const question = text.trim()
    if (!question || disabled || uploading) return
    onSend(
      question,
      attachments.filter((a) => a.status === 'ready').map((a) => a.name),
    )
    setText('')
    setAttachments([])
  }

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault()
        send()
      }}
      className="rounded-[28px] border border-gray-200 bg-white p-2 shadow-[0_4px_16px_rgba(0,0,0,0.06)] focus-within:border-gray-300"
    >
      {context && <div className="px-2 pt-1 pb-1.5">{context}</div>}
      {attachments.length > 0 && (
        <div className="flex flex-wrap gap-2 p-1 pb-2">
          {attachments.map((a) => (
            <FileChip
              key={a.key}
              name={a.name}
              uploading={a.status === 'uploading'}
              error={a.error}
              onRemove={() => setAttachments((list) => list.filter((x) => x.key !== a.key))}
            />
          ))}
        </div>
      )}
      <div className="flex items-end gap-1">
        {/* The real file input is hidden; the round "+" button opens it. */}
        <input
          ref={picker}
          type="file"
          accept={UPLOAD_TYPES}
          multiple
          hidden
          onChange={(e) => {
            if (e.target.files) addFiles(e.target.files)
            e.target.value = '' // so picking the same file again still fires onChange
          }}
        />
        <button
          type="button"
          onClick={() => picker.current?.click()}
          aria-label="Add files"
          title="Add PDF, CSV or Excel files"
          className="grid size-9 shrink-0 place-items-center rounded-full text-gray-700 hover:bg-gray-100"
        >
          <PlusIcon className="size-5" />
        </button>
        <textarea
          ref={box}
          rows={1}
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            // isComposing: don't send while typing with an input method (e.g. Chinese).
            if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault()
              send()
            }
          }}
          placeholder={placeholder}
          className="max-h-[200px] flex-1 resize-none bg-transparent px-1 py-2 leading-6 outline-none placeholder:text-gray-400"
          autoFocus
        />
        {live ? (
          // type="button": clicking it must not submit the form.
          <button
            type="button"
            onClick={onStop}
            aria-label="Stop"
            className="grid size-9 shrink-0 place-items-center rounded-full bg-black text-white hover:bg-gray-800"
          >
            <StopIcon />
          </button>
        ) : (
          <button
            type="submit"
            aria-label="Send"
            title={uploading ? 'Waiting for files to upload' : undefined}
            disabled={disabled || uploading || !text.trim()}
            className="grid size-9 shrink-0 place-items-center rounded-full bg-black text-white hover:bg-gray-800 disabled:bg-gray-200 disabled:text-gray-400"
          >
            <ArrowUpIcon className="size-5" />
          </button>
        )}
      </div>
    </form>
  )
}
