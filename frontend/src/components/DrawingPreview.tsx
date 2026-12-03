import { useEffect, useMemo, useRef, useState, type CSSProperties, type KeyboardEvent, type PointerEvent, type RefObject } from 'react'
import { previewUrl } from '../api/client'
import type { CatalogBlock, Drawing, ManualOperation, RevisionState, SelectableEntity, SelectionMap, SvgPoint } from '../api/types'
import {
  FOOTPRINT,
  axisLock,
  blockOutline,
  clientToModel,
  customFixtureOutline,
  displacedOutline,
  fixtureFromDrag,
  formatMillimetres,
  hasCoordinateTransform,
  isResizable,
  millimetresPerPixel,
  modelToSvg,
  moveEntity,
  openingAt,
  openingOutline,
  roomFromClick,
  snapPoint,
  splitArea,
  splitFromClick,
  snapToWallAxis,
  straighten,
  type CustomFixtureDraft,
  type DrawnFixtureShape,
  type ResizeResult,
  type RoomSplit,
} from '../canvasGeometry'
import { referenceLabel, toReference } from '../references'
import { ResizeHandles } from './ResizeHandles'

export type InteractionMode =
  | 'reference' | 'inspect' | 'move' | 'place' | 'place_custom'
  | 'dimension' | 'draw_rectangle' | 'draw_circle'
  | 'draw_wall' | 'draw_room' | 'draw_door' | 'draw_window' | 'draw_note' | 'off'

export type HostedOpening = ReturnType<typeof openingAt>
type Point = [number, number]

interface DrawingPreviewProps {
  revisionId: string | null
  previewSource?: string | null
  pending?: boolean
  zoom: number
  selection: SelectionMap | null
  interactionMode: InteractionMode
  selectedIds: ReadonlySet<string>
  inspectedId: string | null
  revisionState: RevisionState | null
  svgRef: RefObject<SVGSVGElement | null>
  placement: CatalogBlock | null
  customPlacement: CustomFixtureDraft | null
  paletteGhost: SvgPoint[] | null
  onToggleEntity: (entity: SelectableEntity) => void
  onSelectEntity: (entity: SelectableEntity) => void
  onMoveEntity: (operation: ManualOperation) => Promise<void> | void
  onResizeEntity: (operations: ManualOperation[], entity: SelectableEntity) => Promise<void> | void
  /** Resize the plan footprint (east/north edges) from handles shown in Edit mode with nothing selected. */
  onResizeFootprint?: (boundary: { width_mm: number; height_mm: number }) => Promise<void> | void
  onPlace: (position: [number, number]) => void
  onPlaceCustom: (position: [number, number]) => void
  onCreateDimension: (start: [number, number], end: [number, number]) => void
  onDrawFixture: (shape: DrawnFixtureShape) => void
  onCreateWall: (start: Point, end: Point) => void
  onPickRoom: (area: { min: Point; max: Point }) => void
  onSplitRoom: (split: RoomSplit) => void
  onCreateOpening: (kind: 'door' | 'window', opening: HostedOpening) => void
  onPickNote: (position: Point) => void
  onDeleteEntity: (entity: SelectableEntity) => void
  onCanvasError: (message: string) => void
}

interface DragState {
  pointerId: number
  x: number
  y: number
  scrollLeft: number
  scrollTop: number
  panning: boolean
}

interface EntityDrag {
  pointerId: number
  entity: SelectableEntity
  startClient: [number, number]
  startModel: [number, number]
  moved: boolean
}

type SketchKind = 'dimension' | 'wall' | 'rectangle' | 'circle'
type ClickKind = 'room' | 'door' | 'window' | 'note'
const SNAP_PX = 12
const STRAIGHTEN_PX = 8

function sketchReadout(kind: SketchKind, start: [number, number], end: [number, number]): string {
  if (kind === 'dimension' || kind === 'wall') return formatMillimetres(Math.round(Math.hypot(end[0] - start[0], end[1] - start[1]) * 10) / 10)
  if (kind === 'circle') return `Ø ${formatMillimetres(Math.round(Math.hypot(end[0] - start[0], end[1] - start[1]) * 20) / 10)}`
  const width = Math.round(Math.abs(end[0] - start[0]) * 10) / 10
  const depth = Math.round(Math.abs(end[1] - start[1]) * 10) / 10
  return `${formatMillimetres(width).replace(' mm', '')} × ${formatMillimetres(depth)}`
}

