export type InferencePolicy = 'LOCAL_ONLY' | 'CLOUD_ALLOWED'

export interface ProjectSummary {
  id: string
  name: string
  inference_policy: InferencePolicy
  active_revision_id: string | null
  active_run_id: string | null
  created_at: string
}

export interface ProjectMessage {
  role: 'user' | 'assistant' | string
  content: string
  created_at: string
  /** Null for workspace events (accept, restore, manual edit); absent in older payloads. */
  run_id?: string | null
}

export interface RunIssue {
  code: string
  entity_ids: string[]
  message: string
  severity: string
}

export interface RunTraceStep {
  kind: 'model' | 'tool' | 'note'
  name: string
  detail: string
  ok: boolean
}

export interface AgentRun {
  id: string
  project_id: string
  base_revision_id: string
  resulting_revision_id: string | null
  provider_id: string
  model_id: string
  status: string
  summary: string | null
  issues: RunIssue[]
  trace?: RunTraceStep[]
  created_at: string
  updated_at: string
}

export interface ProjectDetail extends ProjectSummary {
  active_revision: {
    id: string
    parent_revision_id: string | null
    created_at: string
  } | null
  active_run: AgentRun | null
  messages: ProjectMessage[]
}

export interface HistoryEntry {
  id: string
  label: string
  created_at: string
}

export interface DrawingHistory {
  current_id: string | null
  entries: HistoryEntry[]
}

export interface ProviderProfile {
  provider_id: 'ollama' | 'vllm' | 'anthropic' | 'openai' | string
  model_id: string
  deployment_class: 'local' | 'cloud' | string
  capabilities: unknown
  health: {
    available: boolean | null
    message: string
  }
}

export interface ProjectCreateRequest {
  name: string
  inference_policy: InferencePolicy
  drawing: Record<string, unknown>
  requirements: Record<string, unknown>
}

export interface PlanDraftRequest {
  name: string
  brief: string
  inference_policy: InferencePolicy
  provider_id: ProviderProfile['provider_id']
}

export interface PlanDraftMessage {
  role: 'user' | 'assistant'
  content: string
}

export interface Drawing {
  schema_version: '1.0'
  units: 'mm'
  boundary: { width_mm: number; height_mm: number }
  walls: Wall[]
  rooms: Room[]
  doors: Door[]
  windows: Window[]
  blocks: Block[]
  custom_fixtures: CustomFixture[]
  annotations: Annotation[]
  dimensions: Dimension[]
}

export interface Requirements {
  width_mm: number
  height_mm: number
  required_room_names: string[]
  seat_count?: number | null
  required_block_ids: string[]
  required_door_ids: string[]
  note: string
  checks?: PlanChecks
}

/** Optional geometry checks a project can switch off; structural invariants always run. */
export interface PlanChecks {
  rooms_clear_of_walls: boolean
  rooms_clear_of_each_other: boolean
  fixtures_inside_rooms: boolean
  fixtures_clear_of_walls: boolean
  fixtures_clear_of_each_other: boolean
}

interface Entity {
  id: string
}

export interface Wall extends Entity {
  start: [number, number]
  end: [number, number]
  thickness_mm: number
  line_style?: 'continuous' | 'dashed'
}

export interface Room extends Entity {
  name: string
  min: [number, number]
  max: [number, number]
  outline?: [number, number][]
  line_style?: 'continuous' | 'dashed'
  hatch?: 'none' | 'solid' | 'diagonal'
}

export interface Door extends Entity {
  wall_id: string
  offset_mm: number
  width_mm: number
  swing: 'left_in' | 'right_in' | 'left_out' | 'right_out'
}

export interface Window extends Entity {
  wall_id: string
  offset_mm: number
  width_mm: number
}

export interface Block extends Entity {
  block_id: string
  position: [number, number]
  rotation_deg: 0 | 90 | 180 | 270
  room_id?: string | null
}

export interface CustomFixture extends Entity {
  name: string
  category: 'furniture' | 'equipment'
  width_mm: number
  depth_mm: number
  position: [number, number]
  rotation_deg: 0 | 90 | 180 | 270
  room_id?: string
  /** Omitted means rectangle. A circle uses width_mm (= depth_mm) as its diameter. */
  shape?: 'rectangle' | 'circle'
}

export interface CatalogBlock {
  id: string
  category: 'furniture' | 'equipment'
  width_mm: number
  height_mm: number
  seat_count: number
  description: string
}

export interface Annotation extends Entity {
  position: [number, number]
  text: string
}

export interface Dimension extends Entity {
  start: [number, number]
  end: [number, number]
  offset_mm: number
}

export type EditableEntity = Wall | Room | Door | Window | Block | CustomFixture | Annotation | Dimension

export interface PlanCandidate {
  drawing: Drawing
  requirements: Requirements
}

export interface PlanDraft {
  id: string
  name: string
  inference_policy: InferencePolicy
  provider_id: string
  model_id: string
  status: string
  messages: PlanDraftMessage[]
  summary: string
  issues: RunIssue[]
  candidate: PlanCandidate | null
  created_at: string
  updated_at: string
}

export interface RevisionState {
  revision_id: string
  drawing: Drawing
  requirements: Requirements
}

export type EditableEntityByKind = {
  wall: Wall
  room: Room
  door: Door
  window: Window
  block: Block
  custom_fixture: CustomFixture
  annotation: Annotation
  dimension: Dimension
}

export type EditableKind = keyof EditableEntityByKind
export type ManualOperation = {
  [K in EditableKind]:
    | { action: 'create'; entity_type: K; entity: EditableEntityByKind[K] }
    | { action: 'update'; entity_type: K; entity: EditableEntityByKind[K] }
    | { action: 'delete'; entity_type: K; id: string }
}[EditableKind]

export interface GenerateRequest {
  prompt: string
  base_revision_id: string
  provider_id: ProviderProfile['provider_id']
  references?: string[]
}

export type SelectableKind = EditableKind

export type SvgPoint = [number, number]

export interface SelectableEntity {
  id: string
  kind: SelectableKind
  label: string
  outline: SvgPoint[]
  opening?: SvgPoint[]
}

export interface SelectionMap {
  revision_id: string
  view_box: [number, number]
  model_to_svg: [number, number, number, number, number, number]
  entities: SelectableEntity[]
}

export interface ApiErrorPayload {
  code?: string
  message?: string
  details?: unknown
}

export type RoomSide = 'north' | 'south' | 'east' | 'west'

/** Split a host room: the new room takes `size_mm` from `side`, behind a partition with a door. */
export interface RoomRequest {
  host_room_id: string
  name: string
  side: RoomSide
  size_mm: number
  partition_mm?: number
  door?: boolean
}

export interface RoomPlan {
  room_id: string
  operations: ManualOperation[]
  moved_ids: string[]
  unplaced_ids: string[]
  valid: boolean
  issues: RunIssue[]
}
