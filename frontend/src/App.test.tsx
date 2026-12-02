import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from './App'

const projectId = 'c3ce1c4d-6a48-4e12-ae30-d5ea48593ea2'
const firstRevisionId = 'e12526b4-e8b2-4c8b-9d06-b31267afca13'
const secondRevisionId = 'ff73e93c-d352-41d9-a08d-1223e64a1f2c'
const runId = '6b9b100c-cfce-4bfc-a4da-d62e8f790834'
const createdAt = '2026-12-01T10:00:00+00:00'

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function makeProject(
  activeRevisionId: string,
  activeRun: unknown = null,
  inferencePolicy = 'LOCAL_ONLY',
) {
  return {
    id: projectId,
    name: 'Test Restaurant',
    inference_policy: inferencePolicy,
    active_revision_id: activeRevisionId,
    active_run_id: activeRun ? runId : null,
    created_at: createdAt,
    active_revision: {
      id: activeRevisionId,
      parent_revision_id: activeRevisionId === firstRevisionId ? null : firstRevisionId,
      created_at: createdAt,
    },
    active_run: activeRun,
    messages: [
      {
        role: 'user',
        content:
          'Move the entrance door.\n\nReferenced drawing entities (selected by the user on the preview):\n' +
          '- room room_dining "DINING": min (200, 200) mm, max (11800, 5400) mm',
        created_at: createdAt,
      },
      {
        role: 'assistant',
        content: 'The revision was validated and saved.',
        created_at: createdAt,
      },
    ],
  }
}