function sketchOutline(
  kind: SketchKind,
  start: [number, number],
  end: [number, number],
  selection: SelectionMap,
): SvgPoint[] {
  if (kind === 'dimension' || kind === 'wall') return [modelToSvg(start, selection), modelToSvg(end, selection)]
  if (kind === 'circle') {
    const diameter = Math.hypot(end[0] - start[0], end[1] - start[1]) * 2
    return customFixtureOutline({ shape: 'circle', width_mm: diameter, depth_mm: diameter, name: '', category: 'furniture', rotation_deg: 0 }, start, selection)
  }
  return [start, [end[0], start[1]], end, [start[0], end[1]]].map((point) =>
    modelToSvg(point as [number, number], selection))
}

/** Drag (or click twice) to sketch a dimension or a fixture footprint, with feature and grid snapping. */
function SketchTool({
  kind,
  selection,
  drawing,
  svgRef,
  onDimension,
  onWall,
  onFixture,
  onReadout,
  onError,
}: {
  kind: SketchKind
  selection: SelectionMap
  drawing: Drawing
  svgRef: RefObject<SVGSVGElement | null>
  onDimension: (start: [number, number], end: [number, number]) => void
  onWall: (start: [number, number], end: [number, number]) => void
  onFixture: (shape: DrawnFixtureShape) => void
  onReadout: (text: string | null) => void
  onError: (message: string) => void
}) {
  const [start, setStart] = useState<[number, number] | null>(null)
  const [cursor, setCursor] = useState<{ point: [number, number]; feature: boolean } | null>(null)
  const gesture = useRef<{ pointerId: number; client: [number, number]; dragged: boolean } | null>(null)
  useEffect(() => () => onReadout(null), [onReadout])

  useEffect(() => {
    function cancel(event: globalThis.KeyboardEvent) {
      if (event.key !== 'Escape') return
      setStart(null)
      onReadout(null)
    }
    window.addEventListener('keydown', cancel)
    return () => window.removeEventListener('keydown', cancel)
  }, [onReadout])

  function snapped(clientX: number, clientY: number, from: [number, number] | null, free: boolean) {
    const svg = svgRef.current
    if (!svg) throw new Error('The drawing is not ready for editing.')
    const bounds = svg.getBoundingClientRect()
    const raw = clientToModel([clientX, clientY], bounds, selection)
    if (!raw) return null
    if (free) return { point: [Math.round(raw[0] * 10) / 10, Math.round(raw[1] * 10) / 10] as [number, number], feature: false }
    const mmPerPx = millimetresPerPixel(bounds, selection)
    const result = snapPoint(drawing, raw, SNAP_PX * mmPerPx)
    if (kind === 'wall') {
      // Walls join existing wall centrelines and are always horizontal or vertical.
      const axis = result.feature ? null : snapToWallAxis(drawing, raw, SNAP_PX * mmPerPx)
      const point = axis ?? result.point
      return { point: from ? axisLock(from, point) : point, feature: result.feature || Boolean(axis) }
    }
    if (from && kind === 'dimension' && !result.feature) {
      return { point: straighten(from, result.point, STRAIGHTEN_PX * mmPerPx), feature: false }
    }
    return result
  }

  function finish(from: [number, number], to: [number, number]) {
    setStart(null)
    onReadout(null)
    if (kind === 'dimension') {
      if (Math.hypot(to[0] - from[0], to[1] - from[1]) < 1) throw new Error('Choose two different points for the dimension.')
      onDimension(from, to)
    } else if (kind === 'wall') {
      onWall(from, to)
    } else {
      onFixture(fixtureFromDrag(kind, from, to))
    }
  }

  const report = (error: unknown) =>
    onError(error instanceof Error ? error.message : 'Could not complete the sketch.')

  const preview = start && cursor ? sketchOutline(kind, start, cursor.point, selection) : null
  const marker = cursor ? modelToSvg(cursor.point, selection) : null
  const markerSize = Math.max(selection.view_box[0], selection.view_box[1]) / 220

  return (
    <g className="sketch-tool">
      <rect
        className="sketch-tool__surface"
        x="0"
        y="0"
        width={selection.view_box[0]}
        height={selection.view_box[1]}
        fill="transparent"
        pointerEvents="all"
        onPointerDown={(event) => {
          if (event.button !== 0) return
          event.stopPropagation()
          try {
            const hit = snapped(event.clientX, event.clientY, start, event.altKey)
            if (!hit) throw new Error('Start on the drawing.')
            if (start) {
              finish(start, hit.point)
              return
            }
            event.currentTarget.setPointerCapture(event.pointerId)
            gesture.current = { pointerId: event.pointerId, client: [event.clientX, event.clientY], dragged: false }
            setStart(hit.point)
            setCursor(hit)
          } catch (error) {
            setStart(null)
            report(error)
          }
        }}
        onPointerMove={(event) => {
          try {
            const hit = snapped(event.clientX, event.clientY, start, event.altKey)
            setCursor(hit)
            const drag = gesture.current
            if (drag && drag.pointerId === event.pointerId && !drag.dragged &&
              Math.hypot(event.clientX - drag.client[0], event.clientY - drag.client[1]) >= PAN_THRESHOLD_PX) {
              drag.dragged = true
            }
            onReadout(start && hit ? sketchReadout(kind, start, hit.point) : null)
          } catch (error) {
            setCursor(null)
            report(error)
          }
        }}
        onPointerUp={(event) => {
          const drag = gesture.current
          if (!drag || drag.pointerId !== event.pointerId) return
          event.stopPropagation()
          gesture.current = null
          // A click without dragging leaves the start point set; the next click finishes.
          if (!drag.dragged || !start) return
          try {
            const hit = snapped(event.clientX, event.clientY, start, event.altKey)
            if (!hit) throw new Error('Finish on the drawing.')
            finish(start, hit.point)
          } catch (error) {
            setStart(null)
            onReadout(null)
            report(error)
          }
        }}
        onPointerCancel={() => {
          gesture.current = null
          setStart(null)
          onReadout(null)
        }}
        onPointerLeave={() => setCursor(null)}
        onClick={(event) => event.stopPropagation()}
      />
      {preview && (kind === 'dimension' || kind === 'wall' ? (
        <polyline className={kind === 'wall' ? 'wall-preview' : 'dimension-preview'} points={points(preview)} aria-hidden="true" />
      ) : (
        <polygon className="drag-preview" points={points(preview)} aria-hidden="true" />
      ))}
      {marker && (
        <rect
          className="snap-marker"
          data-feature={cursor?.feature || undefined}
          x={marker[0] - markerSize}
          y={marker[1] - markerSize}
          width={markerSize * 2}
          height={markerSize * 2}
          aria-hidden="true"
        />
      )}
    </g>
  )
}

