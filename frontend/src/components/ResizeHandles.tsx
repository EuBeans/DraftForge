import { useLayoutEffect, useRef, useState, type KeyboardEvent, type MouseEvent, type PointerEvent, type RefObject } from 'react'
import type { Drawing, SelectionMap, SvgPoint } from '../api/types'
import { FOOTPRINT, clientToModel, modelToSvg, resizeEntity, resizeHandles, type ResizeResult } from '../canvasGeometry'

type Point = [number, number]
const HANDLE_PX = 10
const HIT_PX = 22
const NUDGE_MM = 10
const BIG_NUDGE_MM = 100

interface ResizeHandlesProps {
  entity: { kind: string; id: string; label: string }
  drawing: Drawing
  selection: SelectionMap
  svgRef: RefObject<SVGSVGElement | null>
  onPreview: (preview: { outline: SvgPoint[]; readout: string } | null) => void
  onProblem: (message: string | null) => void
  onCommit: (result: ResizeResult, outline: SvgPoint[]) => void
}

/** Square handles on the selected item (or the plan footprint); drag one, or focus it and use the arrow keys. */
export function ResizeHandles({ entity, drawing, selection, svgRef, onPreview, onProblem, onCommit }: ResizeHandlesProps) {
  const [unitsPerPx, setUnitsPerPx] = useState<number | null>(null)
  const drag = useRef<{ pointerId: number; handle: string; result: ResizeResult | null } | null>(null)
  const groupRef = useRef<SVGGElement>(null)

  // Measure our own SVG: when the pick layer remounts, its ref attaches after this effect runs.
  useLayoutEffect(() => {
    const svg = groupRef.current?.ownerSVGElement
    if (!svg) return
    const measure = () => {
      const bounds = svg.getBoundingClientRect()
      const [width, height] = selection.view_box
      const scale = Math.min(bounds.width / width, bounds.height / height)
      setUnitsPerPx(Number.isFinite(scale) && scale > 0 ? 1 / scale : 1)
    }
    measure()
    if (typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(measure)
    observer.observe(svg)
    return () => observer.disconnect()
  }, [selection])

  let handles: ReturnType<typeof resizeHandles>
  try {
    handles = resizeHandles(drawing, entity)
  } catch {
    return null
  }
  if (!handles.length) return null
  if (unitsPerPx === null) return <g className="resize-handles" ref={groupRef} />
  const footprint = entity.kind === FOOTPRINT.kind
  const centre = modelToSvg(footprint
    ? [drawing.boundary.width_mm / 2, drawing.boundary.height_mm / 2]
    : handles.length > 2
    ? [handles.reduce((sum, h) => sum + h.at[0], 0) / handles.length, handles.reduce((sum, h) => sum + h.at[1], 0) / handles.length]
    : [(handles[0].at[0] + handles[1].at[0]) / 2, (handles[0].at[1] + handles[1].at[1]) / 2], selection)

  const toSvg = (outline: Point[]) => outline.map((point) => modelToSvg(point, selection))
  const preview = (result: ResizeResult | null) =>
    onPreview(result ? { outline: toSvg(result.outline), readout: result.readout } : null)

  function cursorFor(at: SvgPoint): string {
    const dx = at[0] - centre[0]
    const dy = at[1] - centre[1]
    if (Math.abs(dx) < 1e-6) return 'ns-resize'
    if (Math.abs(dy) < 1e-6) return 'ew-resize'
    if (handles.length <= 4 && entity.kind !== 'custom_fixture' && !footprint) return Math.abs(dx) > Math.abs(dy) ? 'ew-resize' : 'ns-resize'
    return dx * dy > 0 ? 'nwse-resize' : 'nesw-resize'
  }

  function attempt(handle: string, point: Point, snap: boolean): ResizeResult | null {
    try {
      const result = resizeEntity(drawing, entity, handle, point, snap)
      onProblem(null)
      return result
    } catch (error) {
      onProblem(error instanceof Error ? error.message : 'That size is unavailable.')
      return null
    }
  }

  function modelAt(event: PointerEvent): Point | null {
    const svg = svgRef.current
    // A captured drag may leave the sheet, e.g. to grow the footprint past the paper edge.
    return svg ? clientToModel([event.clientX, event.clientY], svg.getBoundingClientRect(), selection, true) : null
  }

  function start(event: PointerEvent<SVGRectElement>, handle: string) {
    if (event.button !== 0) return
    event.stopPropagation()
    event.preventDefault()
    event.currentTarget.setPointerCapture(event.pointerId)
    drag.current = { pointerId: event.pointerId, handle, result: null }
  }

  function move(event: PointerEvent<SVGRectElement>) {
    const current = drag.current
    if (!current || current.pointerId !== event.pointerId) return
    event.stopPropagation()
    const point = modelAt(event)
    if (!point) return
    current.result = attempt(current.handle, point, !event.altKey)
    preview(current.result)
  }

  function finish(event: PointerEvent<SVGRectElement>, cancelled = false) {
    const current = drag.current
    if (!current || current.pointerId !== event.pointerId) return
    event.stopPropagation()
    drag.current = null
    preview(null)
    if (cancelled) {
      onProblem(null)
      return
    }
    if (current.result) onCommit(current.result, toSvg(current.result.outline))
  }

  function nudge(event: KeyboardEvent<SVGRectElement>, handle: string, at: Point) {
    const screen = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[event.key]
    if (!screen) return
    event.preventDefault()
    event.stopPropagation()
    // Convert the on-screen arrow direction into model axes (the SVG may flip Y).
    const [a, b, c, d] = selection.model_to_svg
    const det = a * d - b * c
    const mx = (d * screen[0] - c * screen[1]) / det
    const my = (a * screen[1] - b * screen[0]) / det
    const norm = Math.hypot(mx, my) || 1
    const step = event.shiftKey ? BIG_NUDGE_MM : NUDGE_MM
    const result = attempt(handle, [at[0] + (mx / norm) * step, at[1] + (my / norm) * step], true)
    if (result) onCommit(result, toSvg(result.outline))
  }

  const size = HANDLE_PX * unitsPerPx
  const hit = HIT_PX * unitsPerPx
  return (
    <g className={footprint ? 'resize-handles resize-handles--footprint' : 'resize-handles'} ref={groupRef}>
      {handles.map((handle, index) => {
        const [x, y] = modelToSvg(handle.at, selection)
        const cursor = cursorFor([x, y])
        const events = {
          onPointerDown: (event: PointerEvent<SVGRectElement>) => start(event, handle.id),
          onPointerMove: move,
          onPointerUp: (event: PointerEvent<SVGRectElement>) => finish(event),
          onPointerCancel: (event: PointerEvent<SVGRectElement>) => finish(event, true),
          onLostPointerCapture: (event: PointerEvent<SVGRectElement>) => finish(event, true),
          onClick: (event: MouseEvent) => event.stopPropagation(),
        }
        return (
          <g key={`${handle.id}-${index}`} className={`resize-handle--${cursor}`}>
            <rect className="resize-handle__hit" x={x - hit / 2} y={y - hit / 2} width={hit} height={hit} {...events} />
            <rect
              className="resize-handle"
              x={x - size / 2}
              y={y - size / 2}
              width={size}
              height={size}
              rx={size * 0.2}
              role="button"
              aria-roledescription="resize handle"
              tabIndex={0}
              aria-label={`Resize ${entity.label}, handle ${index + 1} of ${handles.length}. Drag, or use arrow keys (Shift for 100 mm).`}
              onKeyDown={(event) => nudge(event, handle.id, handle.at)}
              {...events}
            />
          </g>
        )
      })}
    </g>
  )
}
