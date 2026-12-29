import ReactMarkdown, { type Components } from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { fileUrl, isImage } from './api'

// Renders the agent's answer as Markdown.
//
// Security: model output is untrusted (prompt injection).
// - Raw HTML renders as text (no rehype-raw).
// - react-markdown drops unsafe URLs such as javascript:.
// - Images load only from this conversation's outputs; others render as links
//   (an image URL could exfiltrate data without a click).

export default function Markdown({ text, conversationId }: { text: string; conversationId: string }) {
  const components: Components = {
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
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={components}>
        {text}
      </ReactMarkdown>
    </div>
  )
}
