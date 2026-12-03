import type {
  AgentRun,
  ApiErrorPayload,
  CatalogBlock,
  DrawingHistory,
  GenerateRequest,
  ManualOperation,
  PlanDraft,
  PlanDraftRequest,
  ProjectCreateRequest,
  ProjectDetail,
  ProjectSummary,
  ProviderProfile,
  Requirements,
  RevisionState,
  RoomPlan,
  RoomRequest,
  SelectionMap,
} from './types'

const API_BASE = '/api'

export class ApiError extends Error {
  readonly status: number
  readonly code?: string
  readonly details?: unknown

  constructor(
    message: string,
    status: number,
    code?: string,
    details?: unknown,
  ) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
    this.details = details
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: {
      ...(init?.body ? { 'Content-Type': 'application/json' } : {}),
      ...init?.headers,
    },
  })

  const contentType = response.headers.get('content-type') ?? ''
  let payload: unknown
  if (contentType.includes('application/json')) {
    try {
      payload = await response.json()
    } catch (error) {
      if (error instanceof SyntaxError) {
        throw new Error(`The server returned invalid JSON (${response.status}).`)
      }
      throw error
    }
  }

  if (!response.ok) {
    const body = isRecord(payload) ? (payload as ApiErrorPayload) : undefined
    throw new ApiError(
      body?.message || `Request failed (${response.status}).`,
      response.status,
      body?.code,
      body?.details,
    )
  }

  if (payload === undefined) {
    throw new Error(`The server returned an unexpected response (${response.status}).`)
  }
  return payload as T
}

export function listProjects(): Promise<{ projects: ProjectSummary[] }> {
  return request('/projects')
}

export function getProject(projectId: string): Promise<ProjectDetail> {
  return request(`/projects/${encodeURIComponent(projectId)}`)
}

export function createProject(body: ProjectCreateRequest): Promise<ProjectSummary> {
  return request('/projects', {
    method: 'POST',
    body: JSON.stringify(body),
  })
}

export function createPlanDraft(body: PlanDraftRequest): Promise<PlanDraft> {
  return request('/drafts', {
    method: 'POST',
    body: JSON.stringify(body),
  })
}

export function getPlanDraft(draftId: string): Promise<PlanDraft> {
  return request(`/drafts/${encodeURIComponent(draftId)}`)
}

export function answerPlanDraft(draftId: string, answer: string): Promise<PlanDraft> {
  return request(`/drafts/${encodeURIComponent(draftId)}/answer`, {
    method: 'POST',
    body: JSON.stringify({ answer }),
  })
}

export function acceptPlanDraft(draftId: string): Promise<ProjectSummary> {
  return request(`/drafts/${encodeURIComponent(draftId)}/accept`, { method: 'POST' })
}

export function discardPlanDraft(draftId: string): Promise<{ id: string; status: string }> {
  return request(`/drafts/${encodeURIComponent(draftId)}/discard`, { method: 'POST' })
}

export function planDraftPreviewUrl(draftId: string): string {
  return `${API_BASE}/drafts/${encodeURIComponent(draftId)}/preview`
}

export function getHistory(projectId: string): Promise<DrawingHistory> {
  return request(`/projects/${encodeURIComponent(projectId)}/history`)
}

export function listProviders(): Promise<{ providers: ProviderProfile[] }> {
  return request('/providers')
}

export function setInferencePolicy(
  projectId: string,
  inferencePolicy: 'LOCAL_ONLY' | 'CLOUD_ALLOWED',
): Promise<ProjectDetail> {
  return request(`/projects/${encodeURIComponent(projectId)}/inference-policy`, {
    method: 'POST',
    body: JSON.stringify({ inference_policy: inferencePolicy }),
  })
}

export function generate(
  projectId: string,
  body: GenerateRequest,
): Promise<AgentRun> {
  return request(`/projects/${encodeURIComponent(projectId)}/generate`, {
    method: 'POST',
    body: JSON.stringify(body),
  })
}

export function getRun(runId: string): Promise<AgentRun> {
  return request(`/runs/${encodeURIComponent(runId)}`)
}

export function navigateHistory(
  projectId: string,
  entryId: string,
  baseRevisionId: string,
): Promise<ProjectSummary> {
  return request(`/projects/${encodeURIComponent(projectId)}/history/navigate`, {
    method: 'POST',
    body: JSON.stringify({
      entry_id: entryId,
      base_revision_id: baseRevisionId,
    }),
  })
}

export function getSelectionMap(revisionId: string): Promise<SelectionMap> {
  return request(`/revisions/${encodeURIComponent(revisionId)}/selection-map`)
}

export function listCatalogBlocks(): Promise<{ blocks: CatalogBlock[] }> {
  return request('/catalog/blocks')
}

export function getRevisionState(revisionId: string): Promise<RevisionState> {
  return request(`/revisions/${encodeURIComponent(revisionId)}/state`)
}

/** Commit a validated edit: operations, a full plan-rules replacement (which also resizes the footprint), or both. */
export function applyManualEdit(
  projectId: string,
  baseRevisionId: string,
  operation: ManualOperation | ManualOperation[] | null,
  requirements?: Requirements,
): Promise<ProjectSummary> {
  const operations = operation === null ? [] : Array.isArray(operation) ? operation : [operation]
  return request(`/projects/${encodeURIComponent(projectId)}/edits`, {
    method: 'POST',
    body: JSON.stringify({
      base_revision_id: baseRevisionId,
      ...(operations.length ? { batch: { operations } } : {}),
      ...(requirements ? { requirements } : {}),
    }),
  })
}

/** Dry-run the shared room planner (the AI's add_room tool uses the same one); commit with applyManualEdit. */
export function planRoom(projectId: string, baseRevisionId: string, room: RoomRequest): Promise<RoomPlan> {
  return request(`/projects/${encodeURIComponent(projectId)}/room-plan`, {
    method: 'POST',
    body: JSON.stringify({ base_revision_id: baseRevisionId, room }),
  })
}

export function previewUrl(revisionId: string): string {
  return `${API_BASE}/revisions/${encodeURIComponent(revisionId)}/preview`
}

export function exportUrl(revisionId: string, format: 'dxf' | 'pdf'): string {
  return `${API_BASE}/revisions/${encodeURIComponent(revisionId)}/export?format=${format}`
}

function readWithFileReader(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.addEventListener(
      'load',
      () => {
        if (typeof reader.result === 'string') {
          resolve(reader.result)
        } else {
          reject(new Error('The selected file did not contain readable text.'))
        }
      },
      { once: true },
    )
    reader.addEventListener(
      'error',
      () => reject(reader.error ?? new Error('The selected file could not be read.')),
      { once: true },
    )
    reader.readAsText(file)
  })
}

export async function readJsonFile(
  file: File,
  label: string,
): Promise<Record<string, unknown>> {
  let text: string
  try {
    text = typeof file.text === 'function' ? await file.text() : await readWithFileReader(file)
  } catch (error) {
    if (error instanceof Error) {
      throw new Error(`Could not read the selected ${label} file: ${error.message}`)
    }
    throw error
  }

  let value: unknown
  try {
    value = JSON.parse(text) as unknown
  } catch (error) {
    if (error instanceof SyntaxError) {
      throw new Error(`The selected ${label} file is not valid JSON.`)
    }
    throw error
  }

  if (!isRecord(value)) {
    throw new Error(`The selected ${label} file must contain a JSON object.`)
  }
  return value
}
