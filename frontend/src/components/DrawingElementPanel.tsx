import { useRef, useState, type FormEvent } from 'react'
import { Button, Select, Text, TextField } from '@radix-ui/themes'
import type { CustomFixture, Drawing, ManualOperation } from '../api/types'
import type { CustomFixtureDraft } from '../canvasGeometry'

const ENTITY_KINDS = ['wall', 'room', 'door', 'window', 'custom_fixture', 'annotation'] as const
type EntityKind = typeof ENTITY_KINDS[number]
type Point = [number, number]

interface DrawingElementPanelProps {
  drawing: Drawing
  busy: boolean
  onCreate: (operation: ManualOperation) => void
  onPlaceCustom: (fixture: CustomFixtureDraft) => void
  onClose: () => void
}

const id = (kind: EntityKind) => `${kind}_${crypto.randomUUID().replaceAll('-', '')}`

function value(form: FormData, key: string): string {
  return String(form.get(key) ?? '').trim()
}

function number(form: FormData, key: string): number {
  const raw = value(form, key)
  const parsed = Number(raw)
  if (!raw || !Number.isFinite(parsed)) throw new Error(`Enter a valid ${key.replaceAll('_', ' ')}.`)
  return parsed
}

function point(form: FormData, x: string, y: string): Point {
  return [number(form, x), number(form, y)]
}

function outline(form: FormData): Point[] | undefined {
  const raw = value(form, 'outline')
  if (!raw) return undefined
  const points = raw.split(';').map((pair) => {
    const values = pair.split(',').map((coordinate) => coordinate.trim())
    if (values.length !== 2 || values.some((coordinate) => !coordinate)) {
      throw new Error('Enter outline vertices as X,Y pairs separated by semicolons.')
    }
    const parsed = values.map(Number)
    if (parsed.some((coordinate) => !Number.isFinite(coordinate))) {
      throw new Error('Room outline coordinates must be finite numbers.')
    }
    return parsed as Point
  })
  return points
}

