import { useMemo, useRef, useState, type KeyboardEvent, type PointerEvent } from 'react'
import { previewUrl } from '../api/client'
import type { SelectableEntity, SelectionMap } from '../api/types'
import { referenceLabel, toReference } from '../references'

interface DrawingPreviewProps {
  revisionId: string | null
  previewSource?: string | null
  pending?: boolean
  zoom: number
  selection: SelectionMap | null
  interactionMode: 'reference' | 'inspect' | 'off'
  selectedIds: ReadonlySet<string>
  inspectedId: string | null
  onToggleEntity: (entity: SelectableEntity) => void
  onSelectEntity: (entity: SelectableEntity) => void
}

interface DragState {
  pointerId: number
  x: number
  y: number
  scrollLeft: number
  scrollTop: number
  panning: boolean
}

const PAN_THRESHOLD_PX = 4
// Later entries paint above earlier ones, so small openings and fixtures win hit-testing over rooms.
const KIND_ORDER = ['room', 'wall', 'window', 'door', 'block'] as const

const points = (outline: [number, number][]) => outline.map(([x, y]) => `${x},${y}`).join(' ')

export function DrawingPreview({
  revisionId,
  previewSource = null,
  pending = false,
  zoom,
  selection,
  interactionMode,
  selectedIds,
  inspectedId,
  onToggleEntity,
  onSelectEntity,
}: DrawingPreviewProps) {
  const viewportRef = useRef<HTMLDivElement>(null)
  const dragRef = useRef<DragState | null>(null)
  const [failedRevisionId, setFailedRevisionId] = useState<string | null>(null)
  const [isPanning, setIsPanning] = useState(false)
  const [hovered, setHovered] = useState<SelectableEntity | null>(null)

  const entities = useMemo(
    () =>
      selection
        ? KIND_ORDER.flatMap((kind) => selection.entities.filter((entity) => entity.kind === kind))
        : [],
    [selection],
  )

  function startPan(event: PointerEvent<HTMLDivElement>) {
    const viewport = viewportRef.current
    if (!viewport || !revisionId || zoom <= 1 || event.button !== 0) return
    dragRef.current = {
      pointerId: event.pointerId,
      x: event.clientX,
      y: event.clientY,
      scrollLeft: viewport.scrollLeft,
      scrollTop: viewport.scrollTop,
      panning: false,
    }
  }

  function movePan(event: PointerEvent<HTMLDivElement>) {
    const viewport = viewportRef.current
    const drag = dragRef.current
    if (!viewport || !drag || drag.pointerId !== event.pointerId) return
    const dx = event.clientX - drag.x
    const dy = event.clientY - drag.y
    if (!drag.panning) {
      if (Math.hypot(dx, dy) < PAN_THRESHOLD_PX) return
      drag.panning = true
      viewport.setPointerCapture(event.pointerId)
      setIsPanning(true)
    }
    viewport.scrollLeft = drag.scrollLeft - dx
    viewport.scrollTop = drag.scrollTop - dy
  }

  function stopPan(event: PointerEvent<HTMLDivElement>) {
    if (dragRef.current?.pointerId !== event.pointerId) return
    dragRef.current = null
    setIsPanning(false)
  }

  function toggleFromKeyboard(event: KeyboardEvent<SVGGElement>, entity: SelectableEntity) {
    if (event.key !== 'Enter' && event.key !== ' ') return
    event.preventDefault()
    if (interactionMode === 'reference') onToggleEntity(entity)
    if (interactionMode === 'inspect') onSelectEntity(entity)
  }

  const zoomedWidth = zoom > 1 ? `${zoom * 100}%` : '100%'
  const sheetWidth = zoom < 1 ? `${zoom * 100}%` : '100%'
  const showPicker = Boolean(selection && interactionMode !== 'off' && selection.revision_id === revisionId)
  const hint = hovered ? toReference(hovered) : null
  const imageSource = previewSource ?? (revisionId ? previewUrl(revisionId) : '')

  return (
    <div className="preview-frame">
      <div
        className={`preview-viewport${zoom > 1 ? ' is-zoomed' : ''}${isPanning ? ' is-panning' : ''}${showPicker ? ' is-picking' : ''}`}
        role="region"
        ref={viewportRef}
        onPointerDown={startPan}
        onPointerMove={movePan}
        onPointerUp={stopPan}
        onPointerCancel={stopPan}
        aria-label="Drawing preview. Use the zoom controls to enlarge, then drag or scroll to pan."
      >
        {!revisionId && !previewSource ? (
          <div className="preview-empty" data-pending={pending || undefined}>
            <span className="preview-empty__mark" aria-hidden="true">
              <svg viewBox="0 0 56 56">
                <path d="M8 8h40v40H8zM8 28h20M28 8v20m0 0h20M28 28v20" />
              </svg>
            </span>
            <p>{pending ? 'Drafting your plan…' : 'Load a drawing to begin'}</p>
            <span>
              {pending
                ? 'The preview will appear here once the candidate passes validation.'
                : 'The generated plan preview will appear here.'}
            </span>
          </div>
        ) : failedRevisionId === revisionId ? (
          <div className="preview-error" role="alert">
            <strong>Preview unavailable</strong>
            <span>Could not load the SVG for this saved revision.</span>
          </div>
        ) : (
          <div className="preview-scale" style={{ width: zoomedWidth }}>
            <div className="preview-sheet" style={{ width: sheetWidth }}>
              <img
                src={imageSource}
                alt="Generated 2D building floor plan. Preliminary, not for construction."
                draggable={false}
                onError={() => setFailedRevisionId(revisionId)}
                onLoad={() => setFailedRevisionId(null)}
              />
              {showPicker && selection && (
                <svg
                  className="pick-layer"
                  viewBox={`0 0 ${selection.view_box[0]} ${selection.view_box[1]}`}
                  preserveAspectRatio="xMidYMid meet"
                  role="group"
                  aria-label="Selectable drawing entities"
                  onPointerLeave={() => setHovered(null)}
                >
                  {entities.map((entity) => {
                    const selected = selectedIds.has(entity.id)
                    const inspected = inspectedId === entity.id
                    const label = referenceLabel(toReference(entity))
                    return (
                      <g
                        key={entity.id}
                        className={`pick-shape pick-shape--${entity.kind}`}
                        data-selected={selected || undefined}
                        data-inspected={inspected || undefined}
                        role={interactionMode === 'reference' ? 'checkbox' : 'button'}
                        aria-checked={interactionMode === 'reference' ? selected : undefined}
                        aria-pressed={interactionMode === 'inspect' ? inspected : undefined}
                        aria-label={`${interactionMode === 'inspect' ? 'Inspect' : 'Reference'} ${label}`}
                        tabIndex={0}
                        onClick={() => {
                          if (interactionMode === 'reference') onToggleEntity(entity)
                          if (interactionMode === 'inspect') onSelectEntity(entity)
                        }}
                        onKeyDown={(event) => toggleFromKeyboard(event, entity)}
                        onPointerEnter={() => setHovered(entity)}
                        onFocus={() => setHovered(entity)}
                        onBlur={() => setHovered(null)}
                      >
                        <polygon className="pick-shape__hit" points={points(entity.outline)} />
                        <polygon className="pick-shape__mark" points={points(entity.outline)} />
                      </g>
                    )
                  })}
                </svg>
              )}
            </div>
          </div>
        )}
      </div>
      {showPicker && (
        <p className="pick-hint" aria-live="polite">
          {hint ? (
            <>
              <strong>{referenceLabel(hint)}</strong>
              {interactionMode === 'inspect' ? (
                <span>{inspectedId === hint.id ? 'Selected for editing' : 'Click to inspect properties'}</span>
              ) : (
                <span>
                  {selectedIds.has(hint.id) ? 'Click to remove from chat' : 'Click to reference in chat'}
                </span>
              )}
            </>
          ) : (
            <span>
              {interactionMode === 'inspect'
                ? 'Click a room, wall, opening or fixture to inspect its properties.'
                : 'Click a room, wall, opening or fixture to reference it in the chat.'}
            </span>
          )}
        </p>
      )}
    </div>
  )
}
