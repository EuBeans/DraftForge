import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from './App'

const projectId = 'c3ce1c4d-6a48-4e12-ae30-d5ea48593ea2'
const firstRevisionId = 'e12526b4-e8b2-4c8b-9d06-b31267afca13'
const secondRevisionId = 'ff73e93c-d352-41d9-a08d-1223e64a1f2c'
const thirdRevisionId = 'a5981f40-8cd2-4132-a05a-b52b46b52e45'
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
  events: string[] = [],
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
      ...events.map((content) => ({ role: 'assistant', content, run_id: null, created_at: createdAt })),
    ],
  }
}

function setupApi({ draftFlow = false, failDraft = false, initiallyCreated = false, failCatalogOnce = false, failEditOnce = false, staleEditOnce = false, holdEdit = false, noTransform = false, initialHistory = false, failNavigateOnce = false, failHistoryOnce = false, clarifyRun = false }: {
  draftFlow?: boolean
  failDraft?: boolean
  initiallyCreated?: boolean
  failCatalogOnce?: boolean
  failEditOnce?: boolean
  staleEditOnce?: boolean
  holdEdit?: boolean
  noTransform?: boolean
  initialHistory?: boolean
  failNavigateOnce?: boolean
  failHistoryOnce?: boolean
  clarifyRun?: boolean
} = {}) {
  let created = initiallyCreated
  let generationStarted = false
  let generationComplete = false
  let draftStatus: 'queued' | 'needs_clarification' | 'review_required' | 'failed' = 'queued'
  let activeRevisionId = initialHistory ? secondRevisionId : firstRevisionId
  let inferencePolicy = 'LOCAL_ONLY'
  let createBody: Record<string, unknown> | null = null
  let createDraftBody: Record<string, unknown> | null = null
  let draftAnswer: string | null = null
  let navigationBody: Record<string, string> | null = null
  let editBody: Record<string, unknown> | null = null
  let catalogRequests = 0
  let editRequests = 0
  let navigationRequests = 0
  let historyRequests = 0
  let releaseHeldEdit: (() => void) | undefined
  const generateBodies: Array<Record<string, unknown>> = []
  let roomPlanBody: Record<string, unknown> | null = null
  const policyBodies: string[] = []

  const firstEntry = {
    id: firstRevisionId,
    label: 'Starting plan',
    created_at: createdAt,
  }
  const secondEntry = {
    id: secondRevisionId,
    label: 'Moved entrance',
    created_at: createdAt,
  }
  let historyEntries = initialHistory ? [firstEntry, secondEntry] : [firstEntry]
  const events: string[] = []
  const usedRevisions = new Set(historyEntries.map((entry) => entry.id))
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
      : status === 'failed'
        ? 'The provider failed; no alternate provider was selected.'
        : 'The candidate passed implemented geometry checks.',
    issues: status === 'failed'
      ? [{
          code: 'provider_error',
          entity_ids: [],
          message: 'OpenAI API quota is exhausted. Check billing, usage, and project limits.',
          severity: 'error',
        }]
      : [],
    candidate: status === 'review_required' ? candidate : null,
    created_at: createdAt,
    updated_at: createdAt,
  })

  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), 'http://localhost')
    const method = init?.method ?? 'GET'

    if (url.pathname === '/api/drafts' && method === 'POST' && draftFlow) {
      createDraftBody = JSON.parse(String(init?.body)) as Record<string, unknown>
      draftStatus = failDraft ? 'failed' : 'needs_clarification'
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
        projects: created ? [makeProject(activeRevisionId, null, inferencePolicy, events)] : [],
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
    if (url.pathname === '/api/catalog/blocks') {
      catalogRequests += 1
      if (failCatalogOnce && catalogRequests === 1) {
        return jsonResponse({ code: 'catalog_unavailable', message: 'Catalog temporarily unavailable.' }, 503)
      }
      return jsonResponse({
        blocks: [{ id: 'sink', category: 'equipment', width_mm: 600, height_mm: 400, seat_count: 0, description: 'Sink' }],
      })
    }
    const selectionMatch = /^\/api\/revisions\/([^/]+)\/selection-map$/.exec(url.pathname)
    if (selectionMatch) {
      return jsonResponse({
        revision_id: selectionMatch[1],
        view_box: [1000, 700],
        ...(noTransform ? {} : { model_to_svg: [0.05, 0, 0, -0.05, 100, 650] }),
        entities: [
          { id: 'room_dining', kind: 'room', label: 'DINING', outline: [[100, 100], [900, 100], [900, 400], [100, 400]] },
          { id: 'door_entrance', kind: 'door', label: 'door_entrance', outline: [[400, 600], [460, 600], [400, 540]] },
          { id: 'fixture_table', kind: 'block', label: 'table_4', outline: [[190, 540], [210, 540], [210, 560], [190, 560]] },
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
          blocks: [{ id: 'fixture_table', block_id: 'table_4', position: [2000, 2000], rotation_deg: 90, room_id: 'room_dining' }],
          custom_fixtures: [],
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
      generateBodies.push(JSON.parse(String(init?.body)) as Record<string, unknown>)
      generationStarted = true
      generationComplete = false
      return jsonResponse(initialRun, 202)
    }
    if (url.pathname === `/api/projects/${projectId}/room-plan` && method === 'POST') {
      roomPlanBody = JSON.parse(String(init?.body)) as Record<string, unknown>
      const room = roomPlanBody.room as { name: string; size_mm: number }
      const operations = [{ action: 'create', entity_type: 'room', entity: { id: 'room_toilet', name: room.name, min: [200, 4900], max: [11800, 5400] } }]
      return jsonResponse(room.size_mm > 2000
        ? { room_id: 'room_toilet', operations, moved_ids: [], unplaced_ids: ['fixture_table'], valid: false,
            issues: [{ code: 'block_room', entity_ids: ['fixture_table'], message: 'fixture_table no longer fits in DINING', severity: 'error' }] }
        : { room_id: 'room_toilet', operations, moved_ids: ['fixture_table'], unplaced_ids: [], valid: true, issues: [] })
    }
    if (url.pathname === `/api/runs/${runId}` && clarifyRun && generateBodies.length === 1) {
      generationComplete = true
      return jsonResponse({
        ...initialRun,
        status: 'needs_clarification',
        summary: 'Seat count is fixed at 24. How should I add tables?',
        issues: [
          { code: 'answer_option', entity_ids: [], message: 'Raise the seat count to 32', severity: 'option' },
          { code: 'answer_option', entity_ids: [], message: 'Swap tables for larger ones', severity: 'option' },
        ],
      })
    }
    if (url.pathname === `/api/runs/${runId}`) {
      generationComplete = true
      activeRevisionId = secondRevisionId
      usedRevisions.add(secondRevisionId)
      historyEntries = [firstEntry, secondEntry]
      return jsonResponse(succeededRun)
    }
    if (url.pathname === `/api/projects/${projectId}/history/navigate` && method === 'POST') {
      navigationRequests += 1
      navigationBody = JSON.parse(String(init?.body)) as Record<string, string>
      if (failNavigateOnce && navigationRequests === 1) {
        return jsonResponse({ code: 'storage_error', message: 'History temporarily unavailable.' }, 503)
      }
      if (navigationBody.base_revision_id !== activeRevisionId) {
        return jsonResponse({ code: 'stale_revision', message: 'The drawing changed. Reload and try again.' }, 409)
      }
      if (!historyEntries.some((entry) => entry.id === navigationBody?.entry_id)) {
        return jsonResponse({ code: 'history_changed', message: 'The drawing history changed.' }, 409)
      }
      const ids = historyEntries.map((entry) => entry.id)
      const from = ids.indexOf(activeRevisionId)
      const to = ids.indexOf(navigationBody.entry_id)
      const label = historyEntries[to < from ? from : to].label
      events.push(`${to < from ? 'Undid' : 'Redid'}: ${label}`)
      activeRevisionId = navigationBody.entry_id
      return jsonResponse(makeProject(activeRevisionId, null, inferencePolicy, events))
    }
    if (url.pathname === `/api/projects/${projectId}/edits` && method === 'POST') {
      editBody = JSON.parse(String(init?.body)) as Record<string, unknown>
      editRequests += 1
      if (holdEdit) await new Promise<void>((resolve) => { releaseHeldEdit = resolve })
      if (staleEditOnce && editRequests === 1) {
        return jsonResponse({ code: 'stale_revision', message: 'The drawing changed. Reload and try again.' }, 409)
      }
      if (failEditOnce && editRequests === 1) {
        return jsonResponse({
          code: 'drawing_invalid',
          message: 'The manual edit failed geometry or requirement checks.',
          details: [{ code: 'collision', entity_ids: ['fixture_table'], message: 'Fixture overlaps another fixture' }],
        }, 422)
      }
      if (JSON.stringify(editBody).includes('"offset_mm":12000')) {
        return jsonResponse({
          code: 'drawing_invalid',
          message: 'The manual edit failed geometry or requirement checks.',
          details: [{ code: 'opening_length', entity_ids: ['door_entrance'], message: 'Opening exceeds host length' }],
        }, 422)
      }
      const currentIndex = historyEntries.findIndex((entry) => entry.id === activeRevisionId)
      activeRevisionId = usedRevisions.has(secondRevisionId) ? thirdRevisionId : secondRevisionId
      usedRevisions.add(activeRevisionId)
      historyEntries = [
        ...historyEntries.slice(0, currentIndex + 1),
        { id: activeRevisionId, label: 'Manual edit', created_at: createdAt },
      ]
      events.push('Manual edit')
      return jsonResponse(makeProject(activeRevisionId, null, inferencePolicy, events))
    }
    if (url.pathname === `/api/projects/${projectId}/inference-policy` && method === 'POST') {
      const body = JSON.parse(String(init?.body)) as { inference_policy: string }
      policyBodies.push(body.inference_policy)
      inferencePolicy = body.inference_policy
      return jsonResponse(makeProject(activeRevisionId, null, inferencePolicy, events))
    }
    if (url.pathname === `/api/projects/${projectId}/history`) {
      historyRequests += 1
      if (failHistoryOnce && historyRequests === 1) {
        return jsonResponse({ code: 'storage_error', message: 'History could not be loaded.' }, 503)
      }
      return jsonResponse({ current_id: activeRevisionId, entries: historyEntries })
    }
    if (url.pathname === `/api/projects/${projectId}`) {
      const activeRun = generationStarted && !generationComplete ? initialRun : null
      return jsonResponse(makeProject(activeRevisionId, activeRun, inferencePolicy, events))
    }

    throw new Error(`Unexpected request: ${method} ${url.pathname}`)
  })

  vi.stubGlobal('fetch', fetchMock)
  return {
    fetchMock,
    getCreateBody: () => createBody,
    getCreateDraftBody: () => createDraftBody,
    getDraftAnswer: () => draftAnswer,
    getNavigationBody: () => navigationBody,
    getNavigationRequests: () => navigationRequests,
    getEditBody: () => editBody,
    getEditRequests: () => editRequests,
    getGenerateBodies: () => generateBodies,
    getRoomPlanBody: () => roomPlanBody,
    getPolicyBodies: () => policyBodies,
    releaseEdit: () => {
      if (!releaseHeldEdit) throw new Error('No edit is waiting.')
      releaseHeldEdit()
    },
  }
}

afterEach(() => {
  cleanup()
  window.localStorage.clear()
  vi.unstubAllGlobals()
})

describe('DraftForge workspace', () => {
  it('places a custom fixture on the plan through the validated edit endpoint', async () => {
    const user = userEvent.setup()
    const api = setupApi({ initiallyCreated: true })
    render(<App />)

    await screen.findByRole('textbox', { name: 'Describe a drawing change' })
    const addItem = await screen.findByRole('button', { name: 'Exact' })
    await waitFor(() => expect(addItem).toBeEnabled())
    await user.click(addItem)
    await user.type(screen.getByRole('textbox', { name: 'Fixture name' }), 'Service counter')
    await user.click(screen.getByRole('button', { name: 'Place on plan' }))

    const svg = screen.getByRole('group', { name: 'Selectable drawing entities' })
    vi.spyOn(svg, 'getBoundingClientRect').mockReturnValue({
      left: 0, top: 0, right: 1000, bottom: 700, width: 1000, height: 700, x: 0, y: 0, toJSON: () => ({}),
    })
    fireEvent.click(svg, { clientX: 500, clientY: 350 })

    await waitFor(() => expect(api.getEditRequests()).toBe(1))
    expect(api.getEditBody()).toMatchObject({
      batch: {
        operations: [{
          action: 'create',
          entity_type: 'custom_fixture',
          entity: { name: 'Service counter', width_mm: 1200, depth_mm: 700, position: [8000, 6000] },
        }],
      },
    })
  })

  it('creates an orthogonal L-shaped room from typed outline vertices', async () => {
    const user = userEvent.setup()
    const api = setupApi({ initiallyCreated: true })
    render(<App />)

    await screen.findByRole('textbox', { name: 'Describe a drawing change' })
    const addItem = await screen.findByRole('button', { name: 'Exact' })
    await waitFor(() => expect(addItem).toBeEnabled())
    await user.click(addItem)
    await user.click(screen.getByRole('combobox', { name: 'Drawing item type' }))
    await user.click(await screen.findByRole('option', { name: 'Room' }))
    await user.type(screen.getByRole('textbox', { name: 'Room name' }), 'L-shaped kitchen')
    await user.type(
      screen.getByRole('textbox', { name: 'Orthogonal outline vertices (optional)' }),
      '200,200; 5000,200; 5000,2000; 2000,2000; 2000,5000; 200,5000',
    )
    await user.click(screen.getByRole('button', { name: 'Add item' }))

    await waitFor(() => expect(api.getEditRequests()).toBe(1))
    expect(api.getEditBody()).toMatchObject({
      batch: {
        operations: [{
          action: 'create',
          entity_type: 'room',
          entity: {
            name: 'L-shaped kitchen',
            min: [200, 200],
            max: [5000, 5000],
            outline: [[200, 200], [5000, 200], [5000, 2000], [2000, 2000], [2000, 5000], [200, 5000]],
          },
        }],
      },
    })
  })

  it('creates an independent dimension from two canvas points', async () => {
    const user = userEvent.setup()
    const api = setupApi({ initiallyCreated: true })
    render(<App />)

    const dimension = await screen.findByRole('button', { name: 'Measure' })
    await waitFor(() => expect(dimension).toBeEnabled())
    await user.click(dimension)
    const svg = screen.getByRole('group', { name: 'Selectable drawing entities' })
    vi.spyOn(svg, 'getBoundingClientRect').mockReturnValue({
      left: 0, top: 0, right: 1000, bottom: 700, width: 1000, height: 700, x: 0, y: 0, toJSON: () => ({}),
    })
    const dimensionLayer = svg.querySelector('rect')
    expect(dimensionLayer).not.toBeNull()
    fireEvent.pointerDown(dimensionLayer!, { pointerId: 1, button: 0, clientX: 300, clientY: 350 })
    fireEvent.pointerUp(dimensionLayer!, { pointerId: 1, button: 0, clientX: 300, clientY: 350 })
    // Nearly horizontal: the second point straightens onto the first point's Y.
    fireEvent.pointerDown(dimensionLayer!, { pointerId: 2, button: 0, clientX: 500, clientY: 352 })

    await waitFor(() => expect(api.getEditRequests()).toBe(1))
    expect(api.getEditBody()).toMatchObject({
      batch: {
        operations: [{
          action: 'create',
          entity_type: 'dimension',
          entity: { start: [4000, 6000], end: [8000, 6000], offset_mm: 500 },
        }],
      },
    })
  })

  it('draws a named rectangular fixture by dragging on the canvas', async () => {
    const user = userEvent.setup()
    const api = setupApi({ initiallyCreated: true })
    render(<App />)

    const draw = await screen.findByRole('button', { name: 'Box' })
    await waitFor(() => expect(draw).toBeEnabled())
    await user.click(draw)
    const svg = screen.getByRole('group', { name: 'Selectable drawing entities' })
    vi.spyOn(svg, 'getBoundingClientRect').mockReturnValue({
      left: 0, top: 0, right: 1000, bottom: 700, width: 1000, height: 700, x: 0, y: 0, toJSON: () => ({}),
    })
    const surface = svg.querySelector('.sketch-tool__surface')!
    fireEvent.pointerDown(surface, { pointerId: 1, button: 0, clientX: 300, clientY: 350 })
    fireEvent.pointerMove(surface, { pointerId: 1, button: 0, clientX: 340, clientY: 330 })
    expect(screen.getByText('800 × 400 mm')).toBeInTheDocument()
    fireEvent.pointerUp(surface, { pointerId: 1, button: 0, clientX: 340, clientY: 330 })

    const name = await screen.findByRole('textbox', { name: 'Fixture name' })
    expect(name).toHaveFocus()
    await user.click(screen.getByRole('radio', { name: 'Equipment' }))
    await user.type(name, 'Prep table{Enter}')

    await waitFor(() => expect(api.getEditRequests()).toBe(1))
    const operation = (api.getEditBody() as { batch: { operations: Array<Record<string, unknown>> } }).batch.operations[0]
    expect(operation).toMatchObject({
      action: 'create',
      entity_type: 'custom_fixture',
      entity: { name: 'Prep table', category: 'equipment', width_mm: 800, depth_mm: 400, position: [4400, 6200], rotation_deg: 0 },
    })
    expect(operation.entity).not.toHaveProperty('shape')
    await waitFor(() => expect(screen.queryByRole('textbox', { name: 'Fixture name' })).not.toBeInTheDocument())
    expect(screen.getByRole('button', { name: 'Box' })).toHaveAttribute('aria-pressed', 'true')
  })

  it('draws a round fixture from its centre outward', async () => {
    const user = userEvent.setup()
    const api = setupApi({ initiallyCreated: true })
    render(<App />)

    const draw = await screen.findByRole('button', { name: 'Round' })
    await waitFor(() => expect(draw).toBeEnabled())
    await user.click(draw)
    const svg = screen.getByRole('group', { name: 'Selectable drawing entities' })
    vi.spyOn(svg, 'getBoundingClientRect').mockReturnValue({
      left: 0, top: 0, right: 1000, bottom: 700, width: 1000, height: 700, x: 0, y: 0, toJSON: () => ({}),
    })
    const surface = svg.querySelector('.sketch-tool__surface')!
    fireEvent.pointerDown(surface, { pointerId: 1, button: 0, clientX: 300, clientY: 350 })
    fireEvent.pointerMove(surface, { pointerId: 1, button: 0, clientX: 322.5, clientY: 350 })
    fireEvent.pointerUp(surface, { pointerId: 1, button: 0, clientX: 322.5, clientY: 350 })

    await user.type(await screen.findByRole('textbox', { name: 'Fixture name' }), 'Round table{Enter}')
    await waitFor(() => expect(api.getEditRequests()).toBe(1))
    expect(api.getEditBody()).toMatchObject({
      batch: { operations: [{
        entity_type: 'custom_fixture',
        entity: { name: 'Round table', shape: 'circle', width_mm: 900, depth_mm: 900, position: [4000, 6000] },
      }] },
    })
  })

  it('starts a blank plan as four outside walls with the wall tool ready', async () => {
    const user = userEvent.setup()
    const api = setupApi()
    render(<App />)

    await screen.findByRole('heading', { name: 'New building plan' })
    await user.click(screen.getByRole('button', { name: 'Blank plan' }))
    await user.type(screen.getByLabelText('Plan name'), 'Corner cafe')
    await user.click(screen.getByRole('button', { name: '18 × 12 m' }))
    await user.click(screen.getByRole('button', { name: 'Create blank plan' }))

    await waitFor(() => expect(api.getCreateBody()).not.toBeNull())
    const body = api.getCreateBody() as { name: string; inference_policy: string; drawing: { boundary: unknown; walls: unknown[]; rooms: unknown[] } }
    expect(body).toMatchObject({ name: 'Corner cafe', inference_policy: 'LOCAL_ONLY' })
    expect(body.drawing.boundary).toEqual({ width_mm: 18000, height_mm: 12000 })
    expect(body.drawing.walls).toHaveLength(4)
    expect(body.drawing.rooms).toEqual([])
    const wall = await screen.findByRole('button', { name: 'Wall' })
    await waitFor(() => expect(wall).toHaveAttribute('aria-pressed', 'true'))
  })

  it('names a clicked space as a labelled room from the R shortcut', async () => {
    const user = userEvent.setup()
    const api = setupApi({ initiallyCreated: true })
    render(<App />)

    const room = await screen.findByRole('button', { name: 'Room' })
    await waitFor(() => expect(room).toBeEnabled())
    await user.keyboard('r')
    expect(room).toHaveAttribute('aria-pressed', 'true')
    const svg = screen.getByRole('group', { name: 'Selectable drawing entities' })
    vi.spyOn(svg, 'getBoundingClientRect').mockReturnValue({
      left: 0, top: 0, right: 1000, bottom: 700, width: 1000, height: 700, x: 0, y: 0, toJSON: () => ({}),
    })
    const surface = svg.querySelector('.sketch-tool__surface')!
    fireEvent.pointerMove(surface, { clientX: 250, clientY: 300 })
    expect(screen.getByText('12000 × 8800 mm')).toBeInTheDocument()
    fireEvent.click(surface, { clientX: 250, clientY: 300 })

    await user.type(await screen.findByRole('textbox', { name: 'Room name' }), 'Bar{Enter}')
    await waitFor(() => expect(api.getEditRequests()).toBe(1))
    const operations = (api.getEditBody() as { batch: { operations: Array<Record<string, unknown>> } }).batch.operations
    expect(operations).toMatchObject([
      { action: 'create', entity_type: 'room', entity: { name: 'Bar', min: [0, 200], max: [12000, 9000] } },
      { action: 'create', entity_type: 'annotation', entity: { text: 'Bar', position: [6000, 4600] } },
    ])
  })

  it('splits a new room off a clicked room with the shared planner, or hands a blocked one to the AI', async () => {
    const user = userEvent.setup()
    const api = setupApi({ initiallyCreated: true })
    render(<App />)

    const room = await screen.findByRole('button', { name: 'Room' })
    await waitFor(() => expect(room).toBeEnabled())
    await user.keyboard('r')
    const svg = screen.getByRole('group', { name: 'Selectable drawing entities' })
    vi.spyOn(svg, 'getBoundingClientRect').mockReturnValue({
      left: 0, top: 0, right: 1000, bottom: 700, width: 1000, height: 700, x: 0, y: 0, toJSON: () => ({}),
    })
    const surface = svg.querySelector('.sketch-tool__surface')!
    // Model (6000, 4900): 500 mm below the dining room's north edge.
    fireEvent.pointerMove(surface, { clientX: 400, clientY: 405 })
    expect(screen.getByText('New room · 500 mm off the north of DINING')).toBeInTheDocument()
    fireEvent.click(surface, { clientX: 400, clientY: 405 })

    const form = await screen.findByRole('form', { name: 'Split a new room' })
    await user.click(within(form).getByRole('button', { name: 'toilet' }))
    await within(form).findByText('Fits. Moves 1 fixture (fixture_table) to make room.')
    expect(api.getRoomPlanBody()).toMatchObject({
      base_revision_id: firstRevisionId,
      room: { host_room_id: 'room_dining', name: 'TOILET', side: 'north', size_mm: 500 },
    })
    const depth = within(form).getByRole('spinbutton', { name: 'Room depth in millimetres' })
    await user.clear(depth)
    await user.type(depth, '3000')
    await user.click(await within(form).findByRole('button', { name: /Ask AI to make it fit/ }))
    await waitFor(() => expect(api.getGenerateBodies()).toHaveLength(1))
    expect(String(api.getGenerateBodies()[0].prompt)).toContain('fixture_table no longer fits in DINING')
    expect(screen.queryByRole('form', { name: 'Split a new room' })).toBeNull()
    expect(api.getEditRequests()).toBe(0)
  })

  it('commits a planned room split through the validated edit endpoint', async () => {
    const user = userEvent.setup()
    const api = setupApi({ initiallyCreated: true })
    render(<App />)

    const room = await screen.findByRole('button', { name: 'Room' })
    await waitFor(() => expect(room).toBeEnabled())
    await user.keyboard('r')
    const svg = screen.getByRole('group', { name: 'Selectable drawing entities' })
    vi.spyOn(svg, 'getBoundingClientRect').mockReturnValue({
      left: 0, top: 0, right: 1000, bottom: 700, width: 1000, height: 700, x: 0, y: 0, toJSON: () => ({}),
    })
    fireEvent.click(svg.querySelector('.sketch-tool__surface')!, { clientX: 400, clientY: 405 })
    const form = await screen.findByRole('form', { name: 'Split a new room' })
    await user.type(within(form).getByRole('textbox', { name: 'Room name' }), 'STORE')
    await within(form).findByText(/^Fits\./)
    await user.click(within(form).getByRole('button', { name: 'Add room' }))
    await waitFor(() => expect(api.getEditRequests()).toBe(1))
    expect(api.getEditBody()).toMatchObject({
      batch: { operations: [{ action: 'create', entity_type: 'room', entity: { id: 'room_toilet', name: 'STORE' } }] },
    })
  })

  it('answers an AI question with one click and keeps its context', async () => {
    const user = userEvent.setup()
    const api = setupApi({ initiallyCreated: true, clarifyRun: true })
    render(<App />)

    const composer = await screen.findByRole('textbox', { name: 'Describe a drawing change' })
    await waitFor(() => expect(screen.getByRole('button', { name: 'Room' })).toBeEnabled())
    await user.type(composer, 'Add more tables{Enter}')
    const answers = await screen.findByRole('group', { name: 'Answer the question' })
    expect(screen.getByText('Seat count is fixed at 24. How should I add tables?')).toBeInTheDocument()
    expect(screen.queryByText(/warning/)).toBeNull()
    await user.click(within(answers).getByRole('button', { name: 'Raise the seat count to 32' }))
    await waitFor(() => expect(api.getGenerateBodies()).toHaveLength(2))
    expect(api.getGenerateBodies()[1].prompt).toBe(
      'You asked: Seat count is fixed at 24. How should I add tables?\nMy answer: Raise the seat count to 32')
  })

  it('answers an AI question in its own words from the question card', async () => {
    const user = userEvent.setup()
    const api = setupApi({ initiallyCreated: true, clarifyRun: true })
    render(<App />)

    const composer = await screen.findByRole('textbox', { name: 'Describe a drawing change' })
    await waitFor(() => expect(screen.getByRole('button', { name: 'Room' })).toBeEnabled())
    await user.type(composer, 'Add more tables{Enter}')
    const answer = await screen.findByRole('textbox', { name: 'Your own answer' })
    await user.type(answer, 'Use two-tops along the window{Enter}')
    await waitFor(() => expect(api.getGenerateBodies()).toHaveLength(2))
    expect(api.getGenerateBodies()[1].prompt).toBe(
      'You asked: Seat count is fixed at 24. How should I add tables?\nMy answer: Use two-tops along the window')
  })

  it('adds a default door where a wall is clicked', async () => {
    const user = userEvent.setup()
    const api = setupApi({ initiallyCreated: true })
    render(<App />)

    const door = await screen.findByRole('button', { name: 'Door' })
    await waitFor(() => expect(door).toBeEnabled())
    await user.click(door)
    const svg = screen.getByRole('group', { name: 'Selectable drawing entities' })
    vi.spyOn(svg, 'getBoundingClientRect').mockReturnValue({
      left: 0, top: 0, right: 1000, bottom: 700, width: 1000, height: 700, x: 0, y: 0, toJSON: () => ({}),
    })
    fireEvent.click(svg.querySelector('.sketch-tool__surface')!, { clientX: 250, clientY: 645 })

    await waitFor(() => expect(api.getEditRequests()).toBe(1))
    expect((api.getEditBody() as { batch: { operations: unknown[] } }).batch.operations).toMatchObject([
      { action: 'create', entity_type: 'door', entity: { wall_id: 'wall_s', offset_mm: 2550, width_mm: 900, swing: 'left_in' } },
    ])
  })

  it('removes the hovered fixture with the Delete key', async () => {
    const api = setupApi({ initiallyCreated: true })
    render(<App />)

    const move = await screen.findByRole('button', { name: 'Move' })
    await waitFor(() => expect(move).toBeEnabled())
    fireEvent.click(move)
    const fixture = screen.getByRole('button', { name: 'Move Fixture · fixture_table' })
    fireEvent.pointerEnter(fixture)
    fireEvent.keyDown(window, { key: 'Delete' })

    await waitFor(() => expect(api.getEditRequests()).toBe(1))
    expect(api.getEditBody()).toMatchObject({
      batch: { operations: [{ action: 'delete', entity_type: 'block', id: 'fixture_table' }] },
    })
  })

  it('retries the component catalog and places by keyboard coordinates through validated edits', async () => {
    const user = userEvent.setup()
    const api = setupApi({ initiallyCreated: true, failCatalogOnce: true, failEditOnce: true })
    render(<App />)

    await screen.findByRole('textbox', { name: 'Describe a drawing change' })
    const components = await screen.findByRole('button', { name: 'Library' })
    await waitFor(() => expect(components).toBeEnabled())
    await user.click(screen.getByRole('button', { name: 'Zoom in' }))
    await user.click(components)
    expect(await screen.findByRole('alert')).toHaveTextContent('Catalog temporarily unavailable.')
    await user.click(screen.getByRole('button', { name: 'Retry' }))
    const sink = await screen.findByRole('button', { name: 'Place Sink' })
    sink.focus()
    await user.keyboard('{Enter}')
    expect(screen.getByLabelText('Place component')).toHaveFocus()
    await user.click(screen.getByText('Enter coordinates instead'))
    await user.type(screen.getByRole('spinbutton', { name: 'X (mm)' }), '1300')
    await user.type(screen.getByRole('spinbutton', { name: 'Y (mm)' }), '1400')
    await user.click(screen.getByRole('button', { name: /^Place$/ }))

    expect(await screen.findByRole('alert')).toHaveTextContent('Fixture overlaps another fixture')
    expect(screen.getByRole('button', { name: 'Undo' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Fit drawing to view' })).toHaveTextContent('120%')
    expect(api.getEditBody()).toMatchObject({
      base_revision_id: firstRevisionId,
      batch: {
        operations: [{
          action: 'create',
          entity_type: 'block',
          entity: { block_id: 'sink', position: [1300, 1400], rotation_deg: 0, room_id: 'room_dining' },
        }],
      },
    })

    await user.click(screen.getByRole('button', { name: /^Place$/ }))
    await waitFor(() => expect(screen.getByRole('img', { name: /Generated 2D building floor plan/ })).toHaveAttribute('src', `/api/revisions/${secondRevisionId}/preview`))
    expect(screen.getByRole('button', { name: 'Fit drawing to view' })).toHaveTextContent('120%')
    await waitFor(() => expect(screen.getByRole('button', { name: 'Undo' })).toBeEnabled())
    await user.click(screen.getByRole('button', { name: 'Undo' }))
    await waitFor(() => expect(screen.getByRole('img', { name: /Generated 2D building floor plan/ })).toHaveAttribute('src', `/api/revisions/${firstRevisionId}/preview`))
    expect(await screen.findByText('Undid: Manual edit')).toBeInTheDocument()
    await waitFor(() => expect(screen.getByRole('button', { name: 'Move' })).toBeEnabled())
    expect(screen.getByRole('button', { name: 'Redo' })).toBeEnabled()
    expect(screen.queryByLabelText('Place component')).not.toBeInTheDocument()
  })

  it('resizes the selected room from a handle and keeps it selected', async () => {
    const user = userEvent.setup()
    const api = setupApi({ initiallyCreated: true })
    render(<App />)

    const edit = await screen.findByRole('button', { name: 'Edit' })
    await waitFor(() => expect(edit).toBeEnabled())
    await user.click(edit)
    await user.click(screen.getByRole('button', { name: /^Inspect .*DINING/ }))
    const handles = await screen.findAllByRole('button', { name: /^Resize DINING, handle/ })
    expect(handles).toHaveLength(8)
    // Handle 5 is the max corner; screen-left shrinks the room by one 10 mm grid step.
    fireEvent.keyDown(handles[4], { key: 'ArrowLeft' })

    await waitFor(() => expect(api.getEditRequests()).toBe(1))
    expect((api.getEditBody() as { batch: { operations: unknown[] } }).batch.operations[0]).toEqual({
      action: 'update', entity_type: 'room', entity: { id: 'room_dining', name: 'DINING', min: [200, 200], max: [11790, 5400] },
    })
    await waitFor(() => expect(screen.getByRole('img', { name: /Generated 2D building floor plan/ })).toHaveAttribute('src', `/api/revisions/${secondRevisionId}/preview`))
    expect(await screen.findAllByRole('button', { name: /^Resize DINING, handle/ })).toHaveLength(8)
    expect(screen.getByLabelText('Entity properties')).toBeInTheDocument()
  })

  it('edits plan rules as a rules-only validated edit', async () => {
    const user = userEvent.setup()
    const api = setupApi({ initiallyCreated: true })
    render(<App />)

    const rules = await screen.findByRole('button', { name: 'Rules' })
    await waitFor(() => expect(rules).toBeEnabled())
    await user.click(rules)
    const dialog = await screen.findByRole('dialog', { name: 'Plan rules' })
    const width = within(dialog).getByRole('textbox', { name: 'Footprint width in millimetres' })
    await user.clear(width)
    await user.type(width, '13000')
    await user.click(within(dialog).getByRole('switch', { name: 'Require an exact seat count' }))
    await user.click(within(dialog).getByRole('button', { name: 'Stop requiring DINING' }))
    await user.click(within(dialog).getByRole('switch', { name: /Fixtures may not overlap/ }))
    await user.click(within(dialog).getByRole('button', { name: 'Save rules' }))

    await waitFor(() => expect(api.getEditRequests()).toBe(1))
    const body = api.getEditBody()!
    expect(body).not.toHaveProperty('batch')
    expect(body.requirements).toMatchObject({
      width_mm: 13000,
      height_mm: 9000,
      seat_count: null,
      required_room_names: [],
      required_door_ids: ['door_entrance'],
      checks: { fixtures_clear_of_each_other: false, rooms_clear_of_walls: false, fixtures_inside_rooms: true },
    })
    await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Plan rules' })).not.toBeInTheDocument())
  })

  it('moves a fixture from its projected position and rejects an opening outside its wall', async () => {
    const user = userEvent.setup()
    const api = setupApi({ initiallyCreated: true })
    render(<App />)

    const move = await screen.findByRole('button', { name: 'Move' })
    await waitFor(() => expect(move).toBeEnabled())
    await user.click(move)
    const svg = screen.getByRole('group', { name: 'Selectable drawing entities' })
    vi.spyOn(svg, 'getBoundingClientRect').mockReturnValue({
      left: 0, top: 0, right: 1000, bottom: 700, width: 1000, height: 700, x: 0, y: 0, toJSON: () => ({}),
    })
    const door = screen.getByRole('button', { name: 'Move Door · door_entrance' })
    fireEvent.pointerDown(door, { pointerId: 1, button: 0, clientX: 350, clientY: 645 })
    fireEvent.pointerMove(door, { pointerId: 1, button: 0, clientX: 750, clientY: 645 })
    fireEvent.pointerUp(door, { pointerId: 1, button: 0, clientX: 750, clientY: 645 })
    expect(screen.getByRole('alert')).toHaveTextContent('The opening must remain within its host wall.')
    expect(api.getEditRequests()).toBe(0)

    const fixture = screen.getByRole('button', { name: 'Move Fixture · fixture_table' })
    fireEvent.pointerDown(fixture, { pointerId: 2, button: 0, clientX: 200, clientY: 550 })
    fireEvent.pointerMove(fixture, { pointerId: 2, button: 0, clientX: 250, clientY: 525 })
    expect(document.querySelector('.drag-preview')).toBeInTheDocument()
    fireEvent.lostPointerCapture(fixture, { pointerId: 2 })
    expect(document.querySelector('.drag-preview')).not.toBeInTheDocument()
    expect(api.getEditRequests()).toBe(0)
    fireEvent.pointerDown(fixture, { pointerId: 3, button: 0, clientX: 200, clientY: 550 })
    fireEvent.pointerMove(fixture, { pointerId: 3, button: 0, clientX: 250, clientY: 525 })
    fireEvent.pointerUp(fixture, { pointerId: 3, button: 0, clientX: 250, clientY: 525 })
    await waitFor(() => expect(api.getEditRequests()).toBe(1))
    expect(api.getEditBody()).toMatchObject({
      base_revision_id: firstRevisionId,
      batch: {
        operations: [{
          action: 'update',
          entity_type: 'block',
          entity: { id: 'fixture_table', position: [3000, 2500], rotation_deg: 90 },
        }],
      },
    })
    await waitFor(() => expect(screen.getByRole('img', { name: /Generated 2D building floor plan/ })).toHaveAttribute('src', `/api/revisions/${secondRevisionId}/preview`))
    const updatedFixture = await screen.findByRole('button', { name: 'Move Fixture · fixture_table' })
    updatedFixture.focus()
    await user.keyboard('{Enter}')
    expect(await screen.findByLabelText('Entity properties')).toBeInTheDocument()
  })

  it('keeps the moved item and drawing overlay on screen while a canvas move saves', async () => {
    const api = setupApi({ initiallyCreated: true, holdEdit: true })
    render(<App />)

    const move = await screen.findByRole('button', { name: 'Move' })
    await waitFor(() => expect(move).toBeEnabled())
    fireEvent.click(move)
    const svg = screen.getByRole('group', { name: 'Selectable drawing entities' })
    vi.spyOn(svg, 'getBoundingClientRect').mockReturnValue({
      left: 0, top: 0, right: 1000, bottom: 700, width: 1000, height: 700, x: 0, y: 0, toJSON: () => ({}),
    })
    const fixture = screen.getByRole('button', { name: 'Move Fixture · fixture_table' })
    fireEvent.pointerDown(fixture, { pointerId: 1, button: 0, clientX: 200, clientY: 550 })
    fireEvent.pointerMove(fixture, { pointerId: 1, button: 0, clientX: 250, clientY: 525 })
    fireEvent.pointerUp(fixture, { pointerId: 1, button: 0, clientX: 250, clientY: 525 })
    await waitFor(() => expect(api.getEditRequests()).toBe(1))

    expect(screen.getByRole('group', { name: 'Selectable drawing entities' })).toBeInTheDocument()
    expect(document.querySelector('.drag-preview[data-pending]')).toBeInTheDocument()
    api.releaseEdit()
    await waitFor(() => expect(document.querySelector('.drag-preview')).not.toBeInTheDocument())
    expect(screen.getByRole('list', { name: 'Conversation history' })).toBeInTheDocument()
  })

  it('disables conflicting workspace actions until a canvas edit finishes', async () => {
    const user = userEvent.setup()
    const api = setupApi({ initiallyCreated: true, initialHistory: true, holdEdit: true })
    render(<App />)

    const composer = await screen.findByRole('textbox', { name: 'Describe a drawing change' })
    await user.type(composer, 'Make a change')
    const components = screen.getByRole('button', { name: 'Library' })
    await waitFor(() => expect(components).toBeEnabled())
    await user.click(components)
    await user.click(await screen.findByRole('button', { name: 'Place Sink' }))
    await user.click(screen.getByText('Enter coordinates instead'))
    await user.type(screen.getByRole('spinbutton', { name: 'X (mm)' }), '1300')
    await user.type(screen.getByRole('spinbutton', { name: 'Y (mm)' }), '1400')
    await user.click(screen.getByRole('button', { name: /^Place$/ }))
    await waitFor(() => expect(api.getEditRequests()).toBe(1))

    expect(screen.getByRole('combobox', { name: 'Project' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Undo' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'New project' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Generate change' })).toBeDisabled()
    expect(composer).toBeDisabled()
    expect(components).toBeDisabled()
    fireEvent.keyDown(document.body, { key: 'z', ctrlKey: true })
    expect(api.getNavigationRequests()).toBe(0)
    api.releaseEdit()
    await waitFor(() => expect(screen.getByRole('img', { name: /Generated 2D building floor plan/ })).toHaveAttribute('src', `/api/revisions/${thirdRevisionId}/preview`))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Undo' })).toBeEnabled())
  })

  it('supports undo and redo shortcuts without taking over editable fields', async () => {
    const api = setupApi({ initiallyCreated: true, initialHistory: true })
    render(<App />)

    const composer = await screen.findByRole('textbox', { name: 'Describe a drawing change' })
    await waitFor(() => expect(screen.getByRole('button', { name: 'Undo' })).toBeEnabled())
    fireEvent.keyDown(composer, { key: 'z', ctrlKey: true })
    const editor = document.createElement('div')
    editor.setAttribute('contenteditable', 'true')
    document.body.append(editor)
    fireEvent.keyDown(editor, { key: 'z', metaKey: true })
    editor.remove()
    expect(api.getNavigationRequests()).toBe(0)

    fireEvent.keyDown(document.body, { key: 'z', ctrlKey: true })
    await waitFor(() => expect(screen.getByRole('img', { name: /Generated 2D building floor plan/ })).toHaveAttribute('src', `/api/revisions/${firstRevisionId}/preview`))
    expect(api.getNavigationBody()).toEqual({ entry_id: firstRevisionId, base_revision_id: secondRevisionId })
    await waitFor(() => expect(screen.getByRole('button', { name: 'Redo' })).toBeEnabled())
    fireEvent.keyDown(document.body, { key: 'y', ctrlKey: true })
    await waitFor(() => expect(screen.getByRole('img', { name: /Generated 2D building floor plan/ })).toHaveAttribute('src', `/api/revisions/${secondRevisionId}/preview`))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Undo' })).toBeEnabled())
    fireEvent.keyDown(document.body, { key: 'z', metaKey: true })
    await waitFor(() => expect(screen.getByRole('img', { name: /Generated 2D building floor plan/ })).toHaveAttribute('src', `/api/revisions/${firstRevisionId}/preview`))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Redo' })).toBeEnabled())
    fireEvent.keyDown(document.body, { key: 'z', metaKey: true, shiftKey: true })
    await waitFor(() => expect(screen.getByRole('img', { name: /Generated 2D building floor plan/ })).toHaveAttribute('src', `/api/revisions/${secondRevisionId}/preview`))
    expect(api.getNavigationRequests()).toBe(4)
    const thread = screen.getByRole('list', { name: 'Conversation history' })
    // Consecutive events collapse to the latest one plus a count of earlier changes.
    await waitFor(() => expect(within(thread).getByText('+3')).toBeInTheDocument())
    expect(within(thread).getAllByText('Redid: Moved entrance')).toHaveLength(2)
    expect(within(thread).getAllByText('Undid: Moved entrance')).toHaveLength(2)
    expect(within(thread).getByRole('list', { name: '4 drawing changes' })).not.toBeVisible()
  })

  it('explains history failures and reloads safely before allowing edits', async () => {
    const user = userEvent.setup()
    setupApi({ initiallyCreated: true, initialHistory: true, failHistoryOnce: true, failNavigateOnce: true })
    render(<App />)

    expect(await screen.findByRole('alert')).toHaveTextContent('History could not be loaded.')
    expect(screen.getByRole('button', { name: 'Undo' })).toBeDisabled()
    expect(screen.getByRole('textbox', { name: 'Describe a drawing change' })).toBeDisabled()
    await user.click(screen.getByRole('button', { name: 'Reload' }))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Undo' })).toBeEnabled())

    await user.click(screen.getByRole('button', { name: 'Undo' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('History temporarily unavailable.')
    expect(screen.getByRole('button', { name: 'Undo' })).toBeDisabled()
    await user.click(screen.getByRole('button', { name: 'Reload' }))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Undo' })).toBeEnabled())
    await user.click(screen.getByRole('button', { name: 'Undo' }))
    await waitFor(() => expect(screen.getByRole('img', { name: /Generated 2D building floor plan/ })).toHaveAttribute('src', `/api/revisions/${firstRevisionId}/preview`))
  })

  it('requires a workspace reload when a manual edit uses a stale drawing', async () => {
    const user = userEvent.setup()
    setupApi({ initiallyCreated: true, staleEditOnce: true })
    render(<App />)

    const inspect = await screen.findByRole('button', { name: 'Edit' })
    await waitFor(() => expect(inspect).toBeEnabled())
    await user.click(inspect)
    await user.click(screen.getByRole('button', { name: 'Inspect Door · door_entrance' }))
    const offset = await screen.findByRole('spinbutton', { name: 'Offset (mm)' })
    await user.clear(offset)
    await user.type(offset, '4800')
    await user.click(screen.getByRole('button', { name: 'Save change' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('The drawing changed. Reload and try again.')
    expect(screen.getByRole('textbox', { name: 'Describe a drawing change' })).toBeDisabled()
    await user.click(screen.getByRole('button', { name: 'Reload' }))
    await waitFor(() => expect(screen.getByRole('textbox', { name: 'Describe a drawing change' })).toBeEnabled())
  })

  it('explains an outdated backend transform without disabling the property inspector', async () => {
    const user = userEvent.setup()
    setupApi({ initiallyCreated: true, noTransform: true })
    render(<App />)

    expect(await screen.findByText(/Canvas editing needs the updated backend/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Move' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Library' })).toBeDisabled()
    await user.click(screen.getByRole('button', { name: 'Edit' }))
    await user.click(screen.getByRole('button', { name: 'Inspect Door · door_entrance' }))
    expect(screen.getByLabelText('Entity properties')).toBeInTheDocument()
  })

  it('shows actionable provider issues when a plan draft fails', async () => {
    const user = userEvent.setup()
    setupApi({ draftFlow: true, failDraft: true })
    render(<App />)

    await screen.findByRole('heading', { name: 'New building plan' })
    await user.type(screen.getByLabelText('Plan name'), 'Apartment layout')
    await user.type(
      screen.getByRole('textbox', { name: 'Describe the building plan' }),
      'Create a compact two-bedroom apartment.',
    )
    await user.click(screen.getByRole('button', { name: 'Generate plan draft' }))

    expect(await screen.findByText('The provider failed; no alternate provider was selected.'))
      .toBeInTheDocument()
    expect(screen.getByText('OpenAI API quota is exhausted. Check billing, usage, and project limits.'))
      .toBeInTheDocument()
  })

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

    await user.click(screen.getByRole('button', { name: 'Accept plan' }))
    await screen.findByRole('textbox', { name: 'Describe a drawing change' })
    expect(screen.getByRole('combobox', { name: 'Project' })).toHaveTextContent('Test Restaurant')
    expect(screen.getByRole('button', { name: 'Undo' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Redo' })).toBeDisabled()
    expect(api.fetchMock).toHaveBeenCalledWith(
      '/api/drafts/2705db88-4e8d-4c54-823f-b15e6ea2a1ad/accept',
      expect.objectContaining({ method: 'POST' }),
    )
  })

  it('creates a project, runs a change, jumps through history and edits the current drawing', async () => {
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
    expect(screen.getByRole('option', { name: /anthropic · cloud-test-model · cloud/ })).toBeInTheDocument()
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

    const composer = screen.getByRole('textbox', { name: 'Describe a drawing change' })
    await user.type(composer, 'Move the entrance door 200 mm.')
    await user.keyboard('{Shift>}{Enter}{/Shift}')
    expect(composer).toHaveValue('Move the entrance door 200 mm.\n')
    expect(api.fetchMock).not.toHaveBeenCalledWith(`/api/projects/${projectId}/generate`, expect.anything())
    await user.keyboard('{Enter}')

    await screen.findByText('succeeded')
    await waitFor(() => expect(screen.getByRole('button', { name: 'Undo' })).toBeEnabled())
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

    await user.click(screen.getByRole('button', { name: 'Undo' }))
    await waitFor(() => expect(screen.getByRole('img', { name: /Generated 2D building floor plan/ })).toHaveAttribute('src', `/api/revisions/${firstRevisionId}/preview`))
    expect(api.getNavigationBody()).toEqual({
      entry_id: firstRevisionId,
      base_revision_id: secondRevisionId,
    })
    expect(screen.getByRole('img', { name: /Generated 2D building floor plan/ })).toHaveAttribute(
      'src', `/api/revisions/${firstRevisionId}/preview`,
    )
    expect(screen.getByRole('link', { name: 'Download DXF' })).toHaveAttribute(
      'href', `/api/revisions/${firstRevisionId}/export?format=dxf`,
    )
    expect(screen.getByRole('button', { name: 'Undo' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Redo' })).toBeEnabled()
    expect(await screen.findByText('Undid: Moved entrance')).toBeInTheDocument()

    await waitFor(() => expect(screen.getByRole('button', { name: 'Edit' })).toBeEnabled())
    await user.click(screen.getByRole('button', { name: 'Edit' }))
    await user.click(screen.getByRole('button', { name: 'Inspect Door · door_entrance' }))
    await screen.findByLabelText('Entity properties')
    const offsetField = screen.getByRole('spinbutton', { name: 'Offset (mm)' })
    await user.clear(offsetField)
    await user.type(offsetField, '12000')
    await user.click(screen.getByRole('button', { name: 'Save change' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The manual edit failed geometry or requirement checks. Opening exceeds host length.',
    )
    await user.clear(offsetField)
    await user.type(offsetField, '4800')
    await user.click(screen.getByRole('button', { name: 'Save change' }))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Redo' })).toBeDisabled())
    expect(screen.getByRole('img', { name: /Generated 2D building floor plan/ })).toHaveAttribute(
      'src', `/api/revisions/${thirdRevisionId}/preview`,
    )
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
  }, 15_000)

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

  it('switches a local-only project to a cloud model only after explicit consent, and back', async () => {
    const user = userEvent.setup()
    const api = setupApi()
    render(<App />)

    await screen.findByRole('heading', { name: 'New building plan' })
    await user.click(screen.getByRole('button', { name: 'Import JSON' }))
    await user.type(screen.getByLabelText('Plan name'), 'Local plan')
    await user.upload(
      screen.getByLabelText('Drawing JSON'),
      new File(['{"schema_version":"1.0"}'], 'drawing.json', { type: 'application/json' }),
    )
    await user.upload(
      screen.getByLabelText('Requirements JSON'),
      new File(['{"width_mm":12000}'], 'requirements.json', { type: 'application/json' }),
    )
    await user.click(screen.getByRole('button', { name: 'Create workspace' }))
    const providerSelect = await screen.findByRole('combobox', { name: 'Configured provider' })
    const input = screen.getByRole('textbox', { name: 'Describe a drawing change' })
    expect(input).toBeEnabled()

    await user.click(providerSelect)
    await user.click(await screen.findByRole('option', { name: /anthropic/ }))
    expect(screen.getByText(/This project is local-only/)).toBeInTheDocument()
    expect(input).toBeDisabled()
    expect(api.getPolicyBodies()).toEqual([])

    await user.click(screen.getByRole('button', { name: 'Allow cloud for this project' }))
    expect(await screen.findByText(/Cloud inference is authorized/)).toBeInTheDocument()
    expect(api.getPolicyBodies()).toEqual(['CLOUD_ALLOWED'])
    await waitFor(() => expect(input).toBeEnabled())
    expect(providerSelect).toHaveTextContent('anthropic · cloud-test-model')

    await user.click(screen.getByRole('button', { name: 'Make local-only' }))
    await waitFor(() => expect(providerSelect).toHaveTextContent('ollama · local-test-model'))
    expect(api.getPolicyBodies()).toEqual(['CLOUD_ALLOWED', 'LOCAL_ONLY'])
    expect(screen.queryByText(/Cloud inference is authorized/)).toBeNull()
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

    await user.click(screen.getByRole('button', { name: 'Color theme' }))
    await user.click(await screen.findByRole('menuitemradio', { name: 'Blueprint' }))
    expect(document.documentElement.dataset.palette).toBe('blueprint')
    expect(window.localStorage.getItem('draftforge.palette')).toBe('blueprint')
  })
})
