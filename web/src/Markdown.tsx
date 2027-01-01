import { useId, useMemo, useState, type ReactNode } from 'react'
import ReactMarkdown, { type Components } from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { fileUrl, isImage } from './api'
import { flash, openStep, parseSources, REF_HREF, remarkCitations, type Source } from './citations'

// Renders the agent's answer as Markdown.
//
// Security: model output is untrusted (prompt injection).
// - Raw HTML renders as text (no rehype-raw).
// - react-markdown drops unsafe URLs such as javascript:.
// - Images load only from this conversation's outputs; others render as links
//   (an image URL could exfiltrate data without a click).
//
// Citations: [n] markers with a Sources entry become superscripts with the
// entry as a tooltip, linking to the entry; [query](#Q3) links in the entries
// open that tool step (citations.ts).

export default function Markdown({ text, conversationId }: { text: string; conversationId: string }) {
  const sources = useMemo(() => parseSources(text), [text])
  const prefix = `cite${useId().replace(/:/g, '')}`
  const plugins = useMemo(() => [remarkGfm, remarkCitations(sources, prefix)], [sources, prefix])
  const components: Components = {
    sup: ({ children, ...props }) => {
      const n = Number((props as { 'data-cite'?: string })['data-cite'])
      const source = sources.get(n)
      if (!source) return <sup>{children}</sup>
      return (
        <Citation source={source} target={`${prefix}-${n}`}>
          {children}
        </Citation>
      )
    },
    img: ({ src, alt }) => {
      const path = typeof src === 'string' ? src : ''
      const url = fileUrl(conversationId, path)
      if (url && isImage(path)) return <img src={url} alt={alt ?? ''} className="max-w-full rounded border" />
      return (
        <a href={url ?? path} target="_blank" rel="noreferrer">
          [image: {alt || 'untitled'}]
        </a>
      )
    },
    a: ({ href, children }) => {
      // A link to the tool step behind a citation.
      const ref = href?.match(REF_HREF)?.[1]
      if (ref) {
        return (
          <button type="button" onClick={() => openStep(ref)} className="text-blue-600 hover:underline">
            {children}
          </button>
        )
      }
      // Links to this conversation's outputs become downloads.
      const url = href ? fileUrl(conversationId, href) : null
      if (url) return <a href={url} download>{children}</a>
      // Other links: new tab, no referrer.
      return (
        <a href={href} target="_blank" rel="noreferrer">
          {children}
        </a>
      )
    },
  }

  return (
    <div className="markdown">
      <ReactMarkdown remarkPlugins={plugins} components={components}>
        {text}
      </ReactMarkdown>
    </div>
  )
}

// A citation superscript: hover or focus shows its source; a click goes to the
// source's entry in the list (`target`, its id). An inline span, not a button:
// a button is inline-block, so the line could break between a number and its marker.
function Citation({ source, target, children }: { source: Source; target: string; children: ReactNode }) {
  const [tooltip, setTooltip] = useState<'above' | 'below' | null>(null)
  const show = (event: { currentTarget: HTMLElement }) =>
    setTooltip(event.currentTarget.getBoundingClientRect().top < 160 ? 'below' : 'above')
  const open = () => {
    const entry = document.getElementById(target)
    if (entry) flash(entry)
  }
  return (
    <sup className="relative">
      <span
        role="button"
        tabIndex={0}
        onClick={open}
        onKeyDown={(event) => {
          if (event.key === 'Enter' || event.key === ' ') {
            event.preventDefault()
            open()
          }
        }}
        onMouseEnter={show}
        onMouseLeave={() => setTooltip(null)}
        onFocus={show}
        onBlur={() => setTooltip(null)}
        aria-label={`Source: ${source.text}`}
        className="ml-0.5 cursor-pointer rounded bg-gray-100 px-1 text-[0.7rem] font-medium text-gray-600 hover:bg-gray-200 hover:text-gray-900"
      >
        {children}
      </span>
      {tooltip && (
        <span
          role="tooltip"
          className={`absolute left-0 z-30 block w-72 rounded-lg border border-gray-200 bg-white px-3 py-2 text-xs leading-5 font-normal text-gray-700 shadow-lg ${
            tooltip === 'above' ? 'bottom-full mb-1.5' : 'top-full mt-1.5'
          }`}
        >
          {source.text}
        </span>
      )}
    </sup>
  )
}
