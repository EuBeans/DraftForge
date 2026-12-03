import type {
  Block, CatalogBlock, CustomFixture, Door, Drawing, ManualOperation, Requirements, Room, RoomSide,
  SelectableEntity, SelectionMap, SvgPoint, Wall,
} from './api/types'

type Point = [number, number]
type Bounds = Pick<DOMRect, 'left' | 'top' | 'width' | 'height'>
type MovableOperation = Extract<ManualOperation, { action: 'update'; entity_type: 'block' | 'custom_fixture' | 'door' | 'window' }>
export type CustomFixtureDraft = Omit<CustomFixture, 'id' | 'position' | 'room_id'>

const tenth = (value: number) => Math.round(value * 10) / 10

export function hasCoordinateTransform(selection: SelectionMap | null): boolean {
  const matrix = selection?.model_to_svg
  if (!Array.isArray(matrix) || matrix.length !== 6 || !matrix.every(Number.isFinite)) return false
  const determinant = matrix[0] * matrix[3] - matrix[1] * matrix[2]
  return Number.isFinite(determinant) && determinant !== 0
}

export function blockName(block: CatalogBlock): string {
  return block.id.replaceAll('_', ' ').replace(/^\w/, (letter) => letter.toUpperCase())
}

export function modelToSvg([x, y]: Point, selection: SelectionMap): SvgPoint {
  if (!hasCoordinateTransform(selection)) {
    throw new Error('The drawing coordinates are unavailable. Restart the backend and reload the project.')
  }
  const [a, b, c, d, e, f] = selection.model_to_svg
  return [a * x + c * y + e, b * x + d * y + f]
}

export function clientToModel(
  [clientX, clientY]: Point,
  bounds: Bounds,
  selection: SelectionMap,
  beyondSheet = false,
): Point | null {
  if (!hasCoordinateTransform(selection)) {
    throw new Error('The drawing coordinates are unavailable. Restart the backend and reload the project.')
  }
  const [width, height] = selection.view_box
  const scale = Math.min(bounds.width / width, bounds.height / height)
  if (!Number.isFinite(scale) || scale <= 0) throw new Error('The drawing is not ready for editing.')
  const x = (clientX - bounds.left - (bounds.width - width * scale) / 2) / scale
  const y = (clientY - bounds.top - (bounds.height - height * scale) / 2) / scale
  if (!beyondSheet && (x < 0 || y < 0 || x > width || y > height)) return null

  const [a, b, c, d, e, f] = selection.model_to_svg
  const determinant = a * d - b * c
  if (!Number.isFinite(determinant) || determinant === 0) {
    throw new Error('The drawing coordinates are unavailable. Reload the project and try again.')
  }
  return [(d * (x - e) - c * (y - f)) / determinant, (a * (y - f) - b * (x - e)) / determinant]
}

function pointInRoom(room: Room, [x, y]: Point): boolean {
  const outline = room.outline
  if (!outline) {
    return x >= room.min[0] && x <= room.max[0] && y >= room.min[1] && y <= room.max[1]
  }
  let inside = false
  for (let index = 0, previous = outline.length - 1; index < outline.length; previous = index, index += 1) {
    const [x1, y1] = outline[index]
    const [x2, y2] = outline[previous]
    const cross = (x - x1) * (y2 - y1) - (y - y1) * (x2 - x1)
    if (Math.abs(cross) < 0.1 && x >= Math.min(x1, x2) && x <= Math.max(x1, x2) &&
        y >= Math.min(y1, y2) && y <= Math.max(y1, y2)) return true
    if ((y1 > y) !== (y2 > y) && x < (x2 - x1) * (y - y1) / (y2 - y1) + x1) inside = !inside
  }
  return inside
}

function roomAt(drawing: Drawing, point: Point): string | undefined {
  return drawing.rooms.find((room) => pointInRoom(room, point))?.id
}

function positionedBlock(block: Block, position: Point, drawing: Drawing): Block {
  const result = { ...block, position: [tenth(position[0]), tenth(position[1])] as Point }
  const room = roomAt(drawing, result.position)
  if (room) result.room_id = room
  else delete result.room_id
  return result
}

export function createBlock(symbol: CatalogBlock, position: Point, drawing: Drawing): ManualOperation {
  return {
    action: 'create',
    entity_type: 'block',
    entity: positionedBlock({
      id: `fixture_${crypto.randomUUID().replaceAll('-', '')}`,
      block_id: symbol.id,
      position,
      rotation_deg: 0,
    }, position, drawing),
  }
}

export function copyFixtureOperations(
  operation: Extract<ManualOperation, { action: 'update'; entity_type: 'block' | 'custom_fixture' }>,
  drawing: Drawing,
  offsets: Point[],
): ManualOperation[] {
  return offsets.map(([dx, dy]) => {
    const position: Point = [
      tenth(operation.entity.position[0] + dx),
      tenth(operation.entity.position[1] + dy),
    ]
    if (operation.entity_type === 'block') {
      return {
        action: 'create',
        entity_type: 'block',
        entity: positionedBlock({
          ...operation.entity,
          id: `fixture_${crypto.randomUUID().replaceAll('-', '')}`,
        }, position, drawing),
      }
    }
    const entity: CustomFixture = {
      ...operation.entity,
      id: `fixture_${crypto.randomUUID().replaceAll('-', '')}`,
      position,
    }
    const room = roomAt(drawing, position)
    if (room) entity.room_id = room
    else delete entity.room_id
    return { action: 'create', entity_type: 'custom_fixture', entity }
  })
}

export function blockOutline(symbol: CatalogBlock, position: Point, selection: SelectionMap): SvgPoint[] {
  const [x, y] = position
  const halfWidth = symbol.width_mm / 2
  const halfHeight = symbol.height_mm / 2
  const corners: Point[] = [
    [x - halfWidth, y - halfHeight],
    [x + halfWidth, y - halfHeight],
    [x + halfWidth, y + halfHeight],
    [x - halfWidth, y + halfHeight],
  ]
  return corners.map((point) => modelToSvg(point, selection))
}

