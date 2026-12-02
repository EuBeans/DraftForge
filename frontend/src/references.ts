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
    name: entity.kind === 'room' ? entity.label : entity.id,
  }
}

export function referenceLabel(reference: EntityReference): string {
  return `${KIND_LABELS[reference.kind]} · ${reference.name}`
}

const LINE = /^- (room|wall|door|window|block) ([A-Za-z][A-Za-z0-9_-]*)(?: \(([^)]+)\)| "([^"]+)")?/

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
    references.push({ id: match[2], kind, name: kind === 'room' && match[4] ? match[4] : match[2] })
  }
  return { text: content.slice(0, index), references }
}
