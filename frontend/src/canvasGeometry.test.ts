import { describe, expect, it } from 'vitest'
import type { CatalogBlock, Drawing, SelectableEntity, SelectionMap } from './api/types'
import {
  blockOutline,
  clientToModel,
  axisLock,
  createBlock,
  createCustomFixture,
  copyFixtureOperations,
  createOpening,
  createRoom,
  createWall,
  splitArea,
  splitFromClick,
  customFixtureOutline,
  displacedOutline,
  FOOTPRINT,
  footprintFloor,
  fixtureFromDrag,
  MIN_FOOTPRINT_MM,
  millimetresPerPixel,
  moveEntity,
  openingAt,
  resizeEntity,
  resizeHandles,
  roomFromClick,
  shellDrawing,
  snapPoint,
  snapToWallAxis,
  straighten,
} from './canvasGeometry'

const selection: SelectionMap = {
  revision_id: 'revision',
  view_box: [1000, 500],
  model_to_svg: [0.1, 0, 0, -0.1, 100, 450],
  entities: [],
}

const drawing: Drawing = {
  schema_version: '1.0',
  units: 'mm',
  boundary: { width_mm: 4000, height_mm: 2000 },
  walls: [{ id: 'wall_reversed', start: [4000, 0], end: [0, 0], thickness_mm: 100 }],
  rooms: [
    { id: 'room_a', name: 'A', min: [0, 0], max: [2000, 2000] },
    { id: 'room_b', name: 'B', min: [2000, 0], max: [4000, 2000] },
  ],
  doors: [{ id: 'door', wall_id: 'wall_reversed', offset_mm: 500, width_mm: 800, swing: 'left_in' }],
  windows: [{ id: 'window', wall_id: 'wall_reversed', offset_mm: 2000, width_mm: 600 }],
  blocks: [{ id: 'fixture', block_id: 'sink', position: [1500, 1000], rotation_deg: 90, room_id: 'room_a' }],
  custom_fixtures: [],
  annotations: [],
  dimensions: [],
}

const fixture: SelectableEntity = { id: 'fixture', kind: 'block', label: 'sink', outline: [[1, 2], [3, 4]] }
const door: SelectableEntity = { id: 'door', kind: 'door', label: 'door', outline: [] }
const window: SelectableEntity = { id: 'window', kind: 'window', label: 'window', outline: [] }
const customFixture: SelectableEntity = { id: 'custom', kind: 'custom_fixture', label: 'Counter', outline: [] }
const sink: CatalogBlock = {
  id: 'sink', category: 'equipment', width_mm: 600, height_mm: 400, seat_count: 0, description: 'Sink',
}