const CIRCLE_SEGMENTS = 48

export function customFixtureOutline(
  fixture: CustomFixtureDraft,
  position: Point,
  selection: SelectionMap,
): SvgPoint[] {
  const [x, y] = position
  if (fixture.shape === 'circle') {
    const radius = fixture.width_mm / 2
    return Array.from({ length: CIRCLE_SEGMENTS }, (_, index) => {
      const angle = (index / CIRCLE_SEGMENTS) * Math.PI * 2
      return modelToSvg([x + radius * Math.cos(angle), y + radius * Math.sin(angle)], selection)
    })
  }
  const width = fixture.rotation_deg === 90 || fixture.rotation_deg === 270
    ? fixture.depth_mm : fixture.width_mm
  const depth = fixture.rotation_deg === 90 || fixture.rotation_deg === 270
    ? fixture.width_mm : fixture.depth_mm
  const corners: Point[] = [
    [x - width / 2, y - depth / 2],
    [x + width / 2, y - depth / 2],
    [x + width / 2, y + depth / 2],
    [x - width / 2, y + depth / 2],
  ]
  return corners.map((point) => modelToSvg(point, selection))
}

export const SNAP_GRID_MM = 10
export const MIN_FIXTURE_MM = 50

/** Millimetres covered by one screen pixel at the current canvas size. */
export function millimetresPerPixel(bounds: Bounds, selection: SelectionMap): number {
  const [width, height] = selection.view_box
  const screenPerSvg = Math.min(bounds.width / width, bounds.height / height)
  const [a, b] = selection.model_to_svg
  const svgPerMm = Math.hypot(a, b)
  if (!(screenPerSvg > 0) || !(svgPerMm > 0)) throw new Error('The drawing is not ready for editing.')
  return 1 / (screenPerSvg * svgPerMm)
}

function snapCandidates(drawing: Drawing): Point[] {
  const points: Point[] = []
  for (const wall of drawing.walls) {
    points.push(wall.start, wall.end)
    const length = Math.hypot(wall.end[0] - wall.start[0], wall.end[1] - wall.start[1])
    if (!length) continue
    const ux = (wall.end[0] - wall.start[0]) / length
    const uy = (wall.end[1] - wall.start[1]) / length
    for (const opening of [...drawing.doors, ...drawing.windows]) {
      if (opening.wall_id !== wall.id) continue
      for (const along of [opening.offset_mm, opening.offset_mm + opening.width_mm]) {
        points.push([wall.start[0] + ux * along, wall.start[1] + uy * along])
      }
    }
  }
  for (const room of drawing.rooms) {
    points.push(...(room.outline ?? [
      room.min, [room.max[0], room.min[1]], room.max, [room.min[0], room.max[1]],
    ]))
  }
  for (const fixture of drawing.custom_fixtures) {
    const [x, y] = fixture.position
    points.push(fixture.position)
    if (fixture.shape === 'circle') continue
    const turned = fixture.rotation_deg === 90 || fixture.rotation_deg === 270
    const hw = (turned ? fixture.depth_mm : fixture.width_mm) / 2
    const hd = (turned ? fixture.width_mm : fixture.depth_mm) / 2
    points.push([x - hw, y - hd], [x + hw, y - hd], [x + hw, y + hd], [x - hw, y + hd])
  }
  for (const block of drawing.blocks) points.push(block.position)
  return points
}

/** Snap to the nearest drawing feature within tolerance, otherwise to the millimetre grid. */
export function snapPoint(
  drawing: Drawing,
  point: Point,
  toleranceMm: number,
): { point: Point; feature: boolean } {
  let best: Point | null = null
  let bestDistance = toleranceMm
  for (const candidate of snapCandidates(drawing)) {
    const distance = Math.hypot(candidate[0] - point[0], candidate[1] - point[1])
    if (distance <= bestDistance) {
      best = candidate
      bestDistance = distance
    }
  }
  if (best) return { point: [tenth(best[0]), tenth(best[1])], feature: true }
  const grid = (value: number) => Math.round(value / SNAP_GRID_MM) * SNAP_GRID_MM
  return { point: [grid(point[0]), grid(point[1])], feature: false }
}

/** Lock a segment to horizontal or vertical when it is within the tolerance of either axis. */
export function straighten(start: Point, end: Point, toleranceMm: number): Point {
  const dx = Math.abs(end[0] - start[0])
  const dy = Math.abs(end[1] - start[1])
  if (dy <= toleranceMm && dx > dy) return [end[0], start[1]]
  if (dx <= toleranceMm && dy > dx) return [start[0], end[1]]
  return end
}

export interface DrawnFixtureShape {
  shape: 'rectangle' | 'circle'
  position: Point
  width_mm: number
  depth_mm: number
}

/** A rectangle is dragged corner to corner; a circle is dragged from its centre outward. */
export function fixtureFromDrag(shape: 'rectangle' | 'circle', start: Point, end: Point): DrawnFixtureShape {
  if (shape === 'circle') {
    const diameter = tenth(Math.hypot(end[0] - start[0], end[1] - start[1]) * 2)
    if (diameter < MIN_FIXTURE_MM) throw new Error(`Drag out a circle at least ${MIN_FIXTURE_MM} mm across.`)
    return { shape, position: [tenth(start[0]), tenth(start[1])], width_mm: diameter, depth_mm: diameter }
  }
  const width = tenth(Math.abs(end[0] - start[0]))
  const depth = tenth(Math.abs(end[1] - start[1]))
  if (width < MIN_FIXTURE_MM || depth < MIN_FIXTURE_MM) {
    throw new Error(`Drag out a rectangle at least ${MIN_FIXTURE_MM} × ${MIN_FIXTURE_MM} mm.`)
  }
  return {
    shape,
    position: [tenth((start[0] + end[0]) / 2), tenth((start[1] + end[1]) / 2)],
    width_mm: width,
    depth_mm: depth,
  }
}