function setupApi({ draftFlow = false }: { draftFlow?: boolean } = {}) {
  let created = false
  let generationStarted = false
  let generationComplete = false
  let draftStatus: 'queued' | 'needs_clarification' | 'review_required' = 'queued'
  let activeRevisionId = firstRevisionId
  let inferencePolicy = 'LOCAL_ONLY'
  let createBody: Record<string, unknown> | null = null
  let createDraftBody: Record<string, unknown> | null = null
  let draftAnswer: string | null = null
  let restoreBody: Record<string, string> | null = null
  let editBody: Record<string, unknown> | null = null
  let manualComplete = false

  const firstRevision = {
    id: firstRevisionId,
    project_id: projectId,
    parent_revision_id: null,
    created_at: createdAt,
  }
  const secondRevision = {
    id: secondRevisionId,
    project_id: projectId,
    parent_revision_id: firstRevisionId,
    created_at: createdAt,
  }
  const initialRun = {
    id: runId,
    project_id: projectId,
    base_revision_id: firstRevisionId,
    resulting_revision_id: null,
    provider_id: 'ollama',
    model_id: 'local-test-model',
    status: 'queued',
    summary: null,
    issues: [],
    created_at: createdAt,
    updated_at: createdAt,
  }
  const succeededRun = {
    ...initialRun,
    resulting_revision_id: secondRevisionId,
    status: 'succeeded',
    summary: 'The entrance was moved and the new revision was saved.',
    issues: [
      {
        code: 'clearance_warning',
        entity_ids: ['door_entrance'],
        message: 'Review the door clearance.',
        severity: 'warning',
      },
    ],
  }

  const draftId = '2705db88-4e8d-4c54-823f-b15e6ea2a1ad'
  const clarification = 'What outside width and depth should I use?'
  const candidate = {
    drawing: {
      boundary: { width_mm: 10000, height_mm: 8000 },
      rooms: [{ id: 'room_living', name: 'LIVING' }, { id: 'room_bedroom', name: 'BEDROOM' }],
    },
    requirements: {
      seat_count: null,
      note: 'Assumed a compact layout; internal partitions need review.',
    },
  }
  const planDraft = (status: typeof draftStatus) => ({
    id: draftId,
    name: 'Apartment layout',
    inference_policy: 'LOCAL_ONLY',
    provider_id: 'ollama',
    model_id: 'local-test-model',
    status,
    messages: [
      { role: 'user', content: 'Create a compact two-bedroom apartment.' },
      ...(status === 'needs_clarification' || status === 'review_required'
        ? [{ role: 'assistant', content: clarification }]
        : []),
      ...(draftAnswer ? [{ role: 'user', content: draftAnswer }] : []),
    ],
    summary: status === 'needs_clarification'
      ? clarification
      : 'The candidate passed implemented geometry checks.',
    issues: [],
    candidate: status === 'review_required' ? candidate : null,
    created_at: createdAt,
    updated_at: createdAt,
  })

  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), 'http://localhost')
    const method = init?.method ?? 'GET'

    if (url.pathname === '/api/drafts' && method === 'POST' && draftFlow) {
      createDraftBody = JSON.parse(String(init?.body)) as Record<string, unknown>
      draftStatus = 'needs_clarification'
      return jsonResponse(planDraft(draftStatus), 202)
    }
    const draftMatch = /^\/api\/drafts\/([^/]+)$/.exec(url.pathname)
    if (draftMatch && method === 'GET' && draftFlow) {
      return jsonResponse(planDraft(draftStatus))
    }
    const answerMatch = /^\/api\/drafts\/([^/]+)\/answer$/.exec(url.pathname)
    if (answerMatch && method === 'POST' && draftFlow) {
      draftAnswer = String((JSON.parse(String(init?.body)) as { answer: string }).answer)
      draftStatus = 'review_required'
      return jsonResponse(planDraft('queued'), 202)
    }
    const acceptMatch = /^\/api\/drafts\/([^/]+)\/accept$/.exec(url.pathname)
    if (acceptMatch && method === 'POST' && draftFlow) {
      created = true
      activeRevisionId = firstRevisionId
      return jsonResponse(makeProject(activeRevisionId))
    }
    if (url.pathname === '/api/projects' && method === 'GET') {
      return jsonResponse({
        projects: created ? [makeProject(activeRevisionId, null, inferencePolicy)] : [],
      })
    }
    if (url.pathname === '/api/providers') {
      return jsonResponse({
        providers: [
          {
            provider_id: 'ollama',
            model_id: 'local-test-model',
            deployment_class: 'local',
            capabilities: {},
            health: { available: true, message: 'Available.' },
          },
          {
            provider_id: 'anthropic',
            model_id: 'cloud-test-model',
            deployment_class: 'cloud',
            capabilities: {},
            health: { available: null, message: 'Not checked.' },
          },
        ],
      })
    }
    const selectionMatch = /^\/api\/revisions\/([^/]+)\/selection-map$/.exec(url.pathname)
    if (selectionMatch) {
      return jsonResponse({
        revision_id: selectionMatch[1],
        view_box: [1000, 700],
        entities: [
          { id: 'room_dining', kind: 'room', label: 'DINING', outline: [[100, 100], [900, 100], [900, 400], [100, 400]] },
          { id: 'door_entrance', kind: 'door', label: 'door_entrance', outline: [[400, 600], [460, 600], [400, 540]] },
        ],
      })
    }
    const stateMatch = /^\/api\/revisions\/([^/]+)\/state$/.exec(url.pathname)
    if (stateMatch) {
      return jsonResponse({
        revision_id: stateMatch[1],
        drawing: {
          schema_version: '1.0',
          units: 'mm',
          boundary: { width_mm: 12000, height_mm: 9000 },
          walls: [{ id: 'wall_s', start: [0, 100], end: [12000, 100], thickness_mm: 200 }],
          rooms: [{ id: 'room_dining', name: 'DINING', min: [200, 200], max: [11800, 5400] }],
          doors: [{ id: 'door_entrance', wall_id: 'wall_s', offset_mm: 5000, width_mm: 1000, swing: 'left_in' }],
          windows: [],
          blocks: [],
          annotations: [],
          dimensions: [],
        },
        requirements: {
          width_mm: 12000,
          height_mm: 9000,
          required_room_names: ['DINING'],
          seat_count: 24,
          required_block_ids: [],
          required_door_ids: ['door_entrance'],
          note: '',
        },
      })
    }
    if (url.pathname === '/api/projects' && method === 'POST') {
      createBody = JSON.parse(String(init?.body)) as Record<string, unknown>
      inferencePolicy = String(createBody.inference_policy)
      created = true
      return jsonResponse(makeProject(firstRevisionId, null, inferencePolicy))
    }
    if (url.pathname === `/api/projects/${projectId}/generate` && method === 'POST') {
      generationStarted = true
      return jsonResponse(initialRun, 202)
    }
    if (url.pathname === `/api/runs/${runId}`) {
      generationComplete = true
      activeRevisionId = secondRevisionId
      return jsonResponse(succeededRun)
    }
    if (url.pathname === `/api/projects/${projectId}/restore` && method === 'POST') {
      restoreBody = JSON.parse(String(init?.body)) as Record<string, string>
      activeRevisionId = restoreBody.revision_id
      return jsonResponse(makeProject(activeRevisionId, null, inferencePolicy))
    }
    if (url.pathname === `/api/projects/${projectId}/edits` && method === 'POST') {
      editBody = JSON.parse(String(init?.body)) as Record<string, unknown>
      activeRevisionId = secondRevisionId
      manualComplete = true
      return jsonResponse(makeProject(activeRevisionId, null, inferencePolicy))
    }
    if (url.pathname === `/api/projects/${projectId}/revisions`) {
      const revisions = generationComplete || manualComplete ? [firstRevision, secondRevision] : [firstRevision]
      return jsonResponse({ revisions })
    }
    if (url.pathname === `/api/projects/${projectId}`) {
      const activeRun = generationStarted && !generationComplete ? initialRun : null
      return jsonResponse(makeProject(activeRevisionId, activeRun, inferencePolicy))
    }

    throw new Error(`Unexpected request: ${method} ${url.pathname}`)
  })

  vi.stubGlobal('fetch', fetchMock)
  return {
    fetchMock,
    getCreateBody: () => createBody,
    getCreateDraftBody: () => createDraftBody,
    getDraftAnswer: () => draftAnswer,
    getRestoreBody: () => restoreBody,
    getEditBody: () => editBody,
  }
}

