import { type CSSProperties, type ReactNode, useRef } from 'react'

// A frame whose width is changed by dragging one of its edges: the left edge
// for the pane on the right, the right edge for the sidebar on the left.
// Double-click the edge for the default width again (`width` null). The arrow
// keys move a focused edge too, 24 px at a time.
export default function Resizable({
  edge,
  width,
  onWidth,
  min,
  max,
  style,
  className = '',
  children,
}: {
  edge: 'left' | 'right' // the edge to drag
  width: number | null // px, or null for the default (set in `style`)
  onWidth: (width: number | null) => void
  min: number // px
  max: (space: number) => number // px, from the width of the frame's container
  style: CSSProperties // the default width, and bounds CSS keeps when the window changes
  className?: string
  children: ReactNode
}) {
  const frame = useRef<HTMLDivElement>(null)

  function clamp(px: number): number {
    const space = frame.current?.parentElement?.getBoundingClientRect().width ?? Infinity
    return Math.round(Math.max(min, Math.min(px, max(space))))
  }

  return (
    <div
      ref={frame}
      className={`relative shrink-0 ${className}`}
      style={{ ...style, minWidth: min, ...(width !== null && { width }) }}
    >
      <div
        role="separator"
        aria-orientation="vertical"
        aria-label="Resize"
        title="Drag to resize. Double-click for the default width."
        tabIndex={0}
        onPointerDown={(e) => {
          e.preventDefault()
          e.currentTarget.setPointerCapture(e.pointerId)
          document.body.style.cursor = 'col-resize'
          document.body.style.userSelect = 'none' // no text selected while dragging
        }}
        onPointerMove={(e) => {
          if (!e.currentTarget.hasPointerCapture(e.pointerId) || !frame.current) return
          // The opposite edge stays put: the width is from it to the pointer.
          const box = frame.current.getBoundingClientRect()
          onWidth(clamp(edge === 'left' ? box.right - e.clientX : e.clientX - box.left))
        }}
        onPointerUp={(e) => {
          e.currentTarget.releasePointerCapture(e.pointerId)
          document.body.style.cursor = ''
          document.body.style.userSelect = ''
        }}
        onDoubleClick={() => onWidth(null)}
        onKeyDown={(e) => {
          const outward = edge === 'left' ? 'ArrowLeft' : 'ArrowRight'
          const inward = edge === 'left' ? 'ArrowRight' : 'ArrowLeft'
          const step = e.key === outward ? 24 : e.key === inward ? -24 : 0
          if (!step || !frame.current) return
          e.preventDefault()
          onWidth(clamp(frame.current.getBoundingClientRect().width + step))
        }}
        className={`group absolute inset-y-0 z-10 w-2 cursor-col-resize outline-none ${
          edge === 'left' ? '-left-1' : '-right-1'
        }`}
      >
        <div className="mx-auto h-full w-0.5 transition-colors group-hover:bg-blue-400 group-focus-visible:bg-blue-500 group-active:bg-blue-500" />
      </div>
      {children}
    </div>
  )
}