export function formatMillimetres(value: number): string {
  return `${Number.isInteger(value) ? value : value.toFixed(1)} mm`
}

export function createCustomFixture(
  fixture: CustomFixtureDraft,
  position: Point,
  drawing: Drawing,
): Extract<ManualOperation, { action: 'create'; entity_type: 'custom_fixture' }> {
  const entity: CustomFixture = {
    ...fixture,
    id: `custom_fixture_${crypto.randomUUID().replaceAll('-', '')}`,
    position: [tenth(position[0]), tenth(position[1])],
  }
  const room = roomAt(drawing, entity.position)
  if (room) entity.room_id = room
  return { action: 'create', entity_type: 'custom_fixture', entity }
}

export function moveEntity(
  drawing: Drawing,
  selected: SelectableEntity,
  [dx, dy]: Point,
): { operation: MovableOperation; displacement: Point } | null {
  if (!Number.isFinite(dx) || !Number.isFinite(dy)) throw new Error('The move position is invalid.')
  if (selected.kind === 'block') {
    const block = drawing.blocks.find((item) => item.id === selected.id)
    if (!block) throw new Error('The selected fixture is no longer available.')
    const position: Point = [tenth(block.position[0] + dx), tenth(block.position[1] + dy)]
    const displacement: Point = [position[0] - block.position[0], position[1] - block.position[1]]
    if (displacement[0] === 0 && displacement[1] === 0) return null
    return {
      operation: { action: 'update', entity_type: 'block', entity: positionedBlock(block, position, drawing) },
      displacement,
    }
  }

  if (selected.kind === 'custom_fixture') {
    const fixture = drawing.custom_fixtures.find((item) => item.id === selected.id)
    if (!fixture) throw new Error('The selected custom fixture is no longer available.')
    const position: Point = [tenth(fixture.position[0] + dx), tenth(fixture.position[1] + dy)]
    const displacement: Point = [
      position[0] - fixture.position[0], position[1] - fixture.position[1],
    ]
    if (displacement[0] === 0 && displacement[1] === 0) return null
    const entity = { ...fixture, position }
    const room = roomAt(drawing, position)
    if (room) entity.room_id = room
    else delete entity.room_id
    return { operation: { action: 'update', entity_type: 'custom_fixture', entity }, displacement }
  }

  if (selected.kind !== 'door' && selected.kind !== 'window') {
    throw new Error('Only fixtures, doors and windows can be moved.')
  }
  const opening = selected.kind === 'door'
    ? drawing.doors.find((item) => item.id === selected.id)
    : drawing.windows.find((item) => item.id === selected.id)
  const wall = drawing.walls.find((item) => item.id === opening?.wall_id)
  if (!opening || !wall) throw new Error('The opening or its host wall is no longer available.')
  const length = Math.hypot(wall.end[0] - wall.start[0], wall.end[1] - wall.start[1])
  if (!length) throw new Error('The host wall has no length.')
  const ux = (wall.end[0] - wall.start[0]) / length
  const uy = (wall.end[1] - wall.start[1]) / length
  const offset = tenth(opening.offset_mm + dx * ux + dy * uy)
  if (offset < 0 || offset + opening.width_mm > length) {
    throw new Error('The opening must remain within its host wall.')
  }
  const along = offset - opening.offset_mm
  if (along === 0) return null
  const displacement: Point = [along * ux, along * uy]
  if (selected.kind === 'door') {
    const door = drawing.doors.find((item) => item.id === selected.id)
    if (!door) throw new Error('The selected door is no longer available.')
    return { operation: { action: 'update', entity_type: 'door', entity: { ...door, offset_mm: offset } }, displacement }
  }
  const window = drawing.windows.find((item) => item.id === selected.id)
  if (!window) throw new Error('The selected window is no longer available.')
  return { operation: { action: 'update', entity_type: 'window', entity: { ...window, offset_mm: offset } }, displacement }
}

export function displacedOutline(
  outline: SvgPoint[],
  displacement: Point,
  selection: SelectionMap,
): SvgPoint[] {
  const [originX, originY] = modelToSvg([0, 0], selection)
  const [endX, endY] = modelToSvg(displacement, selection)
  return outline.map(([x, y]) => [x + endX - originX, y + endY - originY])
}

export const EXTERIOR_WALL_MM = 200
export const PARTITION_WALL_MM = 150
export const DEFAULT_DOOR_MM = 900
export const DEFAULT_WINDOW_MM = 1200

const newId = (kind: string) => `${kind}_${crypto.randomUUID().replaceAll('-', '')}`

/** An empty building: four exterior walls inset by half their thickness plus overall dimensions. */
export function shellDrawing(widthMm: number, depthMm: number): { drawing: Drawing; requirements: Requirements } {
  const min = 2 * EXTERIOR_WALL_MM + 500
  if (!Number.isFinite(widthMm) || !Number.isFinite(depthMm) || widthMm < min || depthMm < min) {
    throw new Error(`Width and depth must each be at least ${min / 1000} m.`)
  }
  if (widthMm > 200_000 || depthMm > 200_000) throw new Error('Width and depth must each be 200 m or less.')
  const w = tenth(widthMm)
  const d = tenth(depthMm)
  const h = EXTERIOR_WALL_MM / 2
  const wall = (id: string, start: Point, end: Point): Wall => ({ id, start, end, thickness_mm: EXTERIOR_WALL_MM })
  return {
    drawing: {
      schema_version: '1.0',
      units: 'mm',
      boundary: { width_mm: w, height_mm: d },
      walls: [
        wall('wall_s', [h, h], [w - h, h]),
        wall('wall_e', [w - h, h], [w - h, d - h]),
        wall('wall_n', [w - h, d - h], [h, d - h]),
        wall('wall_w', [h, d - h], [h, h]),
      ],
      rooms: [],
      doors: [],
      windows: [],
      blocks: [],
      custom_fixtures: [],
      annotations: [],
      dimensions: [
        { id: 'dim_width', start: [0, 0], end: [w, 0], offset_mm: -600 },
        { id: 'dim_depth', start: [0, 0], end: [0, d], offset_mm: 600 },
      ],
    },
    requirements: {
      width_mm: w,
      height_mm: d,
      required_room_names: [],
      required_block_ids: [],
      required_door_ids: [],
      note: 'Empty shell started in the workspace. Synthetic drafting constraints only.',
    },
  }
}

