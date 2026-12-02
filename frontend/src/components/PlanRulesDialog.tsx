import { useState, type FormEvent, type ReactNode } from 'react'
import { Button, Dialog, Select, Switch, Text, TextArea, TextField } from '@radix-ui/themes'
import { CheckCircledIcon, Cross2Icon, ExclamationTriangleIcon, PlusIcon } from '@radix-ui/react-icons'
import type { CatalogBlock, Drawing, PlanChecks, Requirements } from '../api/types'
import { MIN_FOOTPRINT_MM, footprintFloor, formatMillimetres } from '../canvasGeometry'

const DEFAULT_CHECKS: PlanChecks = {
  rooms_clear_of_walls: false,
  rooms_clear_of_each_other: true,
  fixtures_inside_rooms: true,
  fixtures_clear_of_walls: true,
  fixtures_clear_of_each_other: true,
}

const CHECKS: { key: keyof PlanChecks; title: string; detail: string }[] = [
  { key: 'fixtures_clear_of_each_other', title: 'Fixtures may not overlap', detail: 'Catalog and custom fixtures keep their own floor space.' },
  { key: 'fixtures_clear_of_walls', title: 'Fixtures stay clear of walls', detail: 'Footprints may not cut into a wall body.' },
  { key: 'fixtures_inside_rooms', title: 'Fixtures stay inside their room', detail: 'A fixture assigned to a room must fit inside it.' },
  { key: 'rooms_clear_of_each_other', title: 'Rooms may not overlap', detail: 'Room areas stay separate.' },
  { key: 'rooms_clear_of_walls', title: 'Rooms stay clear of walls', detail: 'Off lets you draw partitions and islands inside a room.' },
]

const humanize = (id: string) => id.replaceAll('_', ' ').replace(/^\w/, (letter) => letter.toUpperCase())
const GENERATED_ID = /^[A-Za-z_]+_[0-9a-f]{32}$/

interface PlanRulesDialogProps {
  open: boolean
  requirements: Requirements
  drawing: Drawing
  catalog: CatalogBlock[] | null
  saving: boolean
  error: string | null
  onOpenChange: (open: boolean) => void
  onSave: (requirements: Requirements) => void
}

/** Edit the project's plan rules; saving commits an undoable, validated revision. */
export function PlanRulesDialog({ open, ...props }: PlanRulesDialogProps) {
  return (
    <Dialog.Root open={open} onOpenChange={props.onOpenChange}>
      <Dialog.Content className="plan-rules" maxWidth="34rem" aria-describedby="plan-rules-description">
        {/* Remount per opening so the form starts from the saved rules. */}
        {open && <PlanRulesForm {...props} />}
      </Dialog.Content>
    </Dialog.Root>
  )
}