describe('canvas geometry', () => {
  it('inverts the preview transform with zoom, scrolling and letterboxing', () => {
    const bounds = { left: 20, top: -80, width: 1600, height: 1000 }
    const position = clientToModel([500, 580], bounds, selection)
    expect(position?.[0]).toBeCloseTo(2000)
    expect(position?.[1]).toBeCloseTo(1000)
    expect(clientToModel([500, -30], bounds, selection)).toBeNull()
    // Captured handle drags keep tracking past the paper edge.
    expect(clientToModel([500, -30], bounds, selection, true)?.[1]).toBeCloseTo(4812.5)
    expect(() => clientToModel([500, 580], bounds, { ...selection, model_to_svg: [0, 0, 0, 0, 0, 0] }))
      .toThrow('coordinates are unavailable')
  })

  it('moves a rotated fixture into the destination room without losing its other properties', () => {
    const result = moveEntity(drawing, fixture, [1000.06, 0])
    expect(result?.operation).toEqual({
      action: 'update',
      entity_type: 'block',
      entity: { ...drawing.blocks[0], position: [2500.1, 1000], room_id: 'room_b' },
    })
    expect(result?.displacement[0]).toBeCloseTo(1000.1)
    expect(result?.displacement[1]).toBe(0)
    expect(displacedOutline(fixture.outline, [1000, 500], selection)).toEqual([[101, -48], [103, -46]])
  })

  it('assigns catalog fixtures to L-shaped rooms only when their anchor is inside the outline', () => {
    const lDrawing: Drawing = {
      ...drawing,
      rooms: [{
        id: 'room_l', name: 'L room', min: [0, 0], max: [4000, 4000],
        outline: [[0, 0], [4000, 0], [4000, 2000], [2000, 2000], [2000, 4000], [0, 4000]],
      }],
    }

    expect(createBlock(sink, [1000, 3000], lDrawing)).toMatchObject({
      entity: { room_id: 'room_l' },
    })
    const outsideRoom = createBlock(sink, [3000, 3000], lDrawing)
    expect(outsideRoom).not.toHaveProperty('entity.room_id')
  })

  it('creates validated fixture copies with room assignments recalculated from destination', () => {
    const operation = { action: 'update', entity_type: 'block', entity: drawing.blocks[0] } as const
    const copies = copyFixtureOperations(operation, drawing, [[1000, 0], [2000, 0]])
    expect(copies).toHaveLength(2)
    expect(copies.map((copy) => copy.action === 'create' && copy.entity_type === 'block' ? copy.entity.position : null))
      .toEqual([[2500, 1000], [3500, 1000]])
    expect(copies.map((copy) => copy.action === 'create' && copy.entity_type === 'block' ? copy.entity.room_id : null))
      .toEqual(['room_b', 'room_b'])
    expect(new Set(copies.map((copy) => copy.action === 'create' ? copy.entity.id : '')).size).toBe(2)
  })

  it('copies custom fixtures while keeping their shape and reassigning the destination room', () => {
    const operation = {
      action: 'update',
      entity_type: 'custom_fixture',
      entity: {
        id: 'counter', name: 'Counter', category: 'equipment' as const,
        width_mm: 1000, depth_mm: 500, position: [500, 500] as [number, number],
        rotation_deg: 0 as const, shape: 'rectangle' as const, room_id: 'room_a',
      },
    } as const
    const [copy] = copyFixtureOperations(operation, drawing, [[2500, 0]])
    expect(copy).toMatchObject({
      action: 'create',
      entity_type: 'custom_fixture',
      entity: { name: 'Counter', shape: 'rectangle', position: [3000, 500], room_id: 'room_b' },
    })
  })

  it('constrains doors and windows to their host wall, including reversed walls', () => {
    expect(moveEntity(drawing, door, [-400, 900])).toMatchObject({
      operation: { entity_type: 'door', entity: { offset_mm: 900, swing: 'left_in' } },
      displacement: [-400, 0],
    })
    expect(moveEntity(drawing, window, [200, -500])).toMatchObject({
      operation: { entity_type: 'window', entity: { offset_mm: 1800 } },
      displacement: [200, -0],
    })
    expect(moveEntity(drawing, door, [0, 200])).toBeNull()
    expect(() => moveEntity(drawing, door, [-4000, 0])).toThrow('within its host wall')
  })

  it('creates catalog fixtures with rounded coordinates and room assignment only where applicable', () => {
    const inside = createBlock(sink, [2500.04, 1000.06], drawing)
    if (inside.action !== 'create' || inside.entity_type !== 'block') throw new Error('Expected a block create operation.')
    expect(inside).toMatchObject({
      action: 'create',
      entity_type: 'block',
      entity: { block_id: 'sink', position: [2500, 1000.1], rotation_deg: 0, room_id: 'room_b' },
    })
    expect(inside.entity.id).toMatch(/^fixture_[a-f0-9]{32}$/)
    const outside = createBlock(sink, [-100, -100], drawing)
    if (outside.action !== 'create' || outside.entity_type !== 'block') throw new Error('Expected a block create operation.')
    expect(outside.entity).not.toHaveProperty('room_id')
    expect(blockOutline(sink, [1000, 1000], selection)).toEqual([
      [170, 370], [230, 370], [230, 330], [170, 330],
    ])
  })

  it('creates and moves custom rectangular fixtures with room assignment and quarter-turn footprints', () => {
    const draft = {
      name: 'Prep table',
      category: 'furniture' as const,
      width_mm: 1000,
      depth_mm: 600,
      rotation_deg: 90 as const,
    }
    const created = createCustomFixture(draft, [1000.04, 1000.06], drawing)
    expect(created).toMatchObject({
      action: 'create',
      entity_type: 'custom_fixture',
      entity: { name: 'Prep table', position: [1000, 1000.1], room_id: 'room_a' },
    })
    expect(customFixtureOutline(draft, [1000, 1000], selection)).toEqual([
      [170, 400], [230, 400], [230, 300], [170, 300],
    ])

    const fixtureDrawing: Drawing = {
      ...drawing,
      custom_fixtures: [{
        id: 'custom',
        ...draft,
        position: [1500, 1000],
        room_id: 'room_a',
      }],
    }
    expect(moveEntity(fixtureDrawing, customFixture, [1000, 0])).toMatchObject({
      operation: {
        action: 'update',
        entity_type: 'custom_fixture',
        entity: { position: [2500, 1000], room_id: 'room_b', width_mm: 1000, depth_mm: 600 },
      },
      displacement: [1000, 0],
    })
  })
})

