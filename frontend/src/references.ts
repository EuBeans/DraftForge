import type { SelectableEntity, SelectableKind } from './api/types'

export const REFERENCE_HEADER =
  'Referenced drawing entities (selected by the user on the preview):'

export const MAX_REFERENCES = 12

const KIND_LABELS: Record<SelectableKind, string> = {
  room: 'Room',
  wall: 'Wall',
  door: 'Door',
  window: 'Window',
  block: 'Fixture',
  custom_fixture: 'Custom fixture',
  annotation: 'Note',
  dimension: 'Dimension',
}

export interface EntityReference {
  id: string
  kind: SelectableKind
  name: string
}

export function toReference(entity: SelectableEntity): EntityReference {
  return {
    id: entity.id,
    kind: entity.kind,
    // Rooms and custom fixtures have user-given names; other entities are labelled by ID.
    name: (entity.kind === 'room' || entity.kind === 'custom_fixture') && entity.label ? entity.label : entity.id,
  }
}

export function referenceLabel(reference: EntityReference): string {
  return `${KIND_LABELS[reference.kind]} · ${reference.name}`
}

const LINE = /^- (room|wall|door|window|block|custom_fixture|annotation|dimension) ([A-Za-z][A-Za-z0-9_-]*)(?: \(([^)]+)\)| "([^"]+)")?/

/** Split a stored user message into the typed prompt and the references appended by the API. */
export function splitReferencedMessage(content: string): {
  text: string
  references: EntityReference[]
} {
  const index = content.indexOf(`\n\n${REFERENCE_HEADER}\n`)
  if (index < 0) return { text: content, references: [] }
  const references: EntityReference[] = []
  for (const line of content.slice(index).split('\n')) {
    const match = LINE.exec(line)
    if (!match) continue
    const kind = match[1] as SelectableKind
    const named = (kind === 'room' || kind === 'custom_fixture') && match[4]
    references.push({ id: match[2], kind, name: named ? match[4] : match[2] })
  }
  return { text: content.slice(0, index), references }
}