interface Rect { x0: number; y0: number; x1: number; y1: number }

/** The unextended body of a wall around its centreline. */
export function wallBody(wall: Wall): Rect {
  const half = wall.thickness_mm / 2
  return {
    x0: Math.min(wall.start[0], wall.end[0]) - (wall.start[1] === wall.end[1] ? 0 : half),
    x1: Math.max(wall.start[0], wall.end[0]) + (wall.start[1] === wall.end[1] ? 0 : half),
    y0: Math.min(wall.start[1], wall.end[1]) - (wall.start[0] === wall.end[0] ? 0 : half),
    y1: Math.max(wall.start[1], wall.end[1]) + (wall.start[0] === wall.end[0] ? 0 : half),
  }
}

const contains = (r: Rect, [x, y]: Point, pad = 0) =>
  x >= r.x0 - pad && x <= r.x1 + pad && y >= r.y0 - pad && y <= r.y1 + pad

/** Snap to the nearest wall centreline within tolerance so new walls join existing ones. */
export function snapToWallAxis(drawing: Drawing, point: Point, toleranceMm: number): Point | null {
  let best: Point | null = null
  let bestDistance = toleranceMm
  for (const wall of drawing.walls) {
    const horizontal = wall.start[1] === wall.end[1]
    const lo = Math.min(horizontal ? wall.start[0] : wall.start[1], horizontal ? wall.end[0] : wall.end[1])
    const hi = Math.max(horizontal ? wall.start[0] : wall.start[1], horizontal ? wall.end[0] : wall.end[1])
    const along = Math.min(hi, Math.max(lo, horizontal ? point[0] : point[1]))
    const candidate: Point = horizontal ? [along, wall.start[1]] : [wall.start[0], along]
    const distance = Math.hypot(candidate[0] - point[0], candidate[1] - point[1])
    if (distance <= bestDistance) {
      best = [tenth(candidate[0]), tenth(candidate[1])]
      bestDistance = distance
    }
  }
  return best
}

/** Walls must be horizontal or vertical: keep the dominant direction of the drag. */
export function axisLock(start: Point, end: Point): Point {
  return Math.abs(end[0] - start[0]) >= Math.abs(end[1] - start[1]) ? [end[0], start[1]] : [start[0], end[1]]
}

export function createWall(start: Point, end: Point): ManualOperation {
  const locked = axisLock(start, end)
  if (Math.hypot(locked[0] - start[0], locked[1] - start[1]) < 100) {
    throw new Error('Draw a wall at least 100 mm long.')
  }
  return {
    action: 'create',
    entity_type: 'wall',
    entity: { id: newId('wall'), start, end: [tenth(locked[0]), tenth(locked[1])], thickness_mm: PARTITION_WALL_MM },
  }
}

/** The free rectangle around a point, bounded by the nearest wall faces (or the sheet edge). */
export function roomFromClick(drawing: Drawing, point: Point): { min: Point; max: Point } {
  const bodies = drawing.walls.filter((wall) =>
    (wall.start[0] === wall.end[0]) !== (wall.start[1] === wall.end[1])).map(wallBody)
  if (bodies.some((body) => contains(body, point))) throw new Error('Click inside a space, not on a wall.')
  const [x, y] = point
  const rect: Rect = { x0: 0, y0: 0, x1: drawing.boundary.width_mm, y1: drawing.boundary.height_mm }
  for (const body of bodies) {
    if (body.y0 < y && y < body.y1) {
      if (body.x1 <= x) rect.x0 = Math.max(rect.x0, body.x1)
      if (body.x0 >= x) rect.x1 = Math.min(rect.x1, body.x0)
    }
    if (body.x0 < x && x < body.x1) {
      if (body.y1 <= y) rect.y0 = Math.max(rect.y0, body.y1)
      if (body.y0 >= y) rect.y1 = Math.min(rect.y1, body.y0)
    }
  }
  // Trim any wall stub that still pokes into the space, keeping the clicked point inside.
  for (let pass = 0; pass < 20; pass += 1) {
    const intruder = bodies.find((b) => b.x0 < rect.x1 && b.x1 > rect.x0 && b.y0 < rect.y1 && b.y1 > rect.y0)
    if (!intruder) break
    const options: Rect[] = []
    if (intruder.x1 <= x) options.push({ ...rect, x0: intruder.x1 })
    if (intruder.x0 >= x) options.push({ ...rect, x1: intruder.x0 })
    if (intruder.y1 <= y) options.push({ ...rect, y0: intruder.y1 })
    if (intruder.y0 >= y) options.push({ ...rect, y1: intruder.y0 })
    if (!options.length) throw new Error('Click inside a space, not on a wall.')
    const area = (r: Rect) => (r.x1 - r.x0) * (r.y1 - r.y0)
    Object.assign(rect, options.reduce((a, b) => (area(b) > area(a) ? b : a)))
  }
  if (rect.x1 - rect.x0 < 300 || rect.y1 - rect.y0 < 300) throw new Error('That space is too small for a room.')
  if (drawing.rooms.some((room) => pointInRoom(room, [x, y]))) {
    throw new Error('That space is already a room. Use Inspect to rename it.')
  }
  return { min: [tenth(rect.x0), tenth(rect.y0)], max: [tenth(rect.x1), tenth(rect.y1)] }
}