describe('sketch snapping', () => {
  it('snaps to nearby drawing features, including door edges on a wall, else to the 10 mm grid', () => {
    // The door spans offsets 500–1300 along a wall running from x=4000 towards x=0.
    expect(snapPoint(drawing, [3480, 30], 50)).toEqual({ point: [3500, 0], feature: true })
    expect(snapPoint(drawing, [1990, 1960], 50)).toEqual({ point: [2000, 2000], feature: true })
    expect(snapPoint(drawing, [1234.4, 987.6], 50)).toEqual({ point: [1230, 990], feature: false })
  })

  it('straightens nearly orthogonal segments only within tolerance', () => {
    expect(straighten([0, 0], [1000, 30], 40)).toEqual([1000, 0])
    expect(straighten([0, 0], [-25, 900], 40)).toEqual([0, 900])
    expect(straighten([0, 0], [1000, 300], 40)).toEqual([1000, 300])
  })

  it('converts screen pixels to millimetres from the rendered canvas size', () => {
    const bounds = { left: 0, top: 0, width: 500, height: 250 }
    expect(millimetresPerPixel(bounds, selection)).toBeCloseTo(20)
  })

  it('turns a drag into a centred rectangle or a centre-out circle', () => {
    expect(fixtureFromDrag('rectangle', [1000, 2000], [200, 1400])).toEqual({
      shape: 'rectangle', position: [600, 1700], width_mm: 800, depth_mm: 600,
    })
    expect(fixtureFromDrag('circle', [500, 500], [800, 900])).toEqual({
      shape: 'circle', position: [500, 500], width_mm: 1000, depth_mm: 1000,
    })
    expect(() => fixtureFromDrag('rectangle', [0, 0], [400, 20])).toThrow(/at least/)
    expect(() => fixtureFromDrag('circle', [0, 0], [10, 0])).toThrow(/at least/)
  })

  it('outlines a round fixture as a polygon on its circle', () => {
    const outline = customFixtureOutline(
      { name: 'Round', category: 'furniture', width_mm: 1000, depth_mm: 1000, rotation_deg: 0, shape: 'circle' },
      [1000, 1000],
      selection,
    )
    expect(outline.length).toBeGreaterThan(16)
    for (const [x, y] of outline) expect(Math.hypot(x - 200, y - 350)).toBeCloseTo(50)
  })
})

describe('building from a blank shell', () => {
  const shell = () => shellDrawing(12000, 9000).drawing
  const withPartition = () => {
    const drawing = shell()
    drawing.walls.push({ id: 'wall_p', start: [6000, 100], end: [6000, 8900], thickness_mm: 150 })
    return drawing
  }

  it('creates four closed exterior walls inside the requested outline', () => {
    const { drawing, requirements } = shellDrawing(12000, 9000)
    expect(drawing.boundary).toEqual({ width_mm: 12000, height_mm: 9000 })
    expect(drawing.walls.map((wall) => [wall.start, wall.end])).toEqual([
      [[100, 100], [11900, 100]],
      [[11900, 100], [11900, 8900]],
      [[11900, 8900], [100, 8900]],
      [[100, 8900], [100, 100]],
    ])
    expect(requirements).toMatchObject({ width_mm: 12000, height_mm: 9000, required_room_names: [] })
    expect(() => shellDrawing(500, 9000)).toThrow(/at least 0.9 m/)
  })

  it('locks walls to an axis and joins them to existing wall centrelines', () => {
    expect(axisLock([0, 0], [3000, 400])).toEqual([3000, 0])
    expect(axisLock([0, 0], [400, -3000])).toEqual([0, -3000])
    expect(snapToWallAxis(shell(), [6000, 260], 200)).toEqual([6000, 100])
    expect(snapToWallAxis(shell(), [6000, 4500], 200)).toBeNull()
    expect(createWall([6000, 100], [6200, 8900])).toMatchObject({
      entity_type: 'wall',
      entity: { start: [6000, 100], end: [6000, 8900], thickness_mm: 150 },
    })
    expect(() => createWall([0, 0], [40, 0])).toThrow(/at least 100 mm/)
  })

  it('fills the clicked space up to the nearest wall faces', () => {
    const drawing = withPartition()
    expect(roomFromClick(drawing, [3000, 4500])).toEqual({ min: [200, 200], max: [5925, 8800] })
    expect(roomFromClick(drawing, [9000, 4500])).toEqual({ min: [6075, 200], max: [11800, 8800] })
    expect(() => roomFromClick(drawing, [6000, 4500])).toThrow(/not on a wall/)
    drawing.rooms.push({ id: 'room_a', name: 'Dining', min: [200, 200], max: [5925, 8800] })
    expect(() => roomFromClick(drawing, [3000, 4500])).toThrow(/already a room/)
  })

  it('stops a room at a wall stub that only partly crosses the space', () => {
    const drawing = shell()
    drawing.walls.push({ id: 'wall_stub', start: [100, 5000], end: [4000, 5000], thickness_mm: 150 })
    const area = roomFromClick(drawing, [2000, 2000])
    expect(area.max[1]).toBe(4925)
  })

  it('labels a new room in the same batch', () => {
    const [room, label] = createRoom('Kitchen', { min: [200, 200], max: [5925, 8800] })
    expect(room).toMatchObject({ action: 'create', entity_type: 'room', entity: { name: 'Kitchen' } })
    expect(label).toMatchObject({ entity_type: 'annotation', entity: { text: 'Kitchen', position: [3062.5, 4500] } })
  })

  it('centres a door on the clicked wall and keeps it within the run', () => {
    const drawing = shell()
    const door = openingAt(drawing, [3000, 140], 900, 50)
    expect(door).toMatchObject({ wall: { id: 'wall_s' }, offset_mm: 2450, width_mm: 900 })
    expect(openingAt(drawing, [11800, 150], 900, 50).offset_mm).toBe(10900)
    expect(createOpening('door', door)).toMatchObject({
      entity_type: 'door',
      entity: { wall_id: 'wall_s', offset_mm: 2450, width_mm: 900, swing: 'left_in' },
    })
    expect(() => openingAt(drawing, [6000, 4500], 900, 50)).toThrow(/Click on a wall/)
  })
})