const OPENING_WIDTH: Record<'door' | 'window', number> = { door: 900, window: 1200 }

/** Single-click tools: fill a room, host a door or window on a wall, or drop a note. */
function ClickTool({
  kind,
  selection,
  drawing,
  svgRef,
  onRoom,
  onSplitRoom,
  onOpening,
  onNote,
  onReadout,
  onError,
}: {
  kind: ClickKind
  selection: SelectionMap
  drawing: Drawing
  svgRef: RefObject<SVGSVGElement | null>
  onRoom: (area: { min: Point; max: Point }) => void
  onSplitRoom: (split: RoomSplit) => void
  onOpening: (kind: 'door' | 'window', opening: HostedOpening) => void
  onNote: (position: Point) => void
  onReadout: (text: string | null) => void
  onError: (message: string) => void
}) {
  const [preview, setPreview] = useState<SvgPoint[] | null>(null)
  useEffect(() => () => onReadout(null), [onReadout])

  function resolve(clientX: number, clientY: number) {
    const svg = svgRef.current
    if (!svg) throw new Error('The drawing is not ready for editing.')
    const bounds = svg.getBoundingClientRect()
    const point = clientToModel([clientX, clientY], bounds, selection)
    if (!point) throw new Error('Click on the drawing.')
    if (kind === 'room') {
      const split = splitFromClick(drawing, point)
      if (split) return { kind: 'split', point, split } as const
      return { kind, point, area: roomFromClick(drawing, point) } as const
    }
    if (kind === 'note') return { kind, point } as const
    const tolerance = SNAP_PX * millimetresPerPixel(bounds, selection)
    return { kind, point, opening: openingAt(drawing, point, OPENING_WIDTH[kind], tolerance) } as const
  }

  return (
    <g className="sketch-tool">
      <rect
        className="sketch-tool__surface"
        data-tool={kind}
        x="0"
        y="0"
        width={selection.view_box[0]}
        height={selection.view_box[1]}
        fill="transparent"
        pointerEvents="all"
        onPointerDown={(event) => event.stopPropagation()}
        onPointerMove={(event) => {
          try {
            const hit = resolve(event.clientX, event.clientY)
            if (hit.kind === 'split') {
              const { min, max } = splitArea(hit.split)
              setPreview([min, [max[0], min[1]], max, [min[0], max[1]]].map((p) => modelToSvg(p as Point, selection)))
              onReadout(`New room · ${formatMillimetres(hit.split.size_mm)} off the ${hit.split.side} of ${hit.split.host.name}`)
            } else if (hit.kind === 'room') {
              const { min, max } = hit.area
              setPreview([min, [max[0], min[1]], max, [min[0], max[1]]].map((p) => modelToSvg(p as Point, selection)))
              onReadout(`${formatMillimetres(max[0] - min[0]).replace(' mm', '')} × ${formatMillimetres(max[1] - min[1])}`)
            } else if (hit.kind === 'note') {
              setPreview(null)
              onReadout(null)
            } else {
              setPreview(openingOutline(hit.opening, selection))
              onReadout(`${formatMillimetres(hit.opening.width_mm)} ${kind}`)
            }
          } catch {
            setPreview(null)
            onReadout(null)
          }
        }}
        onPointerLeave={() => {
          setPreview(null)
          onReadout(null)
        }}
        onClick={(event) => {
          event.stopPropagation()
          try {
            const hit = resolve(event.clientX, event.clientY)
            setPreview(null)
            onReadout(null)
            if (hit.kind === 'split') onSplitRoom(hit.split)
            else if (hit.kind === 'room') onRoom(hit.area)
            else if (hit.kind === 'note') onNote(hit.point)
            else onOpening(hit.kind, hit.opening)
          } catch (error) {
            onError(error instanceof Error ? error.message : 'Could not use the tool here.')
          }
        }}
      />
      {preview && (
        <polygon className={kind === 'room' ? 'room-preview' : 'drag-preview'} points={points(preview)} aria-hidden="true" />
      )}
    </g>
  )
}

