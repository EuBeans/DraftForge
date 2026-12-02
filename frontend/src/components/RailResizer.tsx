import { useRef, useState, type KeyboardEvent, type PointerEvent } from 'react'
import { RAIL_DEFAULT, RAIL_MAX, RAIL_MIN } from '../hooks/useRailWidth'

const STEP = 16
const LARGE_STEP = 64

export function RailResizer({ width, onChange }: { width: number; onChange: (width: number, persist?: boolean) => void }) {
  const drag = useRef<{ pointerId: number; x: number; width: number } | null>(null)
  const [dragging, setDragging] = useState(false)

  function start(event: PointerEvent<HTMLDivElement>) {
    if (event.button !== 0) return
    drag.current = { pointerId: event.pointerId, x: event.clientX, width }
    event.currentTarget.setPointerCapture(event.pointerId)
    setDragging(true)
  }

  function move(event: PointerEvent<HTMLDivElement>) {
    const current = drag.current
    if (!current || current.pointerId !== event.pointerId) return
    onChange(current.width + event.clientX - current.x, false)
  }

  function stop(event: PointerEvent<HTMLDivElement>) {
    const current = drag.current
    if (!current || current.pointerId !== event.pointerId) return
    drag.current = null
    setDragging(false)
    onChange(current.width + event.clientX - current.x)
  }

  function nudge(event: KeyboardEvent<HTMLDivElement>) {
    const step = event.shiftKey ? LARGE_STEP : STEP
    const next =
      event.key === 'ArrowLeft' ? width - step
        : event.key === 'ArrowRight' ? width + step
          : event.key === 'Home' ? RAIL_MIN
            : event.key === 'End' ? RAIL_MAX
              : null
    if (next === null) return
    event.preventDefault()
    onChange(next)
  }

  return (
    <div
      className="rail-resizer"
      role="separator"
      aria-orientation="vertical"
      aria-label="Resize chat panel"
      aria-valuenow={width}
      aria-valuemin={RAIL_MIN}
      aria-valuemax={RAIL_MAX}
      tabIndex={0}
      data-dragging={dragging || undefined}
      onPointerDown={start}
      onPointerMove={move}
      onPointerUp={stop}
      onPointerCancel={stop}
      onKeyDown={nudge}
      onDoubleClick={() => onChange(RAIL_DEFAULT)}
    />
  )
}
