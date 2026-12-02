import { useEffect, useRef, useState, type FormEvent, type PointerEvent } from 'react'
import { Button, IconButton, TextField } from '@radix-ui/themes'
import { Cross2Icon, DragHandleDots2Icon } from '@radix-ui/react-icons'
import type { CatalogBlock } from '../api/types'
import { blockName } from '../canvasGeometry'

type Point = [number, number]

interface PaletteProps {
  blocks: CatalogBlock[] | null
  loading: boolean
  error: string | null
  onClose: () => void
  onRetry: () => void
  onSelect: (block: CatalogBlock) => void
  onDrag: (block: CatalogBlock, point: Point | null) => void
  onDrop: (block: CatalogBlock, point: Point) => void
}

interface PaletteGesture {
  pointerId: number
  start: Point
  block: CatalogBlock
  moved: boolean
}

export function ComponentPalette({ blocks, loading, error, onClose, onRetry, onSelect, onDrag, onDrop }: PaletteProps) {
  const gesture = useRef<PaletteGesture | null>(null)
  const suppressClick = useRef(false)
  const [draggingId, setDraggingId] = useState<string | null>(null)

  function start(event: PointerEvent<HTMLButtonElement>, block: CatalogBlock) {
    if (event.button !== 0) return
    event.currentTarget.setPointerCapture(event.pointerId)
    gesture.current = { pointerId: event.pointerId, start: [event.clientX, event.clientY], block, moved: false }
  }

  function move(event: PointerEvent<HTMLButtonElement>) {
    const current = gesture.current
    if (!current || current.pointerId !== event.pointerId) return
    if (!current.moved && Math.hypot(event.clientX - current.start[0], event.clientY - current.start[1]) < 4) return
    if (!current.moved) {
      current.moved = true
      setDraggingId(current.block.id)
    }
    onDrag(current.block, [event.clientX, event.clientY])
  }

  function finish(event: PointerEvent<HTMLButtonElement>, cancelled = false) {
    const current = gesture.current
    if (!current || current.pointerId !== event.pointerId) return
    gesture.current = null
    setDraggingId(null)
    onDrag(current.block, null)
    if (current.moved) {
      suppressClick.current = true
      window.setTimeout(() => { suppressClick.current = false }, 0)
      if (!cancelled) onDrop(current.block, [event.clientX, event.clientY])
    }
  }

  return (
    <section className="component-palette" aria-label="Component palette" data-dragging={draggingId !== null || undefined}>
      <header className="component-palette__header">
        <h3>Components</h3>
        <IconButton type="button" variant="ghost" color="gray" aria-label="Close component palette" onClick={onClose}>
          <Cross2Icon aria-hidden="true" />
        </IconButton>
      </header>
      <p className="component-palette__hint">Drag the handle, or select an item to place it.</p>
      {loading && <p className="component-palette__hint" role="status">Loading components…</p>}
      {error && (
        <div className="component-palette__error" role="alert">
          <span>{error}</span>
          <Button type="button" size="1" variant="soft" onClick={onRetry}>Retry</Button>
        </div>
      )}
      {blocks && (
        <ul className="component-palette__list">
          {blocks.map((block) => (
            <li key={block.id}>
              <button
                type="button"
                className="component-palette__item"
                data-dragging={draggingId === block.id || undefined}
                aria-label={`Place ${blockName(block)}`}
                title={block.description}
                onPointerDown={(event) => start(event, block)}
                onPointerMove={move}
                onPointerUp={(event) => finish(event)}
                onPointerCancel={(event) => finish(event, true)}
                onLostPointerCapture={(event) => finish(event, true)}
                onClick={() => {
                  if (!suppressClick.current) onSelect(block)
                }}
              >
                <span className="component-palette__handle" aria-hidden="true"><DragHandleDots2Icon /></span>
                <span className="component-palette__text">
                  <strong>{blockName(block)}</strong>
                  <span>{block.width_mm} × {block.height_mm} mm</span>
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

interface PlacementProps {
  block: CatalogBlock
  busy: boolean
  onPlace: (point: Point) => void
  onCancel: () => void
}

export function PlacementControls({ block, busy, onPlace, onCancel }: PlacementProps) {
  const [x, setX] = useState('')
  const [y, setY] = useState('')
  const [error, setError] = useState<string | null>(null)
  const panel = useRef<HTMLElement>(null)

  useEffect(() => {
    panel.current?.focus({ preventScroll: true })
  }, [])

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const px = Number(x)
    const py = Number(y)
    if (!x.trim() || !y.trim() || !Number.isFinite(px) || !Number.isFinite(py)) {
      setError('Enter valid X and Y coordinates.')
      return
    }
    setError(null)
    onPlace([px, py])
  }

  return (
    <section className="placement-controls" aria-label="Place component" tabIndex={-1} ref={panel}>
      <div className="placement-controls__head">
        <p><strong>{blockName(block)}</strong> · choose a position</p>
        <IconButton type="button" variant="ghost" color="gray" aria-label="Cancel placement" onClick={onCancel} disabled={busy}>
          <Cross2Icon aria-hidden="true" />
        </IconButton>
      </div>
      <p className="placement-controls__hint">Click or tap the drawing to place it.</p>
      <details>
        <summary>Enter coordinates instead</summary>
        <form className="placement-controls__form" onSubmit={submit}>
          <label>
            <span>X (mm)</span>
            <TextField.Root type="number" step="any" value={x} onChange={(event) => setX(event.target.value)} disabled={busy} />
          </label>
          <label>
            <span>Y (mm)</span>
            <TextField.Root type="number" step="any" value={y} onChange={(event) => setY(event.target.value)} disabled={busy} />
          </label>
          <Button type="submit" size="2" disabled={busy}>Place</Button>
        </form>
        {error && <p className="placement-controls__error" role="alert">{error}</p>}
      </details>
    </section>
  )
}