export interface RoomSplit {
  host: Room
  side: RoomSide
  size_mm: number
}

/**
 * Clicking inside an existing room marks where a partition goes: the new room takes the
 * side nearest the click, as deep as the click is from that side (rounded to 100 mm).
 */
export function splitFromClick(drawing: Drawing, point: Point): RoomSplit | null {
  const [x, y] = point
  const host = drawing.rooms.find((room) => pointInRoom(room, point))
  if (!host) return null
  if (host.outline) return null
  const gaps: [RoomSide, number, number][] = [
    ['west', x - host.min[0], host.max[0] - host.min[0]],
    ['east', host.max[0] - x, host.max[0] - host.min[0]],
    ['south', y - host.min[1], host.max[1] - host.min[1]],
    ['north', host.max[1] - y, host.max[1] - host.min[1]],
  ]
  const [side, gap, span] = gaps.reduce((a, b) => (b[1] < a[1] ? b : a))
  const largest = span - PARTITION_WALL_MM - MIN_ROOM_MM
  if (largest < MIN_ROOM_MM) return null
  const size = Math.min(largest, Math.max(MIN_ROOM_MM, Math.round(gap / 100) * 100))
  return { host, side, size_mm: size }
}

/** The rectangle a split would give the new room. */
export function splitArea({ host, side, size_mm: size }: RoomSplit): { min: Point; max: Point } {
  const [x0, y0] = host.min
  const [x1, y1] = host.max
  if (side === 'north') return { min: [x0, y1 - size], max: [x1, y1] }
  if (side === 'south') return { min: [x0, y0], max: [x1, y0 + size] }
  if (side === 'east') return { min: [x1 - size, y0], max: [x1, y1] }
  return { min: [x0, y0], max: [x0 + size, y1] }
}

/** A room plus a centred label annotation so the name prints on the drawing. */
export function createRoom(name: string, area: { min: Point; max: Point }): ManualOperation[] {
  const roomId = newId('room')
  return [
    { action: 'create', entity_type: 'room', entity: { id: roomId, name, min: area.min, max: area.max } },
    {
      action: 'create',
      entity_type: 'annotation',
      entity: {
        id: `label_${roomId.slice(5)}`,
        position: [tenth((area.min[0] + area.max[0]) / 2), tenth((area.min[1] + area.max[1]) / 2)],
        text: name,
      },
    },
  ]
}

/** Host an opening on the wall under the point, centred on it and kept within the wall run. */
export function openingAt(
  drawing: Drawing,
  point: Point,
  widthMm: number,
  toleranceMm: number,
): { wall: Wall; offset_mm: number; width_mm: number } {
  let best: { wall: Wall; distance: number } | null = null
  for (const wall of drawing.walls) {
    const body = wallBody(wall)
    if (!contains(body, point, toleranceMm)) continue
    const horizontal = wall.start[1] === wall.end[1]
    const distance = Math.abs(horizontal ? point[1] - wall.start[1] : point[0] - wall.start[0])
    if (!best || distance < best.distance) best = { wall, distance }
  }
  if (!best) throw new Error('Click on a wall to place the opening.')
  const { wall } = best
  const length = Math.hypot(wall.end[0] - wall.start[0], wall.end[1] - wall.start[1])
  if (length < widthMm) throw new Error(`That wall is ${Math.round(length)} mm long — too short for a ${widthMm} mm opening.`)
  const ux = (wall.end[0] - wall.start[0]) / length
  const uy = (wall.end[1] - wall.start[1]) / length
  const along = (point[0] - wall.start[0]) * ux + (point[1] - wall.start[1]) * uy
  const offset = Math.round(Math.min(length - widthMm, Math.max(0, along - widthMm / 2)) / SNAP_GRID_MM) * SNAP_GRID_MM
  return { wall, offset_mm: Math.min(offset, tenth(length - widthMm)), width_mm: widthMm }
}

export function openingOutline(
  opening: { wall: Wall; offset_mm: number; width_mm: number },
  selection: SelectionMap,
): SvgPoint[] {
  const { wall } = opening
  const length = Math.hypot(wall.end[0] - wall.start[0], wall.end[1] - wall.start[1])
  const ux = (wall.end[0] - wall.start[0]) / length
  const uy = (wall.end[1] - wall.start[1]) / length
  const half = wall.thickness_mm / 2 + 40
  const at = (along: number, side: number): Point =>
    [wall.start[0] + ux * along - uy * side, wall.start[1] + uy * along + ux * side]
  const a = opening.offset_mm
  const b = opening.offset_mm + opening.width_mm
  return [at(a, -half), at(b, -half), at(b, half), at(a, half)].map((p) => modelToSvg(p, selection))
}

export function createOpening(
  kind: 'door' | 'window',
  opening: { wall: Wall; offset_mm: number; width_mm: number },
): ManualOperation {
  const entity = { id: newId(kind), wall_id: opening.wall.id, offset_mm: opening.offset_mm, width_mm: opening.width_mm }
  return kind === 'door'
    ? { action: 'create', entity_type: 'door', entity: { ...entity, swing: 'left_in' } }
    : { action: 'create', entity_type: 'window', entity }
}

export function createNote(text: string, position: Point): ManualOperation {
  return {
    action: 'create',
    entity_type: 'annotation',
    entity: { id: newId('note'), position: [tenth(position[0]), tenth(position[1])], text },
  }
}

export type ResizableKind = 'custom_fixture' | 'room' | 'door' | 'window' | 'wall' | 'dimension'
export interface ResizeHandle { id: string; at: Point }
export interface ResizeResult {
  operations: ManualOperation[]
  outline: Point[]
  readout: string
  /** Set when the plan footprint itself was resized; it is saved as a plan-rules change. */
  boundary?: { width_mm: number; height_mm: number }
}

