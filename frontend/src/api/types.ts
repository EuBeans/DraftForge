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
}

export interface RunIssue {
  code: string
  entity_ids: string[]
  message: string
  severity: string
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

export interface Revision {
  id: string
  project_id: string
  parent_revision_id: string | null
  created_at: string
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
}

interface Entity {
  id: string
}

export interface Wall extends Entity {
  start: [number, number]
  end: [number, number]
  thickness_mm: number
}

export interface Room extends Entity {
  name: string
  min: [number, number]
  max: [number, number]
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
  room_id?: string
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

export type EditableEntity = Wall | Room | Door | Window | Block | Annotation | Dimension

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

export type ManualOperation =
  | { action: 'update'; entity_type: 'wall'; entity: Wall }
  | { action: 'update'; entity_type: 'room'; entity: Room }
  | { action: 'update'; entity_type: 'door'; entity: Door }
  | { action: 'update'; entity_type: 'window'; entity: Window }
  | { action: 'update'; entity_type: 'block'; entity: Block }
  | { action: 'update'; entity_type: 'annotation'; entity: Annotation }
  | { action: 'update'; entity_type: 'dimension'; entity: Dimension }

export interface GenerateRequest {
  prompt: string
  base_revision_id: string
  provider_id: ProviderProfile['provider_id']
  references?: string[]
}

export type SelectableKind = 'room' | 'wall' | 'door' | 'window' | 'block'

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
  entities: SelectableEntity[]
}

export interface ApiErrorPayload {
  code?: string
  message?: string
  details?: unknown
}