describe('resize handles', () => {
  const plan = (): Drawing => {
    const drawing = shellDrawing(12000, 9000).drawing
    drawing.rooms.push({ id: 'room_a', name: 'Dining', min: [200, 200], max: [5900, 8800] })
    drawing.annotations.push({ id: 'label_a', position: [3050, 4500], text: 'Dining' })
    drawing.walls.push({ id: 'wall_p', start: [6000, 100], end: [6000, 8900], thickness_mm: 150 })
    drawing.doors.push({ id: 'door_a', wall_id: 'wall_s', offset_mm: 2000, width_mm: 900, swing: 'left_in' })
    drawing.custom_fixtures.push(
      { id: 'cf_box', name: 'Prep', category: 'equipment', width_mm: 1200, depth_mm: 600, position: [3000, 3000], rotation_deg: 90 },
      { id: 'cf_round', name: 'Table', category: 'furniture', width_mm: 900, depth_mm: 900, position: [4000, 6000], rotation_deg: 0, shape: 'circle' },
    )
    return drawing
  }

  it('drags one edge of a rotated box, keeping the opposite edge fixed', () => {
    const drawing = plan()
    expect(resizeHandles(drawing, { kind: 'custom_fixture', id: 'cf_box' })).toHaveLength(8)
    // Rotated 90°: the 600 mm depth runs along X (2700..3300); drag the right edge to 3504 → snaps to 3500.
    const result = resizeEntity(drawing, { kind: 'custom_fixture', id: 'cf_box' }, 'x1', [3504, 0])!
    expect(result.operations[0]).toMatchObject({
      entity_type: 'custom_fixture', entity: { position: [3100, 3000], width_mm: 1200, depth_mm: 800 },
    })
    expect(result.readout).toBe('800 × 1200 mm')
    // Edges never cross: dragging past the opposite side stops at the minimum size.
    expect(resizeEntity(drawing, { kind: 'custom_fixture', id: 'cf_box' }, 'x1', [0, 0])!.operations[0])
      .toMatchObject({ entity: { depth_mm: 50 } })
  })

  it('sizes a round fixture from its centre', () => {
    const result = resizeEntity(plan(), { kind: 'custom_fixture', id: 'cf_round' }, 'r', [4598, 6000])!
    expect(result.operations[0]).toMatchObject({ entity: { position: [4000, 6000], width_mm: 1200, depth_mm: 1200 } })
    expect(result.readout).toBe('Ø 1200 mm')
  })

  it('resizes a room and recentres its name label', () => {
    const result = resizeEntity(plan(), { kind: 'room', id: 'room_a' }, 'x1y1', [5000, 6000])!
    expect(result.operations).toEqual([
      { action: 'update', entity_type: 'room', entity: { id: 'room_a', name: 'Dining', min: [200, 200], max: [5000, 6000] } },
      { action: 'update', entity_type: 'annotation', entity: { id: 'label_a', position: [2600, 3100], text: 'Dining' } },
    ])
  })

  it('widens a door from either end and keeps it on its wall', () => {
    const drawing = plan()
    expect(resizeEntity(drawing, { kind: 'door', id: 'door_a' }, 'end', [3100, 120])!.operations[0])
      .toMatchObject({ entity: { offset_mm: 2000, width_mm: 1000 } })
    // wall_s starts at x = 100, so dragging the start to x = 2000 gives offset 1900.
    expect(resizeEntity(drawing, { kind: 'door', id: 'door_a' }, 'start', [2000, 90])!.operations[0])
      .toMatchObject({ entity: { offset_mm: 1900, width_mm: 1000 } })
    expect(resizeEntity(drawing, { kind: 'door', id: 'door_a' }, 'end', [99999, 100])!.operations[0])
      .toMatchObject({ entity: { offset_mm: 2000, width_mm: 9800 } })
  })

  it('stretches a wall along its axis and keeps hosted openings in place when the start moves', () => {
    const drawing = plan()
    const shortened = resizeEntity(drawing, { kind: 'wall', id: 'wall_p' }, 'end', [6300, 6004])!
    expect(shortened.operations).toEqual([
      { action: 'update', entity_type: 'wall', entity: { id: 'wall_p', start: [6000, 100], end: [6000, 6000], thickness_mm: 150 } },
    ])
    const moved = resizeEntity(drawing, { kind: 'wall', id: 'wall_s' }, 'start', [600, 500])!
    expect(moved.operations).toEqual([
      { action: 'update', entity_type: 'wall', entity: { id: 'wall_s', start: [600, 100], end: [11900, 100], thickness_mm: 200 } },
      { action: 'update', entity_type: 'door', entity: { id: 'door_a', wall_id: 'wall_s', offset_mm: 1500, width_mm: 900, swing: 'left_in' } },
    ])
    expect(() => resizeEntity(drawing, { kind: 'wall', id: 'wall_s' }, 'start', [2500, 100])).toThrow(/cut through a door/)
  })

  it('grows the plan footprint from its east and north edges only', () => {
    const drawing = plan()
    expect(resizeHandles(drawing, FOOTPRINT).map((handle) => handle.id)).toEqual(['x1', 'x1y1', 'y1'])
    const result = resizeEntity(drawing, FOOTPRINT, 'x1', [13004, 0])!
    expect(result.operations).toEqual([])
    expect(result.boundary).toEqual({ width_mm: 13000, height_mm: 9000 })
    expect(result.readout).toBe('Footprint 13000 × 9000 mm')
    // The shell walls fill the footprint, so dragging inward stops at their outer faces.
    expect(footprintFloor(drawing)).toEqual({ width_mm: 12000, height_mm: 9000 })
    expect(resizeEntity(drawing, FOOTPRINT, 'y1', [0, -500])).toBeNull()
    expect(resizeEntity({ ...drawing, walls: [] }, FOOTPRINT, 'y1', [0, -500])!.boundary).toEqual({ width_mm: 12000, height_mm: MIN_FOOTPRINT_MM })
    expect(resizeEntity(drawing, FOOTPRINT, 'x1y1', [12000, 9000])).toBeNull()
  })

  it('keeps catalog blocks at their catalog size', () => {
    expect(resizeHandles(plan(), { kind: 'block', id: 'anything' })).toEqual([])
    expect(() => resizeEntity(plan(), { kind: 'block', id: 'anything' }, 'x1', [0, 0])).toThrow(/fixed size/)
  })
})

describe('room splitting', () => {
  const drawing = {
    rooms: [{ id: 'room_kitchen', name: 'KITCHEN', min: [200, 5600], max: [11800, 8800] }],
  } as unknown as Drawing

  it('takes the side nearest the click, as deep as the click, rounded and clamped', () => {
    const east = splitFromClick(drawing, [11030, 7200])!
    expect(east).toMatchObject({ side: 'east', size_mm: 800 })
    expect(splitArea(east)).toEqual({ min: [11000, 5600], max: [11800, 8800] })
    expect(splitFromClick(drawing, [6000, 8780])).toMatchObject({ side: 'north', size_mm: 300 })
    expect(splitArea(splitFromClick(drawing, [6000, 5650])!)).toEqual({ min: [200, 5600], max: [11800, 5900] })
  })

  it('ignores clicks outside every room', () => {
    expect(splitFromClick(drawing, [100, 100])).toBeNull()
  })
})
