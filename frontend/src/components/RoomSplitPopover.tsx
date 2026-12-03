import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Button, IconButton, SegmentedControl, TextField } from '@radix-ui/themes'
import { Cross2Icon, MagicWandIcon, MixerHorizontalIcon } from '@radix-ui/react-icons'
import { planRoom } from '../api/client'
import type { ManualOperation, RoomPlan, RoomSide } from '../api/types'
import type { RoomSplit } from '../canvasGeometry'

const PRESETS = ['TOILET', 'STORE', 'OFFICE', 'STAFF', 'PREP']
const SIDES: RoomSide[] = ['north', 'south', 'east', 'west']

interface RoomSplitPopoverProps {
  split: RoomSplit
  projectId: string
  revisionId: string
  busy: boolean
  canAskAI: boolean
  /** Report the side and depth being considered so the canvas can outline it. */
  onPreview: (split: RoomSplit) => void
  onCommit: (operations: ManualOperation[]) => void
  onAskAI: (prompt: string) => void
  onOpenRules: () => void
  onCancel: () => void
}

/**
 * Split a new room off an existing one with the same deterministic planner the AI's
 * add_room tool uses. The plan is previewed live; blocking rules offer a way forward.
 */
export function RoomSplitPopover({
  split, projectId, revisionId, busy, canAskAI, onPreview, onCommit, onAskAI, onOpenRules, onCancel,
}: RoomSplitPopoverProps) {
  const [name, setName] = useState('')
  const [side, setSide] = useState<RoomSide>(split.side)
  const [size, setSize] = useState(String(split.size_mm))
  const [plan, setPlan] = useState<RoomPlan | null>(null)
  const [planning, setPlanning] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const input = useRef<HTMLInputElement>(null)
  const host = split.host
  const label = name.trim() || 'NEW ROOM'
  const sizeMm = Number(size)
  const sizeValid = Number.isFinite(sizeMm) && sizeMm > 0

  useEffect(() => {
    input.current?.focus({ preventScroll: true })
  }, [])

  useEffect(() => {
    if (sizeValid) onPreview({ host, side, size_mm: sizeMm })
  }, [host, side, sizeMm, sizeValid, onPreview])

  useEffect(() => {
    if (!sizeValid) return
    let current = true
    const timer = window.setTimeout(() => {
      setPlanning(true)
      planRoom(projectId, revisionId, { host_room_id: host.id, name: label, side, size_mm: sizeMm })
        .then((result) => {
          if (!current) return
          setPlan(result)
          setError(null)
        })
        .catch((reason: unknown) => {
          if (!current) return
          setPlan(null)
          setError(reason instanceof Error ? reason.message : 'Could not plan the room.')
        })
        .finally(() => {
          if (current) setPlanning(false)
        })
    }, 250)
    return () => {
      current = false
      window.clearTimeout(timer)
    }
  }, [projectId, revisionId, host.id, label, side, sizeMm, sizeValid])

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!name.trim()) {
      setError('Give the room a name.')
      return
    }
    if (sizeValid && plan?.valid) onCommit(plan.operations)
  }

  function askAI() {
    const problems = shownPlan?.issues.map((issue) => `- ${issue.message}`).join('\n') ?? ''
    onAskAI(
      `Add a room named ${label} on the ${side} side of ${host.name}, about ${sizeMm} mm deep. ` +
      `The room planner reported:\n${problems}\n` +
      'Move, rotate or remove fixtures to make it fit, or adjust the size. If a plan rule still ' +
      'blocks it, ask me which rule to change and give me options.',
    )
  }

  const shownPlan = sizeValid ? plan : null
  const shownError = sizeValid ? error : 'Enter a depth in millimetres.'
  const moved = shownPlan?.moved_ids ?? []
  const blocked = shownPlan !== null && !shownPlan.valid

  return (
    <form
      className="name-popover room-split"
      aria-label="Split a new room"
      onSubmit={submit}
      onKeyDown={(event) => {
        if (event.key === 'Escape') {
          event.stopPropagation()
          onCancel()
        }
      }}
    >
      <div className="name-popover__head">
        <p><strong>New room</strong> · split from {host.name}</p>
        <IconButton type="button" variant="ghost" color="gray" size="1" aria-label="Discard" onClick={onCancel} disabled={busy}>
          <Cross2Icon aria-hidden="true" />
        </IconButton>
      </div>
      <TextField.Root
        ref={input}
        size="2"
        value={name}
        maxLength={120}
        placeholder="Name, e.g. Toilet"
        aria-label="Room name"
        onChange={(event) => setName(event.currentTarget.value)}
        disabled={busy}
      />
      <div className="room-split__presets" role="group" aria-label="Common rooms">
        {PRESETS.map((preset) => (
          <button
            key={preset}
            type="button"
            className="room-split__chip"
            aria-pressed={name === preset}
            onClick={() => setName(preset)}
            disabled={busy}
          >
            {preset.toLowerCase()}
          </button>
        ))}
      </div>
      <div className="room-split__row">
        <SegmentedControl.Root size="1" value={side} onValueChange={(value) => setSide(value as RoomSide)} aria-label="Side of the host room">
          {SIDES.map((option) => (
            <SegmentedControl.Item key={option} value={option}>{option[0].toUpperCase()}</SegmentedControl.Item>
          ))}
        </SegmentedControl.Root>
        <TextField.Root
          size="1"
          type="number"
          min={300}
          step={100}
          value={size}
          aria-label="Room depth in millimetres"
          onChange={(event) => setSize(event.currentTarget.value)}
          disabled={busy}
        >
          <TextField.Slot side="right">mm</TextField.Slot>
        </TextField.Root>
      </div>
      <p className="room-split__status" role="status" aria-live="polite">
        {planning ? 'Checking the layout…'
          : shownPlan?.valid ? (moved.length
            ? `Fits. Moves ${moved.length === 1 ? '1 fixture' : `${moved.length} fixtures`} (${moved.join(', ')}) to make room.`
            : 'Fits. Adds a partition wall with a door.')
            : null}
      </p>
      {blocked && (
        <div className="room-split__blocked">
          <p>Blocked by the plan rules:</p>
          <ul className="issue-list" data-tone="danger">
            {shownPlan.issues.slice(0, 4).map((issue, index) => <li key={`${issue.code}-${index}`}>{issue.message}</li>)}
          </ul>
          <div className="room-split__actions">
            <Button type="button" size="1" variant="soft" onClick={askAI} disabled={busy || !canAskAI}>
              <MagicWandIcon aria-hidden="true" /> Ask AI to make it fit
            </Button>
            <Button type="button" size="1" variant="soft" color="gray" onClick={onOpenRules} disabled={busy}>
              <MixerHorizontalIcon aria-hidden="true" /> Plan rules…
            </Button>
          </div>
        </div>
      )}
      <div className="name-popover__row">
        <span />
        <Button type="submit" size="2" loading={busy} disabled={!shownPlan?.valid || planning}>Add room</Button>
      </div>
      {shownError && <p className="name-popover__error" role="alert">{shownError}</p>}
    </form>
  )
}