afterEach(() => {
  cleanup()
  window.localStorage.clear()
  vi.unstubAllGlobals()
})

describe('DraftForge workspace', () => {
  it('clarifies, reviews and accepts a first plan without saving before approval', async () => {
    const user = userEvent.setup()
    const api = setupApi({ draftFlow: true })
    render(<App />)

    await screen.findByRole('heading', { name: 'New building plan' })
    await user.type(screen.getByLabelText('Plan name'), 'Apartment layout')
    await user.type(
      screen.getByRole('textbox', { name: 'Describe the building plan' }),
      'Create a compact two-bedroom apartment.',
    )
    await user.click(screen.getByRole('button', { name: 'Generate plan draft' }))

    expect(await screen.findByText('What outside width and depth should I use?')).toBeInTheDocument()
    expect(api.getCreateDraftBody()).toMatchObject({
      name: 'Apartment layout',
      brief: 'Create a compact two-bedroom apartment.',
      provider_id: 'ollama',
      inference_policy: 'LOCAL_ONLY',
    })
    expect(screen.getByLabelText('Answer the plan question')).toBeInTheDocument()

    await user.type(screen.getByLabelText('Answer the plan question'), '10 m by 8 m.')
    await user.click(screen.getByRole('button', { name: 'Continue' }))
    expect(await screen.findByRole('progressbar', { name: 'Waiting to start' })).toBeInTheDocument()
    expect(screen.getByText('Drafting your plan…')).toBeInTheDocument()
    expect(await screen.findByRole('heading', { name: 'Review your floor plan' })).toBeInTheDocument()
    expect(screen.queryByRole('progressbar')).not.toBeInTheDocument()
    expect(screen.getByText('10000 × 8000 mm · 2 rooms')).toBeInTheDocument()
    expect(screen.getByText(/Assumptions: Assumed a compact layout/)).toBeInTheDocument()
    expect(screen.getByText(/do not certify building-code/)).toBeInTheDocument()
    expect(api.getDraftAnswer()).toBe('10 m by 8 m.')
    expect(screen.getByRole('combobox', { name: 'Project' })).toBeDisabled()

    await user.click(screen.getByRole('button', { name: 'Accept as revision 01' }))
    await screen.findByRole('textbox', { name: 'Describe a drawing change' })
    expect(screen.getByRole('combobox', { name: 'Project' })).toHaveTextContent('Test Restaurant')
    expect(screen.getByRole('combobox', { name: 'Preview revision' })).toHaveTextContent('Revision 01 — active')
    expect(api.fetchMock).toHaveBeenCalledWith(
      '/api/drafts/2705db88-4e8d-4c54-823f-b15e6ea2a1ad/accept',
      expect.objectContaining({ method: 'POST' }),
    )
  })

  it('creates local-only project from selected JSON, polls a run, previews, exports and restores revisions', async () => {
    const user = userEvent.setup()
    const api = setupApi()
    render(<App />)

    await screen.findByRole('heading', { name: 'New building plan' })
    await user.click(screen.getByRole('button', { name: 'Import JSON' }))
    await user.type(screen.getByLabelText('Plan name'), 'Test Restaurant')
    await user.upload(
      screen.getByLabelText('Drawing JSON'),
      new File(['{"schema_version":"1.0","units":"mm"}'], 'drawing.json', {
        type: 'application/json',
      }),
    )
    await user.upload(
      screen.getByLabelText('Requirements JSON'),
      new File(['{"width_mm":12000,"height_mm":9000}'], 'requirements.json', {
        type: 'application/json',
      }),
    )

    await user.click(screen.getByRole('button', { name: 'Create workspace' }))
    await screen.findByRole('textbox', { name: 'Describe a drawing change' })
    const createBody = api.getCreateBody()
    expect(createBody).toMatchObject({
      name: 'Test Restaurant',
      inference_policy: 'LOCAL_ONLY',
      drawing: { schema_version: '1.0', units: 'mm' },
      requirements: { width_mm: 12000, height_mm: 9000 },
    })
    const providerSelect = screen.getByRole('combobox', { name: 'Configured provider' })
    expect(providerSelect).toHaveTextContent('ollama · local-test-model')
    await user.click(providerSelect)
    expect(await screen.findByRole('option', { name: /ollama/ })).toBeInTheDocument()
    expect(screen.queryByRole('option', { name: /anthropic/ })).toBeNull()
    await user.keyboard('{Escape}')

    const history = screen.getByRole('list', { name: 'Conversation history' })
    expect(within(history).getByText('Move the entrance door.')).toBeInTheDocument()
    expect(within(history).getByText('Room · DINING')).toBeInTheDocument()
    expect(within(history).queryByText(/Referenced drawing entities/)).toBeNull()

    await user.click(await screen.findByRole('checkbox', { name: 'Reference Door · door_entrance' }))
    expect(screen.getByRole('checkbox', { name: 'Reference Door · door_entrance' })).toHaveAttribute(
      'aria-checked',
      'true',
    )
    expect(screen.getByRole('button', { name: 'Remove reference Door · door_entrance' })).toBeInTheDocument()
    await user.click(screen.getByRole('checkbox', { name: 'Reference Room · DINING' }))
    await user.click(screen.getByRole('button', { name: 'Remove reference Room · DINING' }))

    await user.type(
      screen.getByRole('textbox', { name: 'Describe a drawing change' }),
      'Move the entrance door 200 mm.',
    )
    await user.click(screen.getByRole('button', { name: 'Generate revision' }))

    await screen.findByText('succeeded')
    const revisionSelect = screen.getByRole('combobox', { name: 'Preview revision' })
    await waitFor(() => expect(revisionSelect).toHaveTextContent('Revision 02 — active'))
    expect(screen.queryByRole('button', { name: /Remove reference/ })).toBeNull()
    expect(screen.getByText('Review the door clearance.')).toBeInTheDocument()
    expect(screen.getByRole('img', { name: /Generated 2D building floor plan/ })).toHaveAttribute(
      'src',
      `/api/revisions/${secondRevisionId}/preview`,
    )
    expect(screen.getByRole('link', { name: 'Download DXF' })).toHaveAttribute(
      'href',
      `/api/revisions/${secondRevisionId}/export?format=dxf`,
    )
    expect(api.fetchMock).toHaveBeenCalledWith(
      `/api/projects/${projectId}/generate`,
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({
          prompt: 'Move the entrance door 200 mm.',
          base_revision_id: firstRevisionId,
          provider_id: 'ollama',
          references: ['door_entrance'],
        }),
      }),
    )

    await user.click(revisionSelect)
    await user.click(await screen.findByRole('option', { name: 'Revision 01' }))
    expect(screen.getByRole('button', { name: 'Generate revision' })).toBeDisabled()
    expect(screen.getByText(/Restore it before generating changes/)).toBeInTheDocument()
    expect(screen.queryByRole('checkbox', { name: /Reference Door/ })).toBeNull()
    await user.click(screen.getByRole('button', { name: 'Restore this revision' }))
    await waitFor(() => expect(revisionSelect).toHaveTextContent('Revision 01 — active'))
    expect(api.getRestoreBody()).toEqual({
      revision_id: firstRevisionId,
      base_revision_id: secondRevisionId,
    })

    await user.click(screen.getByRole('button', { name: 'Inspect entity properties' }))
    await user.click(screen.getByRole('button', { name: 'Inspect Door · door_entrance' }))
    await screen.findByLabelText('Entity properties')
    const offsetField = screen.getByRole('spinbutton', { name: 'Offset (mm)' })
    await user.clear(offsetField)
    await user.type(offsetField, '4800')
    await user.click(screen.getByRole('button', { name: 'Save revision' }))
    await waitFor(() => expect(screen.getByRole('combobox', { name: 'Preview revision' })).toHaveTextContent('Revision 02 — active'))
    expect(api.getEditBody()).toMatchObject({
      base_revision_id: firstRevisionId,
      batch: {
        operations: [{
          action: 'update',
          entity_type: 'door',
          entity: { id: 'door_entrance', offset_mm: 4800, width_mm: 1000 },
        }],
      },
    })
  })

  it('reports invalid local JSON without posting file data', async () => {
    const user = userEvent.setup()
    const api = setupApi()
    render(<App />)

    await screen.findByRole('heading', { name: 'New building plan' })
    await user.click(screen.getByRole('button', { name: 'Import JSON' }))
    await user.type(screen.getByLabelText('Plan name'), 'Bad input')
    await user.upload(
      screen.getByLabelText('Drawing JSON'),
      new File(['{broken'], 'drawing.json', { type: 'application/json' }),
    )
    await user.upload(
      screen.getByLabelText('Requirements JSON'),
      new File(['{}'], 'requirements.json', { type: 'application/json' }),
    )
    await user.click(screen.getByRole('button', { name: 'Create workspace' }))

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The selected drawing file is not valid JSON.',
    )
    expect(api.fetchMock).not.toHaveBeenCalledWith('/api/projects', expect.objectContaining({
      method: 'POST',
    }))
  })

  it('requires explicit cloud authorization before exposing a cloud provider', async () => {
    const user = userEvent.setup()
    const api = setupApi()
    render(<App />)

    await screen.findByRole('heading', { name: 'New building plan' })
    await user.click(screen.getByRole('button', { name: 'Import JSON' }))
    await user.type(screen.getByLabelText('Plan name'), 'Authorized plan')
    await user.upload(
      screen.getByLabelText('Drawing JSON'),
      new File(['{"schema_version":"1.0"}'], 'drawing.json', { type: 'application/json' }),
    )
    await user.upload(
      screen.getByLabelText('Requirements JSON'),
      new File(['{"width_mm":12000}'], 'requirements.json', { type: 'application/json' }),
    )
    await user.click(
      screen.getByRole('checkbox', {
        name: 'I explicitly authorize cloud inference for this project',
      }),
    )
    await user.click(screen.getByRole('button', { name: 'Create workspace' }))
    const providerSelect = await screen.findByRole('combobox', { name: 'Configured provider' })

    expect(api.getCreateBody()).toMatchObject({ inference_policy: 'CLOUD_ALLOWED' })
    await user.click(providerSelect)
    expect(await screen.findByRole('option', { name: /anthropic/ })).toBeInTheDocument()
    await user.keyboard('{Escape}')
    expect(screen.getByText(/Cloud inference is authorized/)).toBeInTheDocument()
  })

  it('switches between light, dark and system themes and remembers the choice', async () => {
    const user = userEvent.setup()
    setupApi()
    render(<App />)

    await screen.findByRole('heading', { name: 'New building plan' })
    expect(document.documentElement.dataset.appearance).toBe('light')

    await user.click(screen.getByRole('button', { name: 'Color theme' }))
    await user.click(await screen.findByRole('menuitemradio', { name: 'Dark' }))
    expect(document.documentElement.dataset.appearance).toBe('dark')
    expect(window.localStorage.getItem('draftforge.appearance')).toBe('dark')

    await user.click(screen.getByRole('button', { name: 'Color theme' }))
    await user.click(await screen.findByRole('menuitemradio', { name: 'Follow system' }))
    expect(document.documentElement.dataset.appearance).toBe('light')
    expect(window.localStorage.getItem('draftforge.appearance')).toBe('system')
  })
})