function PlanRulesForm({ requirements, drawing, catalog, saving, error, onSave }: Omit<PlanRulesDialogProps, 'open' | 'onOpenChange'>) {
  const [width, setWidth] = useState(String(requirements.width_mm))
  const [height, setHeight] = useState(String(requirements.height_mm))
  const [seatsOn, setSeatsOn] = useState(requirements.seat_count != null)
  const [seats, setSeats] = useState(String(requirements.seat_count ?? 0))
  const [rooms, setRooms] = useState(requirements.required_room_names)
  const [roomDraft, setRoomDraft] = useState('')
  const [blocks, setBlocks] = useState(requirements.required_block_ids)
  const [doors, setDoors] = useState(requirements.required_door_ids)
  const [checks, setChecks] = useState<PlanChecks>({ ...DEFAULT_CHECKS, ...requirements.checks })
  const [note, setNote] = useState(requirements.note)
  const [problem, setProblem] = useState<string | null>(null)

  const seatsById = new Map((catalog ?? []).map((block) => [block.id, block.seat_count]))
  const placedSeats = catalog ? drawing.blocks.reduce((sum, block) => sum + (seatsById.get(block.block_id) ?? 0), 0) : null
  const roomNames = new Set(drawing.rooms.map((room) => room.name))
  const blockIds = new Set(drawing.blocks.map((block) => block.block_id))
  const doorIds = new Set(drawing.doors.map((door) => door.id))
  const doorName = (id: string) => {
    const index = drawing.doors.findIndex((door) => door.id === id)
    const door = drawing.doors[index]
    if (!door) return humanize(id)
    const name = GENERATED_ID.test(id) ? `Door ${index + 1}` : humanize(id)
    return `${name} · ${formatMillimetres(door.width_mm)}`
  }

  function addRoom() {
    const name = roomDraft.trim()
    if (!name) return
    if (!rooms.includes(name)) setRooms([...rooms, name])
    setRoomDraft('')
  }

  function submit(event: FormEvent) {
    event.preventDefault()
    const w = Number(width)
    const h = Number(height)
    if (!Number.isFinite(w) || !Number.isFinite(h) || w < MIN_FOOTPRINT_MM || h < MIN_FOOTPRINT_MM) {
      setProblem(`Footprint width and depth must be at least ${formatMillimetres(MIN_FOOTPRINT_MM)}.`)
      return
    }
    const floor = footprintFloor(drawing)
    if (w < floor.width_mm || h < floor.height_mm) {
      setProblem(`The walls reach ${formatMillimetres(floor.width_mm)} × ${formatMillimetres(floor.height_mm)}. Move or shorten them before making the footprint smaller.`)
      return
    }
    const seatCount = Number(seats)
    if (seatsOn && (!Number.isInteger(seatCount) || seatCount < 0)) {
      setProblem('The seat target must be a whole number.')
      return
    }
    setProblem(null)
    onSave({
      ...requirements,
      width_mm: w,
      height_mm: h,
      seat_count: seatsOn ? seatCount : null,
      required_room_names: rooms,
      required_block_ids: blocks,
      required_door_ids: doors,
      checks,
      note,
    })
  }

  const shownError = problem ?? error
  return (
    <form onSubmit={submit} noValidate>
      <Dialog.Title size="4" mb="1">Plan rules</Dialog.Title>
      <Dialog.Description id="plan-rules-description" size="2" color="gray">
        Every edit, manual or AI, is checked against these rules. Saving adds an undoable step to the history.
      </Dialog.Description>

      <RulesSection title="Footprint" hint="The origin stays at the south-west corner; walls must fit inside. You can also drag the sheet's edges in Edit mode.">
        <div className="plan-rules__pair">
          <label className="plan-rules__field">
            <Text size="1" weight="medium">Width (mm)</Text>
            <TextField.Root inputMode="numeric" value={width} onChange={(event) => setWidth(event.currentTarget.value)} aria-label="Footprint width in millimetres" />
          </label>
          <label className="plan-rules__field">
            <Text size="1" weight="medium">Depth (mm)</Text>
            <TextField.Root inputMode="numeric" value={height} onChange={(event) => setHeight(event.currentTarget.value)} aria-label="Footprint depth in millimetres" />
          </label>
        </div>
      </RulesSection>

      <RulesSection title="Seats" hint={placedSeats === null ? undefined : `${placedSeats} seats are placed now.`}>
        <div className="plan-rules__toggle-row">
          <Text as="label" size="2" className="plan-rules__toggle">
            <Switch checked={seatsOn} onCheckedChange={setSeatsOn} aria-label="Require an exact seat count" />
            Require an exact seat count
          </Text>
          {seatsOn && (
            <TextField.Root
              className="plan-rules__seats"
              inputMode="numeric"
              value={seats}
              onChange={(event) => setSeats(event.currentTarget.value)}
              aria-label="Required seat count"
            />
          )}
        </div>
      </RulesSection>

      <RulesSection title="Required rooms">
        <ChipList
          items={rooms}
          label={(name) => name}
          present={(name) => roomNames.has(name)}
          onRemove={(name) => setRooms(rooms.filter((item) => item !== name))}
          empty="No rooms are required."
        />
        <div className="plan-rules__add">
          <TextField.Root
            list="plan-rules-room-names"
            placeholder="Room name"
            value={roomDraft}
            onChange={(event) => setRoomDraft(event.currentTarget.value)}
            onKeyDown={(event) => {
              if (event.key === 'Enter') {
                event.preventDefault()
                addRoom()
              }
            }}
            aria-label="Room name to require"
          />
          <datalist id="plan-rules-room-names">
            {[...roomNames].filter((name) => !rooms.includes(name)).map((name) => <option key={name} value={name} />)}
          </datalist>
          <Button type="button" variant="soft" color="gray" onClick={addRoom} disabled={!roomDraft.trim()}>
            <PlusIcon aria-hidden="true" /> Add
          </Button>
        </div>
      </RulesSection>

      <RulesSection title="Required fixtures">
        <ChipList
          items={blocks}
          label={humanize}
          present={(id) => blockIds.has(id)}
          onRemove={(id) => setBlocks(blocks.filter((item) => item !== id))}
          empty="No catalog fixtures are required."
        />
        <AddSelect
          label="Add a required fixture"
          options={(catalog ?? []).map((block) => block.id).filter((id) => !blocks.includes(id))}
          optionLabel={humanize}
          onAdd={(id) => setBlocks([...blocks, id])}
          placeholder={catalog ? 'Add a fixture…' : 'Loading catalog…'}
        />
      </RulesSection>

      <RulesSection title="Required doors">
        <ChipList
          items={doors}
          label={doorName}
          present={(id) => doorIds.has(id)}
          onRemove={(id) => setDoors(doors.filter((item) => item !== id))}
          empty="No doors are required."
        />
        <AddSelect
          label="Add a required door"
          options={drawing.doors.map((door) => door.id).filter((id) => !doors.includes(id))}
          optionLabel={doorName}
          onAdd={(id) => setDoors([...doors, id])}
          placeholder={drawing.doors.length ? 'Add a door…' : 'No doors drawn yet'}
        />
      </RulesSection>

      <RulesSection title="Geometry checks" hint="Walls stay straight, inside the footprint, and openings fit their walls — always.">
        <ul className="plan-rules__checks">
          {CHECKS.map((check) => (
            <li key={check.key}>
              <Text as="label" size="2" className="plan-rules__toggle">
                <Switch
                  checked={checks[check.key]}
                  onCheckedChange={(value) => setChecks({ ...checks, [check.key]: value })}
                />
                <span>
                  <span className="plan-rules__check-title">{check.title}</span>
                  <Text as="span" size="1" color="gray">{check.detail}</Text>
                </span>
              </Text>
            </li>
          ))}
        </ul>
      </RulesSection>

      <RulesSection title="Note">
        <TextArea value={note} onChange={(event) => setNote(event.currentTarget.value)} rows={2} aria-label="Plan rules note" />
      </RulesSection>

      {shownError && (
        <p className="plan-rules__error" role="alert">
          <ExclamationTriangleIcon aria-hidden="true" />
          <span>{shownError}</span>
        </p>
      )}
      <div className="plan-rules__actions">
        <Dialog.Close>
          <Button type="button" variant="soft" color="gray" disabled={saving}>Cancel</Button>
        </Dialog.Close>
        <Button type="submit" loading={saving}>Save rules</Button>
      </div>
    </form>
  )
}