/** The sheet boundary as a resize target; the origin stays fixed so only the east/north edges move. */
export const FOOTPRINT = { kind: 'footprint', id: 'footprint', label: 'plan footprint' } as const
export const MIN_FOOTPRINT_MM = 1000

/** The smallest footprint that still contains every wall body (walls are axis-aligned). */
export function footprintFloor(drawing: Drawing): { width_mm: number; height_mm: number } {
  let width = MIN_FOOTPRINT_MM
  let height = MIN_FOOTPRINT_MM
  for (const wall of drawing.walls) {
    const half = wall.thickness_mm / 2
    width = Math.max(width, wall.start[0] + half, wall.end[0] + half)
    height = Math.max(height, wall.start[1] + half, wall.end[1] + half)
  }
  return { width_mm: Math.ceil(width), height_mm: Math.ceil(height) }
}

export const MIN_ROOM_MM = 300
export const MIN_OPENING_MM = 300
export const MIN_SEGMENT_MM = 100

const RESIZABLE = new Set<string>(['custom_fixture', 'room', 'door', 'window', 'wall', 'dimension'])
export const isResizable = (kind: string): kind is ResizableKind => RESIZABLE.has(kind)

const sizeText = (w: number, d: number) => `${formatMillimetres(tenth(w)).replace(' mm', '')} × ${formatMillimetres(tenth(d))}`
const snapValue = (value: number, snap: boolean) => snap ? Math.round(value / SNAP_GRID_MM) * SNAP_GRID_MM : tenth(value)

function rectHandles({ x0, y0, x1, y1 }: Rect): ResizeHandle[] {
  const xm = (x0 + x1) / 2
  const ym = (y0 + y1) / 2
  return [
    { id: 'x0y0', at: [x0, y0] }, { id: 'y0', at: [xm, y0] }, { id: 'x1y0', at: [x1, y0] }, { id: 'x1', at: [x1, ym] },
    { id: 'x1y1', at: [x1, y1] }, { id: 'y1', at: [xm, y1] }, { id: 'x0y1', at: [x0, y1] }, { id: 'x0', at: [x0, ym] },
  ]
}

const rectCorners = ({ x0, y0, x1, y1 }: Rect): Point[] => [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]

/** Move the edges named by the handle id to the point, keeping the opposite edges fixed. */
function dragRect(rect: Rect, handle: string, [px, py]: Point, minimum: number, snap: boolean): Rect {
  const next = { ...rect }
  if (handle.includes('x0')) next.x0 = Math.min(snapValue(px, snap), rect.x1 - minimum)
  if (handle.includes('x1')) next.x1 = Math.max(snapValue(px, snap), rect.x0 + minimum)
  if (handle.includes('y0')) next.y0 = Math.min(snapValue(py, snap), rect.y1 - minimum)
  if (handle.includes('y1')) next.y1 = Math.max(snapValue(py, snap), rect.y0 + minimum)
  return { x0: tenth(next.x0), y0: tenth(next.y0), x1: tenth(next.x1), y1: tenth(next.y1) }
}

function fixtureRect(fixture: CustomFixture): Rect {
  const turned = fixture.rotation_deg === 90 || fixture.rotation_deg === 270
  const w = turned ? fixture.depth_mm : fixture.width_mm
  const d = turned ? fixture.width_mm : fixture.depth_mm
  const [x, y] = fixture.position
  return { x0: x - w / 2, y0: y - d / 2, x1: x + w / 2, y1: y + d / 2 }
}

function circlePoints([x, y]: Point, radius: number): Point[] {
  return Array.from({ length: CIRCLE_SEGMENTS }, (_, index) => {
    const angle = (index / CIRCLE_SEGMENTS) * Math.PI * 2
    return [x + radius * Math.cos(angle), y + radius * Math.sin(angle)] as Point
  })
}

function wallFrame(wall: Wall) {
  const length = Math.hypot(wall.end[0] - wall.start[0], wall.end[1] - wall.start[1])
  if (!length) throw new Error('The host wall has no length.')
  const ux = (wall.end[0] - wall.start[0]) / length
  const uy = (wall.end[1] - wall.start[1]) / length
  const along = ([x, y]: Point) => (x - wall.start[0]) * ux + (y - wall.start[1]) * uy
  const at = (distance: number, side = 0): Point =>
    [wall.start[0] + ux * distance - uy * side, wall.start[1] + uy * distance + ux * side]
  return { length, along, at }
}

function segmentOutline(start: Point, end: Point, halfWidth: number): Point[] {
  const length = Math.hypot(end[0] - start[0], end[1] - start[1]) || 1
  const nx = -(end[1] - start[1]) / length * halfWidth
  const ny = (end[0] - start[0]) / length * halfWidth
  return [[start[0] + nx, start[1] + ny], [end[0] + nx, end[1] + ny], [end[0] - nx, end[1] - ny], [start[0] - nx, start[1] - ny]]
}

function findOpening(drawing: Drawing, kind: 'door' | 'window', id: string) {
  const opening = kind === 'door' ? drawing.doors.find((item) => item.id === id) : drawing.windows.find((item) => item.id === id)
  const wall = drawing.walls.find((item) => item.id === opening?.wall_id)
  if (!opening || !wall) throw new Error('The opening or its host wall is no longer available.')
  return { opening, wall }
}

function find<T extends { id: string }>(items: T[], id: string, what: string): T {
  const item = items.find((candidate) => candidate.id === id)
  if (!item) throw new Error(`The selected ${what} is no longer available.`)
  return item
}