const CLICK_HINTS: Record<ClickKind, string> = {
  room: 'Click a space enclosed by walls to make it a room, or inside a room to split one off',
  door: 'Click on a wall to add a 900 mm door',
  window: 'Click on a wall to add a 1200 mm window',
  note: 'Click where the note should go',
}

const SKETCH_HINTS: Record<SketchKind, string> = {
  dimension: 'Drag between two points — snaps to corners and straightens',
  wall: 'Click or drag from start to end — joins existing walls',
  rectangle: 'Drag corner to corner to draw the fixture',
  circle: 'Drag from the centre outward to size the circle',
}

const PAN_THRESHOLD_PX = 4
// Later entries paint above earlier ones, so small openings and fixtures win hit-testing over rooms.
const KIND_ORDER = ['room', 'wall', 'window', 'door', 'block', 'custom_fixture', 'annotation', 'dimension'] as const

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
  revisionState,
  svgRef,
  placement,
  customPlacement,
  paletteGhost,
  onToggleEntity,
  onSelectEntity,
  onMoveEntity,
  onResizeEntity,
  onResizeFootprint,
  onPlace,
  onPlaceCustom,
  onCreateDimension,
  onDrawFixture,
  onCreateWall,
  onPickRoom,
  onSplitRoom,
  onCreateOpening,
  onPickNote,
  onDeleteEntity,
  onCanvasError,
}: DrawingPreviewProps) {
  const viewportRef = useRef<HTMLDivElement>(null)
  const dragRef = useRef<DragState | null>(null)
  const entityDragRef = useRef<EntityDrag | null>(null)
  const suppressClick = useRef(false)
  const [failedRevisionId, setFailedRevisionId] = useState<string | null>(null)
  const [isPanning, setIsPanning] = useState(false)
  const [isDraggingEntity, setIsDraggingEntity] = useState(false)
  const [entityGhost, setEntityGhost] = useState<SvgPoint[] | null>(null)
  const [placementGhost, setPlacementGhost] = useState<SvgPoint[] | null>(null)
  const [dragProblem, setDragProblem] = useState<string | null>(null)
  const [hovered, setHovered] = useState<SelectableEntity | null>(null)
  const [loaded, setLoaded] = useState<{ source: string; revisionId: string | null } | null>(null)
  const [heldSelection, setHeldSelection] = useState<SelectionMap | null>(null)
  const [pendingMove, setPendingMove] = useState<{ revisionId: string; ghost: SvgPoint[] } | null>(null)
  const [sketchReadoutText, setSketchReadoutText] = useState<string | null>(null)
  const [resizePreview, setResizePreview] = useState<{ outline: SvgPoint[]; readout: string } | null>(null)
  const sketchKind: SketchKind | null = interactionMode === 'dimension' ? 'dimension'
    : interactionMode === 'draw_wall' ? 'wall'
      : interactionMode === 'draw_rectangle' ? 'rectangle'
        : interactionMode === 'draw_circle' ? 'circle' : null
  const clickKind: ClickKind | null = interactionMode === 'draw_room' ? 'room'
    : interactionMode === 'draw_door' ? 'door'
      : interactionMode === 'draw_window' ? 'window'
        : interactionMode === 'draw_note' ? 'note' : null
  const toolKind = sketchKind ?? clickKind
  const latestRevisionId = useRef(revisionId)
  useEffect(() => {
    latestRevisionId.current = revisionId
  }, [revisionId])
  const imageSource = previewSource ?? (revisionId ? previewUrl(revisionId) : '')
  // Until the new SVG has loaded, the previous one stays on screen with its own pick layer.
  const showingPrevious = Boolean(loaded && imageSource && loaded.source !== imageSource)
  const visibleRevisionId = showingPrevious ? loaded!.revisionId : revisionId
  if (selection && selection !== heldSelection && selection.revision_id === visibleRevisionId) {
    setHeldSelection(selection)
  }
  const visibleSelection = [selection, heldSelection].find(
    (candidate) => candidate && candidate.revision_id === visibleRevisionId,
  ) ?? null
  if (pendingMove && pendingMove.revisionId !== visibleRevisionId) setPendingMove(null)

  const entities = useMemo(
    () =>
      visibleSelection
        ? KIND_ORDER.flatMap((kind) => visibleSelection.entities.filter((entity) => entity.kind === kind))
        : [],
    [visibleSelection],
  )

  const deleteTarget = (interactionMode === 'move' || interactionMode === 'inspect')
    ? hovered ?? entities.find((entity) => entity.id === inspectedId) ?? null
    : null
  useEffect(() => {
    if (!deleteTarget || showingPrevious) return
    function remove(event: globalThis.KeyboardEvent) {
      if (event.key !== 'Delete' && event.key !== 'Backspace') return
      const target = event.target
      if (target instanceof Element && target.closest('input, textarea, select, [contenteditable="true"]')) return
      event.preventDefault()
      setHovered(null)
      onDeleteEntity(deleteTarget!)
    }
    window.addEventListener('keydown', remove)
    return () => window.removeEventListener('keydown', remove)
  }, [deleteTarget, showingPrevious, onDeleteEntity])

  function startPan(event: PointerEvent<HTMLDivElement>) {
    const viewport = viewportRef.current
    if (!viewport || !revisionId || zoom <= 1 || event.button !== 0) return
    suppressClick.current = false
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
    suppressClick.current = dragRef.current.panning
    dragRef.current = null
    setIsPanning(false)
  }

  function modelAt(clientX: number, clientY: number): [number, number] | null {
    if (!svgRef.current || !visibleSelection) throw new Error('The drawing is not ready for editing.')
    return clientToModel([clientX, clientY], svgRef.current.getBoundingClientRect(), visibleSelection)
  }

  function startEntityDrag(event: PointerEvent<SVGGElement>, entity: SelectableEntity) {
    if (interactionMode !== 'move' || event.button !== 0 || !revisionState) return
    event.stopPropagation()
    try {
      const startModel = modelAt(event.clientX, event.clientY)
      if (!startModel) throw new Error('Start the move on the drawing.')
      event.currentTarget.setPointerCapture(event.pointerId)
      entityDragRef.current = {
        pointerId: event.pointerId,
        entity,
        startClient: [event.clientX, event.clientY],
        startModel,
        moved: false,
      }
      setDragProblem(null)
    } catch (error) {
      onCanvasError(error instanceof Error ? error.message : 'Could not start the move.')
    }
  }

  function dragEntity(event: PointerEvent<SVGGElement>) {
    const drag = entityDragRef.current
    if (!drag || drag.pointerId !== event.pointerId || !revisionState || !visibleSelection) return
    event.stopPropagation()
    if (!drag.moved && Math.hypot(event.clientX - drag.startClient[0], event.clientY - drag.startClient[1]) < PAN_THRESHOLD_PX) return
    drag.moved = true
    setIsDraggingEntity(true)
    try {
      const point = modelAt(event.clientX, event.clientY)
      if (!point) throw new Error('Drop the item on the drawing.')
      const result = moveEntity(revisionState.drawing, drag.entity, [
        point[0] - drag.startModel[0], point[1] - drag.startModel[1],
      ])
      setEntityGhost(result ? displacedOutline(drag.entity.outline, result.displacement, visibleSelection) : null)
      setDragProblem(null)
    } catch (error) {
      setEntityGhost(null)
      setDragProblem(error instanceof Error ? error.message : 'The move is unavailable.')
    }
  }

  function finishEntityDrag(event: PointerEvent<SVGGElement>, cancelled = false) {
    const drag = entityDragRef.current
    if (!drag || drag.pointerId !== event.pointerId) return
    event.stopPropagation()
    entityDragRef.current = null
    setIsDraggingEntity(false)
    setEntityGhost(null)
    setDragProblem(null)
    if (cancelled) return
    if (!drag.moved) {
      onSelectEntity(drag.entity)
      return
    }
    try {
      if (!revisionState) throw new Error('The drawing is not ready for editing.')
      const point = modelAt(event.clientX, event.clientY)
      if (!point) throw new Error('Drop the item on the drawing.')
      const result = moveEntity(revisionState.drawing, drag.entity, [
        point[0] - drag.startModel[0], point[1] - drag.startModel[1],
      ])
      if (!result || !visibleSelection || !revisionId) return
      const moveRevisionId = revisionId
      // Keep the item at its drop position while the edit saves and the new drawing loads.
      setPendingMove({
        revisionId: moveRevisionId,
        ghost: displacedOutline(drag.entity.outline, result.displacement, visibleSelection),
      })
      void Promise.resolve(onMoveEntity(result.operation)).finally(() => {
        if (latestRevisionId.current === moveRevisionId) setPendingMove(null)
      })
    } catch (error) {
      onCanvasError(error instanceof Error ? error.message : 'Could not move the item.')
    }
  }

  function previewPlacement(event: PointerEvent<SVGSVGElement>) {
    if ((interactionMode !== 'place' && interactionMode !== 'place_custom') ||
      (!placement && !customPlacement) || !visibleSelection || isPanning) return
    try {
      const point = modelAt(event.clientX, event.clientY)
      setPlacementGhost(point
        ? interactionMode === 'place' && placement
          ? blockOutline(placement, point, visibleSelection)
          : customPlacement ? customFixtureOutline(customPlacement, point, visibleSelection) : null
        : null)
    } catch (error) {
      setPlacementGhost(null)
      onCanvasError(error instanceof Error ? error.message : 'Could not preview the component.')
    }
  }

  function toggleFromKeyboard(event: KeyboardEvent<SVGGElement>, entity: SelectableEntity) {
    if (event.key !== 'Enter' && event.key !== ' ') return
    event.preventDefault()
    if (interactionMode === 'reference') onToggleEntity(entity)
    if (interactionMode === 'inspect' || interactionMode === 'move') onSelectEntity(entity)
  }

  const showLayer = Boolean(visibleSelection)
  const showPicker = showLayer && interactionMode !== 'off' && !showingPrevious
  const hint = hovered && interactionMode !== 'place' && interactionMode !== 'place_custom' &&
    !toolKind ? toReference(hovered) : null
  const visibleEntities = !showPicker ? [] : interactionMode === 'move'
    ? entities.filter((entity) => entity.kind === 'block' || entity.kind === 'custom_fixture' ||
      entity.kind === 'door' || entity.kind === 'window')
    : interactionMode === 'place' || interactionMode === 'place_custom' || toolKind
      ? [] : entities
  const resizing = interactionMode === 'inspect' && !showingPrevious && !pendingMove && revisionState &&
    hasCoordinateTransform(visibleSelection)
    ? inspectedId
      ? entities.find((entity) => entity.id === inspectedId && isResizable(entity.kind)) ?? null
      : onResizeFootprint ? FOOTPRINT : null
    : null

  function commitResize(entity: SelectableEntity | typeof FOOTPRINT, result: ResizeResult, outline: SvgPoint[]) {
    if (!revisionId) return
    const resizeRevisionId = revisionId
    setPendingMove({ revisionId: resizeRevisionId, ghost: outline })
    const saving = result.boundary && onResizeFootprint
      ? onResizeFootprint(result.boundary)
      : entity.kind === FOOTPRINT.kind ? undefined : onResizeEntity(result.operations, entity)
    void Promise.resolve(saving).finally(() => {
      if (latestRevisionId.current === resizeRevisionId) setPendingMove(null)
    })
  }

  const ghost = resizePreview?.outline ?? entityGhost ?? pendingMove?.ghost ?? paletteGhost ??
    ((interactionMode === 'place' || interactionMode === 'place_custom') ? placementGhost : null)

  return (
    <div className="preview-frame">
      <div
        className={`preview-viewport${zoom > 1 ? ' is-zoomed' : ''}${isPanning ? ' is-panning' : ''}${showPicker ? ' is-picking' : ''}${interactionMode === 'move' ? ' is-moving' : ''}${isDraggingEntity ? ' is-dragging-entity' : ''}`}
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
            <p>{pending ? 'Drafting your plan…' : 'No drawing yet'}</p>
          </div>
        ) : failedRevisionId === revisionId ? (
          <div className="preview-error" role="alert">
            <strong>Preview unavailable</strong>
            <span>The SVG for this revision could not be loaded. Try another revision or refresh.</span>
          </div>
        ) : (
          <div className="preview-scale" style={{ '--zoom': zoom } as CSSProperties}>
            <div className="preview-sheet">
              {showingPrevious && (
                <img className="preview-sheet__previous" src={loaded!.source} alt="" aria-hidden="true" draggable={false} />
              )}
              <img
                src={imageSource}
                alt="Generated 2D building floor plan. Preliminary, not for construction."
                draggable={false}
                data-loaded={loaded?.source === imageSource || undefined}
                data-swap={loaded !== null || undefined}
                onError={() => setFailedRevisionId(revisionId)}
                onLoad={() => {
                  setFailedRevisionId(null)
                  setLoaded({ source: imageSource, revisionId })
                }}
              />
              {showLayer && visibleSelection && (
                <svg
                  className="pick-layer"
                  ref={svgRef}
                  viewBox={`0 0 ${visibleSelection.view_box[0]} ${visibleSelection.view_box[1]}`}
                  preserveAspectRatio="xMidYMid meet"
                  role="group"
                  aria-label="Selectable drawing entities"
                  onPointerMove={previewPlacement}
                  onPointerLeave={() => {
                    setHovered(null)
                    setPlacementGhost(null)
                  }}
                  onClick={(event) => {
                    if (suppressClick.current) {
                      suppressClick.current = false
                      return
                    }
                    if (interactionMode !== 'place' && interactionMode !== 'place_custom') return
                    try {
                      const position = modelAt(event.clientX, event.clientY)
                      if (!position) throw new Error('Choose a position on the drawing.')
                      if (interactionMode === 'place') {
                        setPlacementGhost(null)
                        onPlace(position)
                      } else {
                        setPlacementGhost(null)
                        onPlaceCustom(position)
                      }
                    } catch (error) {
                      onCanvasError(error instanceof Error ? error.message : 'Could not complete the drawing action.')
                    }
                  }}
                >
                  {visibleEntities.map((entity) => {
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
                        aria-label={`${interactionMode === 'inspect' ? 'Inspect' : interactionMode === 'move' ? 'Move' : 'Reference'} ${label}`}
                        tabIndex={0}
                        onClick={() => {
                          if (suppressClick.current) {
                            suppressClick.current = false
                            return
                          }
                          if (interactionMode === 'reference') onToggleEntity(entity)
                          if (interactionMode === 'inspect') onSelectEntity(entity)
                        }}
                        onKeyDown={(event) => toggleFromKeyboard(event, entity)}
                        onPointerDown={(event) => startEntityDrag(event, entity)}
                        onPointerMove={dragEntity}
                        onPointerUp={(event) => finishEntityDrag(event)}
                        onPointerCancel={(event) => finishEntityDrag(event, true)}
                        onLostPointerCapture={(event) => finishEntityDrag(event, true)}
                        onPointerEnter={() => setHovered(entity)}
                        onPointerLeave={() => setHovered((current) => current?.id === entity.id ? null : current)}
                        onFocus={() => setHovered(entity)}
                        onBlur={() => setHovered(null)}
                      >
                        <polygon className="pick-shape__hit" points={points(entity.outline)} />
                        <polygon className="pick-shape__mark" points={points(entity.outline)} />
                      </g>
                    )
                  })}
                  {ghost && (
                    <polygon
                      className="drag-preview"
                      data-pending={(!entityGhost && pendingMove) ? true : undefined}
                      points={points(ghost)}
                      aria-hidden="true"
                    />
                  )}
                  {resizing && revisionState && visibleSelection && (
                    <ResizeHandles
                      key={`${visibleRevisionId}-${resizing.id}`}
                      entity={resizing}
                      drawing={revisionState.drawing}
                      selection={visibleSelection}
                      svgRef={svgRef}
                      onPreview={setResizePreview}
                      onProblem={setDragProblem}
                      onCommit={(result, outline) => commitResize(resizing, result, outline)}
                    />
                  )}
                  {sketchKind && !showingPrevious && revisionState && (
                    <SketchTool
                      key={`${visibleRevisionId}-${sketchKind}`}
                      kind={sketchKind}
                      selection={visibleSelection}
                      drawing={revisionState.drawing}
                      svgRef={svgRef}
                      onDimension={onCreateDimension}
                      onWall={onCreateWall}
                      onFixture={onDrawFixture}
                      onReadout={setSketchReadoutText}
                      onError={onCanvasError}
                    />
                  )}
                  {clickKind && !showingPrevious && revisionState && (
                    <ClickTool
                      key={`${visibleRevisionId}-${clickKind}`}
                      kind={clickKind}
                      selection={visibleSelection}
                      drawing={revisionState.drawing}
                      svgRef={svgRef}
                      onRoom={onPickRoom}
                      onSplitRoom={onSplitRoom}
                      onOpening={onCreateOpening}
                      onNote={onPickNote}
                      onReadout={setSketchReadoutText}
                      onError={onCanvasError}
                    />
                  )}
                </svg>
              )}
            </div>
          </div>
        )}
      </div>
      {showPicker && (hint || dragProblem || resizePreview || resizing?.kind === FOOTPRINT.kind) && (
        <p className="pick-hint" aria-live="polite">
          {dragProblem ? <span>{dragProblem}</span> : resizePreview ? (
            <>
              <strong>{resizePreview.readout}</strong>
              <span>Release to apply · Alt for free sizing</span>
            </>
          ) : !hint ? (
            <>
              <strong>Plan footprint</strong>
              <span>Drag the sheet's edge handles to resize · click an item to edit it</span>
            </>
          ) : (
            <>
              <strong>{referenceLabel(hint)}</strong>
              <span>
                {interactionMode === 'move' ? 'Drag to move · click to edit · Del to remove'
                  : interactionMode === 'inspect' ? inspectedId === hint.id
                    ? isResizable(hint.kind) ? 'Drag a handle to resize · Del to remove' : 'Editing · Del to remove'
                    : 'Click to edit · Del to remove'
                    : selectedIds.has(hint.id) ? 'Remove from chat' : 'Add to chat'}
              </span>
            </>
          )}
        </p>
      )}
      {toolKind && (
        <p className="pick-hint" role="status">
          {sketchReadoutText ? <strong>{sketchReadoutText}</strong> : null}
          <span>
            {sketchKind ? `${SKETCH_HINTS[sketchKind]} · Alt for free placement` : CLICK_HINTS[clickKind!]}
            {' · Esc to finish'}
          </span>
        </p>
      )}
    </div>
  )
}