function RulesSection({ title, hint, children }: { title: string; hint?: string; children: ReactNode }) {
  return (
    <section className="plan-rules__section" aria-label={title}>
      <Text as="p" size="2" weight="bold">{title}</Text>
      {hint && <Text as="p" size="1" color="gray" className="plan-rules__hint">{hint}</Text>}
      {children}
    </section>
  )
}

function ChipList({ items, label, present, onRemove, empty }: {
  items: string[]
  label: (item: string) => string
  present: (item: string) => boolean
  onRemove: (item: string) => void
  empty: string
}) {
  if (!items.length) return <Text as="p" size="1" color="gray">{empty}</Text>
  return (
    <ul className="plan-rules__chips">
      {items.map((item) => {
        const found = present(item)
        return (
          <li key={item} className="plan-rules__chip" data-missing={found ? undefined : true}>
            {found
              ? <CheckCircledIcon aria-hidden="true" />
              : <ExclamationTriangleIcon aria-hidden="true" />}
            <span>{label(item)}</span>
            {!found && <span className="visually-hidden">(missing from the plan)</span>}
            <button type="button" className="plan-rules__chip-remove" onClick={() => onRemove(item)} aria-label={`Stop requiring ${label(item)}`}>
              <Cross2Icon aria-hidden="true" />
            </button>
          </li>
        )
      })}
    </ul>
  )
}

function AddSelect({ label, options, optionLabel, onAdd, placeholder }: {
  label: string
  options: string[]
  optionLabel: (id: string) => string
  onAdd: (id: string) => void
  placeholder: string
}) {
  return (
    <Select.Root value="" onValueChange={onAdd} disabled={!options.length}>
      <Select.Trigger className="plan-rules__select" placeholder={placeholder} aria-label={label} />
      <Select.Content position="popper">
        {options.map((id) => <Select.Item key={id} value={id}>{optionLabel(id)}</Select.Item>)}
      </Select.Content>
    </Select.Root>
  )
}