/** Drag handles for the selected entity, in model coordinates. Catalog blocks keep their catalog size. */
export function resizeHandles(drawing: Drawing, selected: { kind: string; id: string }): ResizeHandle[] {
  if (selected.kind === FOOTPRINT.kind) {
    const { width_mm: w, height_mm: h } = drawing.boundary
    return [{ id: 'x1', at: [w, h / 2] }, { id: 'x1y1', at: [w, h] }, { id: 'y1', at: [w / 2, h] }]
  }
  if (!isResizable(selected.kind)) return []
  switch (selected.kind) {
    case 'custom_fixture': {
      const fixture = find(drawing.custom_fixtures, selected.id, 'fixture')
      if (fixture.shape === 'circle') {
        const [x, y] = fixture.position
        const r = fixture.width_mm / 2
        return [{ id: 'r', at: [x + r, y] }, { id: 'r', at: [x, y + r] }, { id: 'r', at: [x - r, y] }, { id: 'r', at: [x, y - r] }]
      }
      return rectHandles(fixtureRect(fixture))
    }
    case 'room': {
      const room = find(drawing.rooms, selected.id, 'room')
      if (room.outline) return []
      return rectHandles({ x0: room.min[0], y0: room.min[1], x1: room.max[0], y1: room.max[1] })
    }
    case 'door':
    case 'window': {
      const { opening, wall } = findOpening(drawing, selected.kind, selected.id)
      const { at } = wallFrame(wall)
      return [{ id: 'start', at: at(opening.offset_mm) }, { id: 'end', at: at(opening.offset_mm + opening.width_mm) }]
    }
    case 'wall': {
      const wall = find(drawing.walls, selected.id, 'wall')
      return [{ id: 'start', at: wall.start }, { id: 'end', at: wall.end }]
    }
    case 'dimension': {
      const dimension = find(drawing.dimensions, selected.id, 'dimension')
      return [{ id: 'start', at: dimension.start }, { id: 'end', at: dimension.end }]
    }
  }
}

/**
 * Resize the selected entity by dragging one of its handles to `point`.
 * Opposite edges/ends stay fixed; values snap to the 10 mm grid unless `snap` is false.
 */