export function DrawingElementPanel({
  drawing,
  busy,
  onCreate,
  onPlaceCustom,
  onClose,
}: DrawingElementPanelProps) {
  const [kind, setKind] = useState<EntityKind>('custom_fixture')
  const [error, setError] = useState<string | null>(null)
  const formRef = useRef<HTMLFormElement>(null)

  function parseKind(value: string): EntityKind {
    switch (value) {
      case 'wall':
      case 'room':
      case 'door':
      case 'window':
      case 'custom_fixture':
      case 'annotation':
        return value
      default:
        return 'custom_fixture'
    }
  }

  function customFixture(form: FormData, position: Point): CustomFixture {
    const category = value(form, 'category')
    const rotation = Number(value(form, 'rotation'))
    if (category !== 'furniture' && category !== 'equipment') throw new Error('Choose a fixture category.')
    if (rotation !== 0 && rotation !== 90 && rotation !== 180 && rotation !== 270) {
      throw new Error('Choose a valid fixture rotation.')
    }
    const fixture: CustomFixture = {
      id: id('custom_fixture'),
      name: value(form, 'name'),
      category,
      width_mm: number(form, 'width_mm'),
      depth_mm: number(form, 'depth_mm'),
      position,
      rotation_deg: rotation,
    }
    if (!fixture.name) throw new Error('Enter a fixture name.')
    const roomId = value(form, 'room_id')
    if (roomId) fixture.room_id = roomId
    return fixture
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setError(null)
    const form = new FormData(event.currentTarget)
    try {
      switch (kind) {
        case 'wall':
          onCreate({
            action: 'create',
            entity_type: 'wall',
            entity: {
              id: id(kind),
              start: point(form, 'start_x', 'start_y'),
              end: point(form, 'end_x', 'end_y'),
              thickness_mm: number(form, 'thickness_mm'),
            },
          })
          break
        case 'room': {
          if (!value(form, 'name')) throw new Error('Enter a room name.')
          const vertices = outline(form)
          const min: Point = vertices
            ? [Math.min(...vertices.map(([x]) => x)), Math.min(...vertices.map(([, y]) => y))]
            : point(form, 'min_x', 'min_y')
          const max: Point = vertices
            ? [Math.max(...vertices.map(([x]) => x)), Math.max(...vertices.map(([, y]) => y))]
            : point(form, 'max_x', 'max_y')
          onCreate({
            action: 'create',
            entity_type: 'room',
            entity: {
              id: id(kind),
              name: value(form, 'name'),
              min,
              max,
              ...(vertices ? { outline: vertices } : {}),
            },
          })
          break
        }
        case 'door':
        case 'window': {
          const wallId = value(form, 'wall_id')
          if (!wallId) throw new Error('Choose a host wall.')
          const opening = {
            id: id(kind),
            wall_id: wallId,
            offset_mm: number(form, 'offset_mm'),
            width_mm: number(form, 'width_mm'),
          }
          if (kind === 'door') {
            const swing = value(form, 'swing')
            if (swing !== 'left_in' && swing !== 'right_in' && swing !== 'left_out' && swing !== 'right_out') {
              throw new Error('Choose a valid door swing.')
            }
            onCreate({
                action: 'create',
                entity_type: 'door',
                entity: { ...opening, swing },
              })
          } else {
            onCreate({ action: 'create', entity_type: 'window', entity: opening })
          }
          break
        }
        case 'custom_fixture': {
          const fixture = customFixture(form, point(form, 'x', 'y'))
          onCreate({ action: 'create', entity_type: 'custom_fixture', entity: fixture })
          break
        }
        case 'annotation': {
          const text = value(form, 'text')
          if (!text) throw new Error('Enter annotation text.')
          onCreate({
            action: 'create',
            entity_type: 'annotation',
            entity: { id: id(kind), position: point(form, 'x', 'y'), text },
          })
        }
      }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'The drawing item could not be created.')
    }
  }

  function startCustomPlacement() {
    setError(null)
    if (!formRef.current) return
    const form = new FormData(formRef.current)
    try {
      const fixture = customFixture(form, [0, 0])
      onPlaceCustom({
        name: fixture.name,
        category: fixture.category,
        width_mm: fixture.width_mm,
        depth_mm: fixture.depth_mm,
        rotation_deg: fixture.rotation_deg,
      })
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'The fixture could not be placed.')
    }
  }

  const field = (label: string, name: string, defaultValue = '') => (
    <label className="drawing-element-panel__field" key={name}>
      <Text size="1" color="gray">{label}</Text>
      <TextField.Root name={name} type="number" step="any" defaultValue={defaultValue} disabled={busy} />
    </label>
  )

  const nameField = (label: string) => (
    <label className="drawing-element-panel__field">
      <Text size="1" color="gray">{label}</Text>
      <TextField.Root name="name" required disabled={busy} />
    </label>
  )

  const coordinateFields = (prefix: string, x: string, y: string) => (
    <>
      {field(`${prefix} X (mm)`, x)}
      {field(`${prefix} Y (mm)`, y)}
    </>
  )

  function fields() {
    if (kind === 'wall') return (
      <>
        {coordinateFields('Start', 'start_x', 'start_y')}
        {coordinateFields('End', 'end_x', 'end_y')}
        {field('Thickness (mm)', 'thickness_mm', '150')}
      </>
    )
    if (kind === 'room') return (
      <>
        {nameField('Room name')}
        {coordinateFields('Minimum', 'min_x', 'min_y')}
        {coordinateFields('Maximum', 'max_x', 'max_y')}
        <label className="drawing-element-panel__field">
          <Text size="1" color="gray">Orthogonal outline vertices (optional)</Text>
          <TextField.Root name="outline" placeholder="X,Y; X,Y; X,Y; …" disabled={busy} />
        </label>
        <Text size="1" color="gray">For L-shaped rooms, enter each corner clockwise or counterclockwise. Leave blank for a rectangle.</Text>
      </>
    )
    if (kind === 'door' || kind === 'window') return (
      <>
        <label className="drawing-element-panel__field">
          <Text size="1" color="gray">Host wall</Text>
          <Select.Root name="wall_id" defaultValue={drawing.walls[0]?.id ?? ''} disabled={busy || drawing.walls.length === 0}>
            <Select.Trigger aria-label="Host wall" placeholder="Choose a wall" />
            <Select.Content position="popper">
              {drawing.walls.map((wall) => <Select.Item value={wall.id} key={wall.id}>{wall.id}</Select.Item>)}
            </Select.Content>
          </Select.Root>
        </label>
        {field('Offset from wall start (mm)', 'offset_mm', '0')}
        {field('Width (mm)', 'width_mm', kind === 'door' ? '900' : '1200')}
        {kind === 'door' && (
          <label className="drawing-element-panel__field">
            <Text size="1" color="gray">Swing</Text>
            <Select.Root name="swing" defaultValue="left_in" disabled={busy}>
              <Select.Trigger aria-label="Door swing" />
              <Select.Content position="popper">
                <Select.Item value="left_in">Left in</Select.Item>
                <Select.Item value="right_in">Right in</Select.Item>
                <Select.Item value="left_out">Left out</Select.Item>
                <Select.Item value="right_out">Right out</Select.Item>
              </Select.Content>
            </Select.Root>
          </label>
        )}
        {drawing.walls.length === 0 && <Text size="1" color="orange">Create a wall before adding an opening.</Text>}
        <Text size="1" color="gray">Opening width is modeled in this 2D plan; height is not represented.</Text>
      </>
    )
    if (kind === 'custom_fixture') return (
      <>
        {nameField('Fixture name')}
        <label className="drawing-element-panel__field">
          <Text size="1" color="gray">Category</Text>
          <Select.Root name="category" defaultValue="furniture" disabled={busy}>
            <Select.Trigger aria-label="Fixture category" />
            <Select.Content position="popper">
              <Select.Item value="furniture">Furniture</Select.Item>
              <Select.Item value="equipment">Equipment</Select.Item>
            </Select.Content>
          </Select.Root>
        </label>
        {field('Width (mm)', 'width_mm', '1200')}
        {field('Depth (mm)', 'depth_mm', '700')}
        {coordinateFields('Position', 'x', 'y')}
        <label className="drawing-element-panel__field">
          <Text size="1" color="gray">Rotation</Text>
          <Select.Root name="rotation" defaultValue="0" disabled={busy}>
            <Select.Trigger aria-label="Fixture rotation" />
            <Select.Content position="popper">
              {[0, 90, 180, 270].map((degrees) => <Select.Item value={String(degrees)} key={degrees}>{degrees}°</Select.Item>)}
            </Select.Content>
          </Select.Root>
        </label>
        {drawing.rooms.length > 0 && (
          <label className="drawing-element-panel__field">
            <Text size="1" color="gray">Room (optional)</Text>
            <Select.Root name="room_id" disabled={busy}>
              <Select.Trigger aria-label="Fixture room" placeholder="Assign automatically" />
              <Select.Content position="popper">
                {drawing.rooms.map((room) => <Select.Item value={room.id} key={room.id}>{room.name}</Select.Item>)}
              </Select.Content>
            </Select.Root>
          </label>
        )}
      </>
    )
    return (
      <>
        <label className="drawing-element-panel__field">
          <Text size="1" color="gray">Annotation</Text>
          <TextField.Root name="text" required disabled={busy} />
        </label>
        {coordinateFields('Position', 'x', 'y')}
      </>
    )
  }

  return (
    <section className="drawing-element-panel" aria-label="Add drawing item">
      <header className="drawing-element-panel__header">
        <h3>Add drawing item</h3>
        <Button type="button" size="1" variant="ghost" color="gray" onClick={onClose}>Close</Button>
      </header>
      <label className="drawing-element-panel__field">
        <Text size="1" color="gray">Item type</Text>
        <Select.Root value={kind} onValueChange={(next) => setKind(parseKind(next))} disabled={busy}>
          <Select.Trigger aria-label="Drawing item type" />
          <Select.Content position="popper">
            <Select.Item value="wall">Wall</Select.Item>
            <Select.Item value="room">Room</Select.Item>
            <Select.Item value="door">Door</Select.Item>
            <Select.Item value="window">Window</Select.Item>
            <Select.Item value="custom_fixture">Custom fixture</Select.Item>
            <Select.Item value="annotation">Annotation</Select.Item>
          </Select.Content>
        </Select.Root>
      </label>
      <form ref={formRef} className="drawing-element-panel__form" onSubmit={submit}>
        {fields()}
        {error && <p className="drawing-element-panel__error" role="alert">{error}</p>}
        <div className="drawing-element-panel__actions">
          <Button type="submit" size="2" disabled={busy || ((kind === 'door' || kind === 'window') && drawing.walls.length === 0)}>
            Add item
          </Button>
          {kind === 'custom_fixture' && (
            <Button type="button" size="2" variant="soft" disabled={busy} onClick={startCustomPlacement}>
              Place on plan
            </Button>
          )}
        </div>
      </form>
      <Text size="1" color="gray">Use the Dimension tool to create an independent measurement between two points.</Text>
    </section>
  )
}