export function resizeEntity(
  drawing: Drawing,
  selected: { kind: string; id: string },
  handle: string,
  point: Point,
  snap = true,
): ResizeResult | null {
  if (!Number.isFinite(point[0]) || !Number.isFinite(point[1])) throw new Error('The resize position is invalid.')
  if (selected.kind === FOOTPRINT.kind) {
    const { width_mm: w, height_mm: h } = drawing.boundary
    const floor = footprintFloor(drawing)
    const rect = dragRect({ x0: 0, y0: 0, x1: w, y1: h }, handle, point, MIN_FOOTPRINT_MM, snap)
    // Stop at the outer wall faces rather than offering a size the server will reject.
    rect.x1 = Math.max(rect.x1, Math.min(floor.width_mm, w))
    rect.y1 = Math.max(rect.y1, Math.min(floor.height_mm, h))
    if (rect.x1 === w && rect.y1 === h) return null
    return {
      operations: [],
      outline: rectCorners(rect),
      readout: `Footprint ${sizeText(rect.x1, rect.y1)}`,
      boundary: { width_mm: rect.x1, height_mm: rect.y1 },
    }
  }
  if (!isResizable(selected.kind)) throw new Error('This item has a fixed size.')

  if (selected.kind === 'custom_fixture') {
    const fixture = find(drawing.custom_fixtures, selected.id, 'fixture')
    if (fixture.shape === 'circle') {
      const radius = Math.hypot(point[0] - fixture.position[0], point[1] - fixture.position[1])
      const diameter = Math.max(MIN_FIXTURE_MM, snapValue(radius * 2, snap))
      if (diameter === fixture.width_mm) return null
      return {
        operations: [{ action: 'update', entity_type: 'custom_fixture', entity: { ...fixture, width_mm: diameter, depth_mm: diameter } }],
        outline: circlePoints(fixture.position, diameter / 2),
        readout: `Ø ${formatMillimetres(diameter)}`,
      }
    }
    const rect = dragRect(fixtureRect(fixture), handle, point, MIN_FIXTURE_MM, snap)
    const w = tenth(rect.x1 - rect.x0)
    const d = tenth(rect.y1 - rect.y0)
    const turned = fixture.rotation_deg === 90 || fixture.rotation_deg === 270
    const entity: CustomFixture = {
      ...fixture,
      position: [tenth((rect.x0 + rect.x1) / 2), tenth((rect.y0 + rect.y1) / 2)],
      width_mm: turned ? d : w,
      depth_mm: turned ? w : d,
    }
    if (entity.width_mm === fixture.width_mm && entity.depth_mm === fixture.depth_mm &&
        entity.position[0] === fixture.position[0] && entity.position[1] === fixture.position[1]) return null
    const room = roomAt(drawing, entity.position)
    if (room) entity.room_id = room
    else delete entity.room_id
    return {
      operations: [{ action: 'update', entity_type: 'custom_fixture', entity }],
      outline: rectCorners(rect),
      readout: sizeText(w, d),
    }
  }

  if (selected.kind === 'room') {
    const room = find(drawing.rooms, selected.id, 'room')
    const before: Rect = { x0: room.min[0], y0: room.min[1], x1: room.max[0], y1: room.max[1] }
    const rect = dragRect(before, handle, point, MIN_ROOM_MM, snap)
    if (rect.x0 === before.x0 && rect.y0 === before.y0 && rect.x1 === before.x1 && rect.y1 === before.y1) return null
    const operations: ManualOperation[] = [{
      action: 'update', entity_type: 'room', entity: { ...room, min: [rect.x0, rect.y0], max: [rect.x1, rect.y1] },
    }]
    // Keep the room's name label centred: the label created with the room, or a note at its old centre.
    const oldCentre: Point = [(before.x0 + before.x1) / 2, (before.y0 + before.y1) / 2]
    const label = drawing.annotations.find((note) => note.id === `label_${room.id.slice(5)}`) ??
      drawing.annotations.find((note) =>
        Math.abs(note.position[0] - oldCentre[0]) < 1 && Math.abs(note.position[1] - oldCentre[1]) < 1)
    if (label) {
      operations.push({
        action: 'update',
        entity_type: 'annotation',
        entity: { ...label, position: [tenth((rect.x0 + rect.x1) / 2), tenth((rect.y0 + rect.y1) / 2)] },
      })
    }
    return { operations, outline: rectCorners(rect), readout: sizeText(rect.x1 - rect.x0, rect.y1 - rect.y0) }
  }

  if (selected.kind === 'door' || selected.kind === 'window') {
    const { opening, wall } = findOpening(drawing, selected.kind, selected.id)
    const { length, along, at } = wallFrame(wall)
    const position = Math.min(length, Math.max(0, snapValue(along(point), snap)))
    const end = opening.offset_mm + opening.width_mm
    const offset = handle === 'start' ? Math.min(position, end - MIN_OPENING_MM) : opening.offset_mm
    const width = tenth(handle === 'start' ? end - offset : Math.max(position, offset + MIN_OPENING_MM) - offset)
    if (offset < 0 || offset + width > length + 0.05) throw new Error('The opening must remain within its host wall.')
    if (offset === opening.offset_mm && width === opening.width_mm) return null
    const entity = { ...opening, offset_mm: tenth(offset), width_mm: width }
    const half = wall.thickness_mm / 2 + 40
    return {
      operations: [selected.kind === 'door'
        ? { action: 'update', entity_type: 'door', entity: entity as Door }
        : { action: 'update', entity_type: 'window', entity }],
      outline: [at(offset, -half), at(offset + width, -half), at(offset + width, half), at(offset, half)],
      readout: formatMillimetres(width),
    }
  }

  if (selected.kind === 'wall') {
    const wall = find(drawing.walls, selected.id, 'wall')
    const horizontal = wall.start[1] === wall.end[1]
    const vertical = wall.start[0] === wall.end[0]
    const fixed = handle === 'start' ? wall.end : wall.start
    const moving = handle === 'start' ? wall.start : wall.end
    // Keep the wall on its axis; diagonal walls only stretch along their own direction.
    const dragged: Point = horizontal ? [snapValue(point[0], snap), moving[1]]
      : vertical ? [moving[0], snapValue(point[1], snap)]
        : (() => {
          const { along, at } = wallFrame(wall)
          return at(snapValue(along(point), snap))
        })()
    const length = Math.hypot(dragged[0] - fixed[0], dragged[1] - fixed[1])
    const sameDirection = (dragged[0] - fixed[0]) * (moving[0] - fixed[0]) + (dragged[1] - fixed[1]) * (moving[1] - fixed[1]) > 0
    if (length < MIN_SEGMENT_MM || !sameDirection) throw new Error(`A wall must stay at least ${MIN_SEGMENT_MM} mm long.`)
    const next: Wall = handle === 'start'
      ? { ...wall, start: [tenth(dragged[0]), tenth(dragged[1])] }
      : { ...wall, end: [tenth(dragged[0]), tenth(dragged[1])] }
    if (next.start[0] === wall.start[0] && next.start[1] === wall.start[1] &&
        next.end[0] === wall.end[0] && next.end[1] === wall.end[1]) return null
    const operations: ManualOperation[] = [{ action: 'update', entity_type: 'wall', entity: next }]
    // Openings are measured from the wall start; keep them where they are on the plan.
    const shift = handle === 'start' ? wallFrame(wall).along(next.start) : 0
    const newLength = Math.hypot(next.end[0] - next.start[0], next.end[1] - next.start[1])
    for (const [kind, list] of [['door', drawing.doors], ['window', drawing.windows]] as const) {
      for (const opening of list) {
        if (opening.wall_id !== wall.id) continue
        const offset = tenth(opening.offset_mm - shift)
        if (offset < 0 || offset + opening.width_mm > newLength + 0.05) {
          throw new Error(`The wall would cut through a ${kind}. Move or remove it first.`)
        }
        if (shift) {
          operations.push(kind === 'door'
            ? { action: 'update', entity_type: 'door', entity: { ...(opening as Door), offset_mm: offset } }
            : { action: 'update', entity_type: 'window', entity: { ...opening, offset_mm: offset } })
        }
      }
    }
    return {
      operations,
      outline: segmentOutline(next.start, next.end, wall.thickness_mm / 2),
      readout: formatMillimetres(tenth(newLength)),
    }
  }

  const dimension = find(drawing.dimensions, selected.id, 'dimension')
  const fixed = handle === 'start' ? dimension.end : dimension.start
  const moving = handle === 'start' ? dimension.start : dimension.end
  const axis = dimension.start[1] === dimension.end[1] ? 'x' : dimension.start[0] === dimension.end[0] ? 'y' : null
  const dragged: Point = axis === 'x' ? [snapValue(point[0], snap), moving[1]]
    : axis === 'y' ? [moving[0], snapValue(point[1], snap)]
      : [snapValue(point[0], snap), snapValue(point[1], snap)]
  const length = Math.hypot(dragged[0] - fixed[0], dragged[1] - fixed[1])
  if (length < MIN_SEGMENT_MM) throw new Error(`A dimension must be at least ${MIN_SEGMENT_MM} mm long.`)
  const entity = handle === 'start' ? { ...dimension, start: dragged } : { ...dimension, end: dragged }
  if (entity.start[0] === dimension.start[0] && entity.start[1] === dimension.start[1] &&
      entity.end[0] === dimension.end[0] && entity.end[1] === dimension.end[1]) return null
  return {
    operations: [{ action: 'update', entity_type: 'dimension', entity }],
    outline: [entity.start, entity.end],
    readout: formatMillimetres(tenth(length)),
  }
}
