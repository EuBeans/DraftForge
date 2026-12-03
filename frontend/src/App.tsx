import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ChangeEvent,
  type CSSProperties,
  type FormEvent,
  type KeyboardEvent as ReactKeyboardEvent,
  type ReactNode,
} from 'react'
import {
  Badge,
  Button,
  Checkbox,
  Flex,
  Heading,
  IconButton,
  Select,
  Text,
  TextArea,
  TextField,
  Theme,
  Tooltip,
} from '@radix-ui/themes'
import {
  ArrowUpIcon,
  ArrowLeftIcon,
  ArrowRightIcon,
  ChatBubbleIcon,
  CheckCircledIcon,
  CounterClockwiseClockIcon,
  Cross2Icon,
  CrossCircledIcon,
  CursorArrowIcon,
  DownloadIcon,
  ExclamationTriangleIcon,
  GlobeIcon,
  InfoCircledIcon,
  LockClosedIcon,
  MagicWandIcon,
  MinusIcon,
  MixerHorizontalIcon,
  Pencil1Icon,
  PlusIcon,
  ReloadIcon,
  SizeIcon,
} from '@radix-ui/react-icons'
import {
  ApiError,
  acceptPlanDraft,
  answerPlanDraft,
  applyManualEdit,
  createPlanDraft,
  createProject as createProjectRequest,
  discardPlanDraft,
  exportUrl,
  generate,
  getProject,
  getHistory,
  getPlanDraft,
  getRevisionState,
  getRun,
  getSelectionMap,
  listProjects,
  listProviders,
  listCatalogBlocks,
  navigateHistory,
  planDraftPreviewUrl,
  readJsonFile,
  setInferencePolicy,
} from './api/client'
import { displayUserText, rootRequest } from './promptDisplay'
import type {
  AgentRun,
  CatalogBlock,
  CustomFixture,
  Drawing,
  DrawingHistory,
  HistoryEntry,
  ManualOperation,
  PlanDraft,
  ProjectDetail,
  ProjectMessage,
  ProjectSummary,
  ProviderProfile,
  Requirements,
  SelectableEntity,
  SelectionMap,
  RevisionState,
  RunIssue,
  RunTraceStep,
  SvgPoint,
} from './api/types'
import {
  blockOutline,
  clientToModel,
  createBlock,
  createCustomFixture,
  createNote,
  createOpening,
  createRoom,
  createWall,
  customFixtureOutline,
  formatMillimetres,
  hasCoordinateTransform,
  modelToSvg,
  copyFixtureOperations,
  shellDrawing,
  splitArea,
  type CustomFixtureDraft,
  type DrawnFixtureShape,
  type RoomSplit,
} from './canvasGeometry'
import { ComponentPalette, PlacementControls } from './components/ComponentPalette'
import { DrawingElementPanel } from './components/DrawingElementPanel'
import { DrawingPreview, type HostedOpening, type InteractionMode } from './components/DrawingPreview'
import { NamePopover } from './components/NamePopover'
import { PlanRulesDialog } from './components/PlanRulesDialog'
import { RoomSplitPopover } from './components/RoomSplitPopover'
import { ToolRail, type ToolId } from './components/ToolRail'
import { RailResizer } from './components/RailResizer'
import { ToastRegion } from './components/Toasts'
import { WorkProgress } from './components/WorkProgress'
import { ThemeMenu } from './components/ThemeMenu'
import {
  MAX_REFERENCES,
  referenceLabel,
  splitReferencedMessage,
  toReference,
  type EntityReference,
} from './references'
import { PALETTE_SCALES, useAppearance } from './theme/useAppearance'
import { useRailWidth } from './hooks/useRailWidth'
import { useToasts } from './hooks/useToasts'
import './App.css'

const isRunningStatus = (status: string) => status === 'queued' || status === 'running'

type BadgeColor = 'gray' | 'indigo' | 'grass' | 'red' | 'amber'

const STATUS_COLORS: Record<string, BadgeColor> = {
  queued: 'indigo',
  running: 'indigo',
  succeeded: 'grass',
  failed: 'red',
  needs_clarification: 'amber',
  interrupted: 'gray',
}

function messageFromError(error: unknown): string {
  if (!(error instanceof Error)) return 'An unexpected error occurred.'
  if (!(error instanceof ApiError) || !Array.isArray(error.details)) return error.message
  const details = error.details
    .map((detail) =>
      typeof detail === 'object' && detail !== null && 'message' in detail && typeof detail.message === 'string'
        ? detail.message
        : null,
    )
    .filter((message): message is string => Boolean(message))
  if (details.length === 0) return error.message
  const shown = details.slice(0, 3).join('; ')
  const more = details.length > 3 ? ` (+${details.length - 3} more)` : ''
  return `${error.message} ${shown}${more}.`
}

function statusLabel(status: string): string {
  return status.replaceAll('_', ' ')
}

const changeNumber = (index: number) => `Change ${String(index + 1).padStart(2, '0')}`

const POLICY_LABEL: Record<string, string> = {
  LOCAL_ONLY: 'Local only',
  CLOUD_ALLOWED: 'Cloud allowed',
}

const UUID_PATTERN = /\b(revision\s+)?([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\b/gi

function humanizeIds(text: string, names: ReadonlyMap<string, string>) {
  return text.replace(UUID_PATTERN, (_match, prefix: string | undefined, id: string) => {
    const name = names.get(id.toLowerCase())
    if (name) return name
    return `${prefix ?? ''}#${id.slice(0, 6)}`
  })
}

// Older databases stored a generic manual-edit summary before edits were described.
function eventText(content: string) {
  return /^Manual edit passed validation and was saved/.test(content) ? 'Drawing edit' : content
}

function eventIcon(text: string) {
  if (/^Undid/.test(text)) return <ArrowLeftIcon aria-hidden="true" />
  if (/^Redid/.test(text)) return <ArrowRightIcon aria-hidden="true" />
  if (/^Restored/.test(text)) return <CounterClockwiseClockIcon aria-hidden="true" />
  if (/^Added/.test(text)) return <PlusIcon aria-hidden="true" />
  if (/^Removed/.test(text)) return <MinusIcon aria-hidden="true" />
  if (/^(Edited|Drawing edit)/.test(text)) return <Pencil1Icon aria-hidden="true" />
  return <CheckCircledIcon aria-hidden="true" />
}

function formatTime(iso: string) {
  const date = new Date(iso)
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
}

function BrandGlyph() {
  return (
    <svg viewBox="0 0 28 28" aria-hidden="true">
      <path d="M4 4h20v20H4zM4 14h10M14 4v10m0 0h10M14 14v10" />
    </svg>
  )
}

function InlineError({ children }: { children: ReactNode }) {
  return (
    <p className="inline-error" role="alert">
      <CrossCircledIcon aria-hidden="true" />
      <span>{children}</span>
    </p>
  )
}

function SetupForm({
  canCancel,
  isSubmitting,
  error,
  providers,
  onCancel,
  onCreate,
  onCreateBlank,
  onCreateDraft,
}: {
  canCancel: boolean
  isSubmitting: boolean
  error: string | null
  providers: ProviderProfile[]
  onCancel: () => void
  onCreate: (data: {
    name: string
    drawingFile: File | null
    requirementsFile: File | null
    authorizeCloud: boolean
  }) => void
  onCreateBlank: (data: { name: string; widthMm: number; depthMm: number; authorizeCloud: boolean }) => void
  onCreateDraft: (data: {
    name: string
    brief: string
    providerId: ProviderProfile['provider_id']
    authorizeCloud: boolean
  }) => void
}) {
  const hasLocalProvider = providers.some((provider) => provider.deployment_class !== 'cloud')
  const [mode, setMode] = useState<'blank' | 'brief' | 'files'>(hasLocalProvider ? 'brief' : 'blank')
  const [name, setName] = useState('')
  const [width, setWidth] = useState('12')
  const [depth, setDepth] = useState('9')
  const [brief, setBrief] = useState('')
  const [drawingFile, setDrawingFile] = useState<File | null>(null)
  const [requirementsFile, setRequirementsFile] = useState<File | null>(null)
  const [authorizeCloud, setAuthorizeCloud] = useState(false)
  const [providerId, setProviderId] = useState('')
  const permittedProviders = providers.filter(
    (provider) => authorizeCloud || provider.deployment_class !== 'cloud',
  )
  const selectedProvider =
    permittedProviders.find((provider) => provider.provider_id === providerId) ?? permittedProviders[0]

  function setDrawing(event: ChangeEvent<HTMLInputElement>) {
    const file = event.currentTarget.files?.[0] ?? null
    setDrawingFile(file)
    if (file && !name.trim()) {
      setName(file.name.replace(/\.json$/i, '').replaceAll('-', ' '))
    }
  }

  function submitFiles(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    onCreate({ name, drawingFile, requirementsFile, authorizeCloud })
  }

  function submitBlank(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    onCreateBlank({ name, widthMm: Number(width) * 1000, depthMm: Number(depth) * 1000, authorizeCloud })
  }

  const blankValid = Number(width) > 0 && Number(depth) > 0

  function submitBrief(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!selectedProvider) return
    onCreateDraft({ name, brief, providerId: selectedProvider.provider_id, authorizeCloud })
  }

  return (
    <section className="setup" aria-labelledby="setup-title">
          <div className="setup__head">
            <Heading as="h2" size="4" id="setup-title">
              New building plan
            </Heading>
            {canCancel && (
              <IconButton variant="ghost" color="gray" type="button" onClick={onCancel} aria-label="Close">
                <Cross2Icon />
              </IconButton>
            )}
          </div>
          <div className="segmented" role="group" aria-label="How to start">
            <button
              type="button"
              className="segmented__item"
              aria-pressed={mode === 'blank'}
              onClick={() => setMode('blank')}
            >
              Blank plan
            </button>
            <button
              type="button"
              className="segmented__item"
              aria-pressed={mode === 'brief'}
              onClick={() => setMode('brief')}
            >
              Describe to AI
            </button>
            <button
              type="button"
              className="segmented__item"
              aria-pressed={mode === 'files'}
              onClick={() => setMode('files')}
            >
              Import JSON
            </button>
          </div>
          <form className="setup-form" onSubmit={mode === 'brief' ? submitBrief : mode === 'blank' ? submitBlank : submitFiles}>
            <Text as="label" size="2" weight="medium" htmlFor="project-name">
              Plan name
            </Text>
            <TextField.Root
              id="project-name"
              name="project-name"
              size="3"
              autoFocus={canCancel}
              value={name}
              onChange={(event) => setName(event.currentTarget.value)}
              maxLength={120}
              required
              placeholder="Apartment layout"
            />

            {mode === 'blank' ? (
              <>
                <Text as="p" size="2" weight="medium">Outside size of the building</Text>
                <div className="shell-size">
                  <label className="shell-size__field">
                    <Text size="1" color="gray">Width</Text>
                    <TextField.Root
                      type="number"
                      inputMode="decimal"
                      min="1"
                      step="0.1"
                      value={width}
                      aria-label="Building width in metres"
                      onChange={(event) => setWidth(event.currentTarget.value)}
                    >
                      <TextField.Slot side="right">m</TextField.Slot>
                    </TextField.Root>
                  </label>
                  <span className="shell-size__times" aria-hidden="true">×</span>
                  <label className="shell-size__field">
                    <Text size="1" color="gray">Depth</Text>
                    <TextField.Root
                      type="number"
                      inputMode="decimal"
                      min="1"
                      step="0.1"
                      value={depth}
                      aria-label="Building depth in metres"
                      onChange={(event) => setDepth(event.currentTarget.value)}
                    >
                      <TextField.Slot side="right">m</TextField.Slot>
                    </TextField.Root>
                  </label>
                </div>
                <div className="shell-presets" role="group" aria-label="Common sizes">
                  {[['8', '6'], ['12', '9'], ['18', '12'], ['24', '15']].map(([w, d]) => (
                    <button
                      type="button"
                      key={`${w}x${d}`}
                      className="shell-presets__chip"
                      aria-pressed={width === w && depth === d}
                      onClick={() => {
                        setWidth(w)
                        setDepth(d)
                      }}
                    >
                      {w} × {d} m
                    </button>
                  ))}
                </div>
                <Text as="p" size="1" color="gray">
                  You get the four outside walls. Then draw inside walls, click spaces to name rooms,
                  and add doors, windows and fixtures from the tool rail.
                </Text>
              </>
            ) : mode === 'brief' ? (
              <>
                <Text as="label" size="2" weight="medium" htmlFor="plan-brief">
                  Describe the space and what it needs
                </Text>
                <TextArea
                  id="plan-brief"
                  aria-label="Describe the building plan"
                  value={brief}
                  onChange={(event) => setBrief(event.currentTarget.value)}
                  rows={5}
                  maxLength={4000}
                  placeholder="For example: a two-bedroom apartment with an open kitchen and living area. Ask me if you need exact dimensions."
                  required
                />
                {permittedProviders.length > 0 ? (
                  <>
                    <Text as="label" size="2" weight="medium" htmlFor="draft-provider">
                      Configured provider
                    </Text>
                    <Select.Root value={selectedProvider?.provider_id ?? ''} onValueChange={setProviderId}>
                      <Select.Trigger id="draft-provider" aria-label="Plan provider" />
                      <Select.Content position="popper" sideOffset={6}>
                        {permittedProviders.map((provider) => (
                          <Select.Item value={provider.provider_id} key={provider.provider_id}>
                            {provider.provider_id} · {provider.model_id}
                          </Select.Item>
                        ))}
                      </Select.Content>
                    </Select.Root>
                  </>
                ) : (
                  <p className="note" data-tone="warning">
                    <InfoCircledIcon aria-hidden="true" />
                    <span>
                      {providers.length > 0
                        ? 'Only cloud providers are configured. Authorize cloud inference below, or start a blank plan instead.'
                        : 'No AI provider is configured. Start a blank plan or import a drawing instead.'}
                    </span>
                  </p>
                )}
              </>
            ) : (
              <>
                <FilePicker
                  id="drawing-file"
                  label="Drawing JSON"
                  file={drawingFile}
                  placeholder="Choose drawing file"
                  onChange={setDrawing}
                />
                <FilePicker
                  id="requirements-file"
                  label="Requirements JSON"
                  file={requirementsFile}
                  placeholder="Choose requirements file"
                  onChange={(event) => setRequirementsFile(event.currentTarget.files?.[0] ?? null)}
                />
              </>
            )}

            <div className="policy-choice" data-cloud={authorizeCloud || undefined}>
              <Text as="label" size="2" weight="medium">
                <Flex gap="2" align="start">
                  <Checkbox
                    name="authorize-cloud"
                    checked={authorizeCloud}
                    onCheckedChange={(checked) => setAuthorizeCloud(checked === true)}
                  />
                  I explicitly authorize cloud inference for this project
                </Flex>
              </Text>
              <Text as="p" size="1">
                {authorizeCloud
                  ? 'Prompts and drawing data may be sent to the configured cloud provider.'
                  : 'Local-only by default. No cloud provider receives this project data.'}
              </Text>
            </div>

            {error && <InlineError>{error}</InlineError>}

            <Flex gap="3" justify="end" wrap="wrap" className="setup__actions">
              {canCancel && (
                <Button variant="soft" color="gray" size="3" type="button" onClick={onCancel}>
                  Cancel
                </Button>
              )}
              <Button
                size="3"
                type="submit"
                loading={isSubmitting}
                disabled={
                  !name.trim() ||
                  (mode === 'brief'
                    ? !brief.trim() || !selectedProvider
                    : mode === 'blank' ? !blankValid : !drawingFile || !requirementsFile)
                }
              >
                {mode === 'brief' ? 'Generate plan draft' : mode === 'blank' ? 'Create blank plan' : 'Create workspace'}
              </Button>
            </Flex>
          </form>
    </section>
  )
}

function FilePicker({
  id,
  label,
  file,
  placeholder,
  onChange,
}: {
  id: string
  label: string
  file: File | null
  placeholder: string
  onChange: (event: ChangeEvent<HTMLInputElement>) => void
}) {
  return (
    <>
      <Text as="label" size="2" weight="medium" htmlFor={id}>
        {label}
      </Text>
      <label className="file-picker" htmlFor={id} data-filled={file ? true : undefined}>
        <span className="file-picker__name">{file?.name ?? placeholder}</span>
        <span className="file-picker__action">Browse</span>
        <input
          id={id}
          name={id}
          type="file"
          accept=".json,application/json"
          onChange={onChange}
          aria-required="true"
        />
      </label>
    </>
  )
}

function PlanDraftPanel({
  draft,
  busy,
  error,
  onAnswer,
  onAccept,
  onDiscard,
}: {
  draft: PlanDraft
  busy: boolean
  error: string | null
  onAnswer: (answer: string) => void
  onAccept: () => void
  onDiscard: () => void
}) {
  const [answer, setAnswer] = useState('')
  const isPending = draft.status === 'queued' || draft.status === 'running'
  const candidate = draft.candidate

  return (
    <section className="draft-review" aria-label="Plan draft">
      <Heading as="h2" size="4">
        {draft.status === 'review_required'
          ? 'Review your floor plan'
          : draft.status === 'needs_clarification'
            ? 'A detail is needed'
            : isPending
              ? 'Drafting your plan'
              : 'Plan draft'}
      </Heading>
      <ol className="thread-list thread-list--draft" aria-label="Plan conversation">
        {draft.messages.map((message, index) => (
          <li
            className={`message message--${message.role === 'user' ? 'user' : 'assistant'}`}
            key={`${message.role}-${index}`}
          >
            {message.role !== 'user' && (
              <span className="message__avatar" aria-hidden="true"><BrandGlyph /></span>
            )}
            <div className="message__body">
              <span className="visually-hidden">{message.role === 'user' ? 'You' : 'DraftForge'}: </span>
              <p>{message.content}</p>
            </div>
          </li>
        ))}
      </ol>
      {isPending && (
        <div className="run-card" data-status={draft.status}>
          <WorkProgress label={draft.status === 'queued' ? 'Waiting to start' : `Drafting with ${draft.model_id}`} />
        </div>
      )}
      {draft.status === 'review_required' && candidate && (
        <div className="draft-summary">
          <Text as="p" size="2">{draft.summary}</Text>
          <Text as="p" size="2" color="gray" className="draft-summary__facts">
            {candidate.drawing.boundary.width_mm} × {candidate.drawing.boundary.height_mm} mm
            {' · '}{candidate.drawing.rooms.length} rooms
            {candidate.requirements.seat_count !== undefined &&
              candidate.requirements.seat_count !== null &&
              ` · ${candidate.requirements.seat_count} seats`}
          </Text>
          {candidate.requirements.note && (
            <p className="note" data-tone="warning">
              <InfoCircledIcon aria-hidden="true" />
              <span>Assumptions: {candidate.requirements.note}</span>
            </p>
          )}
          {draft.issues.length > 0 && (
            <ul className="issue-list">
              {draft.issues.map((issue, index) => (
                <li key={`${issue.code}-${index}`}>{issue.message}</li>
              ))}
            </ul>
          )}
          <Text as="p" size="1" color="gray">
            Geometry checks do not certify building-code, structural, accessibility or life-safety requirements.
          </Text>
        </div>
      )}
      {draft.status === 'needs_clarification' && (
        <form
          className="draft-answer"
          onSubmit={(event) => {
            event.preventDefault()
            if (!answer.trim()) return
            onAnswer(answer.trim())
            setAnswer('')
          }}
        >
          <TextArea
            aria-label="Answer the plan question"
            value={answer}
            onChange={(event) => setAnswer(event.currentTarget.value)}
            rows={2}
            maxLength={4000}
            placeholder="Add the missing detail…"
            required
          />
          <Button type="submit" size="2" disabled={!answer.trim() || busy} loading={busy}>
            Continue
          </Button>
        </form>
      )}
      {draft.summary && !isPending && draft.status !== 'review_required' && draft.status !== 'needs_clarification' && (
        <div className="run-card" data-status="failed">
          <p className="run-card__error">
            <CrossCircledIcon aria-hidden="true" />
            <span>{draft.summary}</span>
          </p>
          {draft.issues.length > 0 && (
            <ul className="issue-list">
              {draft.issues.map((issue, index) => (
                <li key={`${issue.code}-${index}`}>{issue.message}</li>
              ))}
            </ul>
          )}
        </div>
      )}
      {error && <InlineError>{error}</InlineError>}
      <Flex gap="2" justify="end" wrap="wrap" className="draft-review__actions">
        {draft.status === 'review_required' && (
          <Button type="button" size="2" onClick={onAccept} loading={busy} disabled={busy}>
            Accept plan
          </Button>
        )}
        {!isPending && draft.status !== 'accepted' && (
          <Button type="button" size="2" variant="soft" color="gray" onClick={onDiscard} disabled={busy}>
            Discard draft
          </Button>
        )}
      </Flex>
    </section>
  )
}

type InspectableOperation = Extract<ManualOperation, { action: 'update' }>

function findInspectableOperation(
  state: RevisionState | null,
  entityId: string | null,
): InspectableOperation | null {
  if (!state || !entityId) return null
  for (const entity of state.drawing.walls) {
    if (entity.id === entityId) return { action: 'update', entity_type: 'wall', entity }
  }
  for (const entity of state.drawing.rooms) {
    if (entity.id === entityId) return { action: 'update', entity_type: 'room', entity }
  }
  for (const entity of state.drawing.doors) {
    if (entity.id === entityId) return { action: 'update', entity_type: 'door', entity }
  }
  for (const entity of state.drawing.windows) {
    if (entity.id === entityId) return { action: 'update', entity_type: 'window', entity }
  }
  for (const entity of state.drawing.blocks) {
    if (entity.id === entityId) return { action: 'update', entity_type: 'block', entity }
  }
  for (const entity of state.drawing.custom_fixtures) {
    if (entity.id === entityId) return { action: 'update', entity_type: 'custom_fixture', entity }
  }
  for (const entity of state.drawing.annotations) {
    if (entity.id === entityId) return { action: 'update', entity_type: 'annotation', entity }
  }
  for (const entity of state.drawing.dimensions) {
    if (entity.id === entityId) return { action: 'update', entity_type: 'dimension', entity }
  }
  return null
}

interface InspectorFields {
  name: string
  text: string
  outline: string
  startX: string
  startY: string
  endX: string
  endY: string
  minX: string
  minY: string
  maxX: string
  maxY: string
  thickness: string
  depth: string
  offset: string
  width: string
  swing: string
  x: string
  y: string
  rotation: string
  category: string
  roomId: string
  lineStyle: string
  hatch: string
  arrayCount: string
  arrayDx: string
  arrayDy: string
}

function inspectorFields(operation: InspectableOperation): InspectorFields {
  const empty: InspectorFields = {
    name: '', text: '', outline: '', startX: '', startY: '', endX: '', endY: '',
    minX: '', minY: '', maxX: '', maxY: '', thickness: '',
    depth: '', offset: '', width: '', swing: 'left_in', x: '', y: '', rotation: '0',
    category: 'furniture', roomId: '', lineStyle: 'continuous', hatch: 'none',
    arrayCount: '3', arrayDx: '1500', arrayDy: '0',
  }
  switch (operation.entity_type) {
    case 'wall':
      return { ...empty, startX: String(operation.entity.start[0]), startY: String(operation.entity.start[1]),
        endX: String(operation.entity.end[0]), endY: String(operation.entity.end[1]), thickness: String(operation.entity.thickness_mm),
        lineStyle: operation.entity.line_style ?? 'continuous' }
    case 'room':
      return { ...empty, name: operation.entity.name, minX: String(operation.entity.min[0]), minY: String(operation.entity.min[1]),
        maxX: String(operation.entity.max[0]), maxY: String(operation.entity.max[1]),
        outline: operation.entity.outline?.map((point) => point.join(',')).join('; ') ?? '',
        lineStyle: operation.entity.line_style ?? 'dashed', hatch: operation.entity.hatch ?? 'none' }
    case 'door':
      return { ...empty, offset: String(operation.entity.offset_mm), width: String(operation.entity.width_mm), swing: operation.entity.swing }
    case 'window':
      return { ...empty, offset: String(operation.entity.offset_mm), width: String(operation.entity.width_mm) }
    case 'block':
      return { ...empty, x: String(operation.entity.position[0]), y: String(operation.entity.position[1]),
        rotation: String(operation.entity.rotation_deg) }
    case 'custom_fixture':
      return { ...empty, name: operation.entity.name, category: operation.entity.category,
        width: String(operation.entity.width_mm), depth: String(operation.entity.depth_mm),
        x: String(operation.entity.position[0]), y: String(operation.entity.position[1]),
        rotation: String(operation.entity.rotation_deg), roomId: operation.entity.room_id ?? '' }
    case 'annotation':
      return { ...empty, text: operation.entity.text, x: String(operation.entity.position[0]),
        y: String(operation.entity.position[1]) }
    case 'dimension':
      return { ...empty, startX: String(operation.entity.start[0]), startY: String(operation.entity.start[1]),
        endX: String(operation.entity.end[0]), endY: String(operation.entity.end[1]),
        offset: String(operation.entity.offset_mm) }
  }
}

function InspectorNumberField({
  label,
  value,
  onChange,
}: {
  label: string
  value: string
  onChange: (value: string) => void
}) {
  return (
    <TextField.Root
      type="number"
      step="1"
      size="2"
      value={value}
      onChange={(event) => onChange(event.currentTarget.value)}
      aria-label={label}
    />
  )
}

function PropertyInspector({
  operation,
  drawing,
  busy,
  disabled,
  serverError,
  side = 'right',
  onSave,
  onTransform,
  onDelete,
  onClose,
}: {
  operation: InspectableOperation
  drawing: Drawing
  side?: 'left' | 'right'
  busy: boolean
  disabled: boolean
  serverError: string | null
  onSave: (operation: ManualOperation) => void
  onTransform: (operations: ManualOperation[]) => void
  onDelete: (operation: ManualOperation) => void
  onClose: () => void
}) {
  const [fields, setFields] = useState(() => inspectorFields(operation))
  const [error, setError] = useState<string | null>(null)

  function number(key: keyof InspectorFields): number | null {
    const value = Number(fields[key])
    return Number.isFinite(value) && fields[key].trim() !== '' ? value : null
  }

  function save() {
    setError(null)
    let updated: InspectableOperation
    switch (operation.entity_type) {
      case 'wall': {
        const x1 = number('startX'); const y1 = number('startY')
        const x2 = number('endX'); const y2 = number('endY'); const thickness = number('thickness')
        if (x1 === null || y1 === null || x2 === null || y2 === null || thickness === null ||
            (fields.lineStyle !== 'continuous' && fields.lineStyle !== 'dashed')) {
          setError('Enter a valid number for every wall field.')
          return
        }
        updated = { ...operation, entity: {
          ...operation.entity, start: [x1, y1], end: [x2, y2], thickness_mm: thickness,
          line_style: fields.lineStyle,
        } }
        break
      }
      case 'room': {
        const minX = number('minX'); const minY = number('minY')
        const maxX = number('maxX'); const maxY = number('maxY')
        if (!fields.name.trim() || minX === null || minY === null || maxX === null || maxY === null) {
          setError('Enter a room name and valid coordinates.')
          return
        }
        if (!['continuous', 'dashed'].includes(fields.lineStyle) ||
            !['none', 'solid', 'diagonal'].includes(fields.hatch)) {
          setError('Choose valid room line and fill styles.')
          return
        }
        let outline: [number, number][] | undefined
        try {
          if (fields.outline.trim()) {
            outline = fields.outline.split(';').map((pair) => {
              const values = pair.split(',').map((coordinate) => coordinate.trim())
              if (values.length !== 2 || values.some((coordinate) => !coordinate)) throw new Error()
              const point = values.map(Number)
              if (!point.every(Number.isFinite)) throw new Error()
              return point as [number, number]
            })
          }
        } catch {
          setError('Enter room outline vertices as X,Y pairs separated by semicolons.')
          return
        }
        const min: [number, number] = outline
          ? [Math.min(...outline.map(([x]) => x)), Math.min(...outline.map(([, y]) => y))]
          : [minX, minY]
        const max: [number, number] = outline
          ? [Math.max(...outline.map(([x]) => x)), Math.max(...outline.map(([, y]) => y))]
          : [maxX, maxY]
        const entity = {
          ...operation.entity, name: fields.name, min, max,
          line_style: fields.lineStyle as 'continuous' | 'dashed',
          hatch: fields.hatch as 'none' | 'solid' | 'diagonal',
        }
        if (outline) entity.outline = outline
        else delete entity.outline
        updated = { ...operation, entity }
        break
      }
      case 'door': {
        const offset = number('offset'); const width = number('width')
        const swing = fields.swing === 'left_in' || fields.swing === 'right_in' ||
          fields.swing === 'left_out' || fields.swing === 'right_out' ? fields.swing : null
        if (offset === null || width === null || swing === null) {
          setError('Enter a valid opening offset and width.')
          return
        }
        updated = { ...operation, entity: { ...operation.entity, offset_mm: offset, width_mm: width, swing } }
        break
      }
      case 'window': {
        const offset = number('offset'); const width = number('width')
        if (offset === null || width === null) {
          setError('Enter a valid opening offset and width.')
          return
        }
        updated = { ...operation, entity: { ...operation.entity, offset_mm: offset, width_mm: width } }
        break
      }
      case 'block': {
        const x = number('x'); const y = number('y')
        let rotation: 0 | 90 | 180 | 270 | null = null
        if (fields.rotation === '0') rotation = 0
        if (fields.rotation === '90') rotation = 90
        if (fields.rotation === '180') rotation = 180
        if (fields.rotation === '270') rotation = 270
        if (x === null || y === null || rotation === null) {
          setError('Enter a valid position and rotation.')
          return
        }
        const position: [number, number] = [x, y]
        const entity = { ...operation.entity, position, rotation_deg: rotation }
        if (entity.room_id === null) delete entity.room_id
        updated = { ...operation, entity }
        break
      }
    case 'custom_fixture': {
        const round = operation.entity.shape === 'circle'
        const x = number('x'); const y = number('y'); const width = number('width')
        const depth = round ? width : number('depth')
        let rotation: 0 | 90 | 180 | 270 | null = null
        if (fields.rotation === '0') rotation = 0
        if (fields.rotation === '90') rotation = 90
        if (fields.rotation === '180') rotation = 180
        if (fields.rotation === '270') rotation = 270
        if (!fields.name.trim() || x === null || y === null || width === null || depth === null || rotation === null) {
          setError('Enter a name, valid footprint dimensions, position and rotation.')
          return
        }
        if (fields.category !== 'furniture' && fields.category !== 'equipment') {
          setError('Choose a valid fixture category.')
          return
        }
        const entity: CustomFixture = {
          ...operation.entity,
          name: fields.name.trim(),
          category: fields.category,
          width_mm: width,
          depth_mm: depth,
          position: [x, y],
          rotation_deg: rotation,
        }
        if (fields.roomId) entity.room_id = fields.roomId
        else delete entity.room_id
        updated = { ...operation, entity }
        break
    }
    case 'annotation': {
        const x = number('x'); const y = number('y')
        if (!fields.text.trim() || x === null || y === null) {
          setError('Enter annotation text and valid coordinates.')
          return
        }
        updated = { ...operation, entity: { ...operation.entity, text: fields.text.trim(), position: [x, y] } }
        break
    }
    case 'dimension': {
        const startX = number('startX'); const startY = number('startY')
        const endX = number('endX'); const endY = number('endY'); const offset = number('offset')
        if (startX === null || startY === null || endX === null || endY === null || offset === null) {
          setError('Enter valid dimension endpoints and offset.')
          return
        }
        updated = { ...operation, entity: { ...operation.entity, start: [startX, startY], end: [endX, endY], offset_mm: offset } }
        break
    }
    }
    onSave(updated)
  }

  function transformFixtures(offsets: [number, number][]) {
    if (operation.entity_type !== 'block' && operation.entity_type !== 'custom_fixture') return
    onTransform(copyFixtureOperations(operation, drawing, offsets))
  }

  function arrayFixtures() {
    const count = Number(fields.arrayCount)
    const dx = Number(fields.arrayDx)
    const dy = Number(fields.arrayDy)
    if (!Number.isInteger(count) || count < 1 || count > 50 ||
        !Number.isFinite(dx) || !Number.isFinite(dy) || (dx === 0 && dy === 0)) {
      setError('Choose 1–50 copies and a nonzero horizontal or vertical spacing.')
      return
    }
    setError(null)
    transformFixtures(Array.from({ length: count }, (_, index) => [(index + 1) * dx, (index + 1) * dy]))
  }

  const field = (label: string, key: keyof InspectorFields) => (
    <label className="inspector-field">
      <Text size="1" color="gray">{label}</Text>
      <InspectorNumberField label={label} value={fields[key]} onChange={(value) => setFields((current) => ({ ...current, [key]: value }))} />
    </label>
  )

  return (
    <section className="property-inspector" data-side={side} aria-label="Entity properties">
      <div className="property-inspector__head">
        <Heading as="h3" size="2">
          <span className="property-inspector__kind">{operation.entity_type}</span>
          <span className="property-inspector__id">{operation.entity.id}</span>
        </Heading>
        <IconButton type="button" variant="ghost" color="gray" aria-label="Close inspector" onClick={onClose} disabled={busy}>
          <Cross2Icon />
        </IconButton>
      </div>
      <div className="inspector-fields">
        {operation.entity_type === 'wall' && (
          <>
            {field('Start X (mm)', 'startX')}{field('Start Y (mm)', 'startY')}
            {field('End X (mm)', 'endX')}{field('End Y (mm)', 'endY')}
            {field('Thickness (mm)', 'thickness')}
            <label className="inspector-field"><Text size="1" color="gray">Line style</Text>
              <Select.Root value={fields.lineStyle} onValueChange={(lineStyle) => setFields((current) => ({ ...current, lineStyle }))}>
                <Select.Trigger aria-label="Wall line style" />
                <Select.Content position="popper">
                  <Select.Item value="continuous">Continuous</Select.Item>
                  <Select.Item value="dashed">Dashed</Select.Item>
                </Select.Content>
              </Select.Root>
            </label>
          </>
        )}
        {operation.entity_type === 'room' && (
          <>
            <label className="inspector-field"><Text size="1" color="gray">Room name</Text>
              <TextField.Root size="2" value={fields.name} onChange={(event) => setFields((current) => ({ ...current, name: event.currentTarget.value }))} aria-label="Room name" />
            </label>
            {field('Min X (mm)', 'minX')}{field('Min Y (mm)', 'minY')}
            {field('Max X (mm)', 'maxX')}{field('Max Y (mm)', 'maxY')}
            <label className="inspector-field"><Text size="1" color="gray">Orthogonal outline vertices</Text>
              <TextField.Root size="2" value={fields.outline} onChange={(event) => setFields((current) => ({ ...current, outline: event.currentTarget.value }))} aria-label="Room outline vertices" placeholder="X,Y; X,Y; X,Y" />
            </label>
            <label className="inspector-field"><Text size="1" color="gray">Boundary line style</Text>
              <Select.Root value={fields.lineStyle} onValueChange={(lineStyle) => setFields((current) => ({ ...current, lineStyle }))}>
                <Select.Trigger aria-label="Room line style" />
                <Select.Content position="popper">
                  <Select.Item value="continuous">Continuous</Select.Item>
                  <Select.Item value="dashed">Dashed</Select.Item>
                </Select.Content>
              </Select.Root>
            </label>
            <label className="inspector-field"><Text size="1" color="gray">Room fill</Text>
              <Select.Root value={fields.hatch} onValueChange={(hatch) => setFields((current) => ({ ...current, hatch }))}>
                <Select.Trigger aria-label="Room fill" />
                <Select.Content position="popper">
                  <Select.Item value="none">None</Select.Item>
                  <Select.Item value="solid">Solid</Select.Item>
                  <Select.Item value="diagonal">Diagonal hatch</Select.Item>
                </Select.Content>
              </Select.Root>
            </label>
          </>
        )}
        {(operation.entity_type === 'door' || operation.entity_type === 'window') && (
          <>
            <Text size="1" color="gray">Hosted by wall · {operation.entity.wall_id}</Text>
            {field('Offset (mm)', 'offset')}{field('Width (mm)', 'width')}
            {operation.entity_type === 'door' && (
              <label className="inspector-field"><Text size="1" color="gray">Swing</Text>
                <Select.Root value={fields.swing} onValueChange={(swing) => setFields((current) => ({ ...current, swing }))}>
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
          </>
        )}
        {operation.entity_type === 'block' && (
          <>
            <Text size="1" color="gray">Catalog fixture · {operation.entity.block_id}</Text>
            {field('Position X (mm)', 'x')}{field('Position Y (mm)', 'y')}
            <label className="inspector-field"><Text size="1" color="gray">Rotation</Text>
              <Select.Root value={fields.rotation} onValueChange={(rotation) => setFields((current) => ({ ...current, rotation }))}>
                <Select.Trigger aria-label="Fixture rotation" />
                <Select.Content position="popper">
                  {[0, 90, 180, 270].map((rotation) => <Select.Item value={String(rotation)} key={rotation}>{rotation}°</Select.Item>)}
                </Select.Content>
              </Select.Root>
            </label>
          </>
        )}
        {operation.entity_type === 'custom_fixture' && (
          <>
            <label className="inspector-field"><Text size="1" color="gray">Fixture name</Text>
              <TextField.Root size="2" value={fields.name} onChange={(event) => setFields((current) => ({ ...current, name: event.currentTarget.value }))} aria-label="Fixture name" />
            </label>
            <label className="inspector-field"><Text size="1" color="gray">Category</Text>
              <Select.Root value={fields.category} onValueChange={(category) => setFields((current) => ({ ...current, category }))}>
                <Select.Trigger aria-label="Fixture category" />
                <Select.Content position="popper">
                  <Select.Item value="furniture">Furniture</Select.Item>
                  <Select.Item value="equipment">Equipment</Select.Item>
                </Select.Content>
              </Select.Root>
            </label>
            {operation.entity.shape === 'circle'
              ? field('Diameter (mm)', 'width')
              : <>{field('Width (mm)', 'width')}{field('Depth (mm)', 'depth')}</>}
            {field('Position X (mm)', 'x')}{field('Position Y (mm)', 'y')}
            {operation.entity.shape !== 'circle' && (
              <label className="inspector-field"><Text size="1" color="gray">Rotation</Text>
                <Select.Root value={fields.rotation} onValueChange={(rotation) => setFields((current) => ({ ...current, rotation }))}>
                  <Select.Trigger aria-label="Fixture rotation" />
                  <Select.Content position="popper">
                    {[0, 90, 180, 270].map((rotation) => <Select.Item value={String(rotation)} key={rotation}>{rotation}°</Select.Item>)}
                  </Select.Content>
                </Select.Root>
              </label>
            )}
            <label className="inspector-field"><Text size="1" color="gray">Room ID (optional)</Text>
              <TextField.Root size="2" value={fields.roomId} onChange={(event) => setFields((current) => ({ ...current, roomId: event.currentTarget.value }))} aria-label="Fixture room ID" />
            </label>
          </>
        )}
        {operation.entity_type === 'annotation' && (
          <>
            <label className="inspector-field"><Text size="1" color="gray">Text</Text>
              <TextField.Root size="2" value={fields.text} onChange={(event) => setFields((current) => ({ ...current, text: event.currentTarget.value }))} aria-label="Annotation text" />
            </label>
            {field('Position X (mm)', 'x')}{field('Position Y (mm)', 'y')}
          </>
        )}
        {operation.entity_type === 'dimension' && (
          <>
            <Text size="1" color="gray">Measured length · {Math.hypot(
              operation.entity.end[0] - operation.entity.start[0],
              operation.entity.end[1] - operation.entity.start[1],
            ).toFixed(1)} mm</Text>
            {field('Start X (mm)', 'startX')}{field('Start Y (mm)', 'startY')}
            {field('End X (mm)', 'endX')}{field('End Y (mm)', 'endY')}
            {field('Offset (mm)', 'offset')}
          </>
        )}
        {(operation.entity_type === 'block' || operation.entity_type === 'custom_fixture') && (
          <>
            <Text size="1" weight="medium">Duplicate and arrange</Text>
            <Flex gap="2" wrap="wrap">
              <Button type="button" size="1" variant="soft" disabled={busy || disabled}
                onClick={() => transformFixtures([[1000, 0]])}>
                Copy 1 m right
              </Button>
              <Button type="button" size="1" variant="soft" disabled={busy || disabled}
                onClick={() => transformFixtures([[drawing.boundary.width_mm - 2 * operation.entity.position[0], 0]])}>
                Mirror across vertical centerline
              </Button>
              <Button type="button" size="1" variant="soft" disabled={busy || disabled}
                onClick={() => transformFixtures([[0, drawing.boundary.height_mm - 2 * operation.entity.position[1]]])}>
                Mirror across horizontal centerline
              </Button>
            </Flex>
            <Flex gap="2">
              <label className="inspector-field"><Text size="1" color="gray">Copies</Text>
                <InspectorNumberField label="Array copies" value={fields.arrayCount}
                  onChange={(arrayCount) => setFields((current) => ({ ...current, arrayCount }))} />
              </label>
              <label className="inspector-field"><Text size="1" color="gray">Spacing X (mm)</Text>
                <InspectorNumberField label="Array spacing X" value={fields.arrayDx}
                  onChange={(arrayDx) => setFields((current) => ({ ...current, arrayDx }))} />
              </label>
              <label className="inspector-field"><Text size="1" color="gray">Spacing Y (mm)</Text>
                <InspectorNumberField label="Array spacing Y" value={fields.arrayDy}
                  onChange={(arrayDy) => setFields((current) => ({ ...current, arrayDy }))} />
              </label>
            </Flex>
            <Button type="button" size="2" variant="soft" disabled={busy || disabled} onClick={arrayFixtures}>
              Create linear array
            </Button>
          </>
        )}
      </div>
      {(error ?? serverError) && <InlineError>{error ?? serverError}</InlineError>}
      <Flex justify="between" gap="2" className="property-inspector__actions">
        <Button
          type="button"
          size="2"
          variant="soft"
          color="red"
          onClick={() => onDelete({ action: 'delete', entity_type: operation.entity_type, id: operation.entity.id })}
          disabled={busy || disabled}
        >
          Delete
        </Button>
        <Flex gap="2">
        <Button type="button" size="2" variant="soft" color="gray" onClick={onClose} disabled={busy}>Cancel</Button>
        <Button type="button" size="2" loading={busy} disabled={busy || disabled} onClick={save}>Save change</Button>
        </Flex>
      </Flex>
    </section>
  )
}

function ReferenceChips({
  references,
  onRemove,
}: {
  references: EntityReference[]
  onRemove?: (id: string) => void
}) {
  return (
    <ul className="reference-chips" aria-label="Referenced drawing entities">
      {references.map((reference) => (
        <li key={reference.id}>
          <Badge size="2" variant="soft" color="indigo" radius="full" className="reference-chip">
            <CursorArrowIcon aria-hidden="true" />
            {referenceLabel(reference)}
            {onRemove && (
              <IconButton
                size="1"
                variant="ghost"
                color="indigo"
                radius="full"
                type="button"
                aria-label={`Remove reference ${referenceLabel(reference)}`}
                onClick={() => onRemove(reference.id)}
              >
                <Cross2Icon width="12" height="12" />
              </IconButton>
            )}
          </Badge>
        </li>
      ))}
    </ul>
  )
}

function MessageList({ messages, entries }: { messages: ProjectMessage[]; entries: HistoryEntry[] }) {
  const changeNames = useMemo(
    () => new Map(entries.map((entry, index) => [entry.id.toLowerCase(), changeNumber(index)])),
    [entries],
  )

  if (messages.length === 0) {
    return (
      <div className="thread-empty">
        <p className="thread-empty__title">Describe one change to the plan.</p>
        <p className="thread-empty__hint">Click rooms, walls or fixtures on the plan to point at them.</p>
      </div>
    )
  }

  // Accept, restore, undo and manual-edit events are stored without a run. Consecutive
  // events collapse into one row so drawing changes never crowd out the conversation.
  const items: ({ kind: 'message'; message: ProjectMessage; index: number } |
    { kind: 'events'; events: { message: ProjectMessage; text: string }[]; index: number })[] = []
  messages.forEach((message, index) => {
    if (message.role !== 'user' && message.run_id === null) {
      const event = { message, text: humanizeIds(eventText(message.content), changeNames) }
      const last = items.at(-1)
      if (last?.kind === 'events') last.events.push(event)
      else items.push({ kind: 'events', events: [event], index })
    } else {
      items.push({ kind: 'message', message, index })
    }
  })

  return (
    <ol className="thread-list" aria-label="Conversation history">
      {items.map((item) => {
        if (item.kind === 'events') {
          const latest = item.events.at(-1)!
          if (item.events.length === 1) {
            return <ThreadEvent key={`event-${item.index}`} text={latest.text} createdAt={latest.message.created_at} />
          }
          return (
            <li className="thread-event-group" key={`events-${item.index}`}>
              <details>
                <summary className="thread-event">
                  {eventIcon(latest.text)}
                  <span className="thread-event__text" title={latest.text}>{latest.text}</span>
                  <span className="thread-event__count">+{item.events.length - 1}</span>
                  <time dateTime={latest.message.created_at}>{formatTime(latest.message.created_at)}</time>
                </summary>
                <ol className="thread-event-group__list" aria-label={`${item.events.length} drawing changes`}>
                  {item.events.slice(0, -1).reverse().map((event, offset) => (
                    <ThreadEvent key={offset} text={event.text} createdAt={event.message.created_at} />
                  ))}
                </ol>
              </details>
            </li>
          )
        }
        const { message, index } = item
        const isUser = message.role === 'user'
        const key = `${message.created_at}-${index}`
        const split = isUser
          ? splitReferencedMessage(message.content)
          : { text: humanizeIds(message.content, changeNames), references: [] }
        const { references } = split
        const { text, label } = isUser ? displayUserText(split.text) : { text: split.text, label: null }
        return (
          <li className={`message message--${isUser ? 'user' : 'assistant'}`} key={key}>
            {!isUser && (
              <span className="message__avatar" aria-hidden="true"><BrandGlyph /></span>
            )}
            <div className="message__body">
              <span className="visually-hidden">{isUser ? 'You' : 'DraftForge'}: </span>
              {label && <span className="message__label">{label}</span>}
              <p title={label ? message.content : undefined}>{text}</p>
              {references.length > 0 && <ReferenceChips references={references} />}
            </div>
          </li>
        )
      })}
    </ol>
  )
}

function ThreadEvent({ text, createdAt }: { text: string; createdAt: string }) {
  return (
    <li className="thread-event">
      {eventIcon(text)}
      <span className="thread-event__text" title={text}>{text}</span>
      <time dateTime={createdAt}>{formatTime(createdAt)}</time>
    </li>
  )
}

const ANSWER_OPTION = 'answer_option'
// Failures the AI cannot fix by editing the drawing.
const NON_RESOLVABLE = new Set([
  'cloud_policy_denied', 'provider_error', 'provider_unavailable', 'unsupported_capability', 'internal_error',
])

// Run limits and transient failures: retrying the same request is the useful action.
const RETRYABLE = new Set([
  'model_call_budget', 'tool_budget', 'operation_budget', 'run_timeout', 'provider_timeout', 'output_limit',
  'export_failed',
])

function runPrompt(run: AgentRun, messages: ProjectMessage[]): string {
  const sent = messages.find((message) => message.role === 'user' && message.run_id === run.id)?.content ?? ''
  return rootRequest(sent)
}

/** A reply to the AI's question starts a new run, so it restates the request and the question. */
function answerPrompt(run: AgentRun, messages: ProjectMessage[], answer: string): string {
  const original = runPrompt(run, messages)
  return `${original ? `${original}\n\n` : ''}You asked: ${run.summary ?? ''}\nMy answer: ${answer}`
}

function resolvePrompt(run: AgentRun, messages: ProjectMessage[], problems: RunIssue[]): string {
  const original = runPrompt(run, messages)
  const listed = problems.slice(0, 8).map((issue) => `- ${issue.message}`).join('\n')
  return `${original ? `My last request was: "${original}". ` : ''}It failed with these problems:\n${listed}\n` +
    'Resolve them: move, rotate, resize or remove things first. If a plan rule still blocks the ' +
    'request, ask me which rule to change and give me options.'
}

function CustomAnswer({
  disabled,
  placeholder,
  onSubmit,
}: {
  disabled: boolean
  placeholder: string
  onSubmit: (answer: string) => void
}) {
  const [value, setValue] = useState('')
  const answer = value.trim()
  return (
    <form
      className="run-card__answer"
      onSubmit={(event) => {
        event.preventDefault()
        if (!answer || disabled) return
        onSubmit(answer)
        setValue('')
      }}
    >
      <input
        className="run-card__answer-input"
        aria-label="Your own answer"
        placeholder={placeholder}
        value={value}
        disabled={disabled}
        onChange={(event) => setValue(event.target.value)}
      />
      <IconButton type="submit" size="1" variant="soft" aria-label="Send answer" disabled={disabled || !answer}>
        <ArrowRightIcon aria-hidden="true" />
      </IconButton>
    </form>
  )
}

function RunTrace({ steps }: { steps: RunTraceStep[] }) {
  const modelCalls = steps.filter((step) => step.kind === 'model').length
  const toolSteps = steps.filter((step) => step.kind === 'tool')
  const failed = toolSteps.filter((step) => !step.ok).length
  return (
    <details className="run-trace">
      <summary>
        {modelCalls} model {modelCalls === 1 ? 'call' : 'calls'} · {toolSteps.length} tool{' '}
        {toolSteps.length === 1 ? 'call' : 'calls'}
        {failed > 0 && ` · ${failed} rejected`}
      </summary>
      <ol className="run-trace__list" aria-label="Agent steps">
        {steps.map((step, index) => (
          <li key={index} className="run-trace__step" data-kind={step.kind} data-ok={step.ok}>
            <span className="run-trace__name">{step.kind === 'model' ? `model · ${step.name}` : step.name}</span>
            {step.detail && <span className="run-trace__detail" title={step.detail}>{step.detail}</span>}
          </li>
        ))}
      </ol>
    </details>
  )
}

function RunSummary({
  run,
  isActive,
  pollingError,
  messages,
  canAct,
  onSend,
  onOpenRules,
}: {
  run: AgentRun | null
  isActive: boolean
  pollingError: string | null
  messages: ProjectMessage[]
  canAct: boolean
  onSend: (prompt: string) => void
  onOpenRules: () => void
}) {
  if (!run) return null

  const options = run.issues.filter((issue) => issue.code === ANSWER_OPTION)
  const errors = run.issues.filter((issue) => issue.severity === 'error')
  const warnings = run.issues.filter((issue) => issue.severity !== 'error' && issue.code !== ANSWER_OPTION)
  const asking = run.status === 'needs_clarification' && !isActive
  const stuck = !isActive && (run.status === 'failed' || run.status === 'unsupported' || run.status === 'timed_out')
  const canRetry = stuck && run.issues.some((issue) => RETRYABLE.has(issue.code)) && runPrompt(run, messages) !== ''
  const canResolve = stuck && !canRetry && !run.issues.some((issue) => NON_RESOLVABLE.has(issue.code))
  const summaryInThread = messages.some((message) => message.role !== 'user' && message.content === run.summary)

  return (
    <article className="run-card" data-status={run.status} aria-live="polite" aria-label="Latest run">
      <div className="run-card__head">
        <Badge color={STATUS_COLORS[run.status] ?? 'gray'} variant="soft" size="1">
          {statusLabel(run.status)}
        </Badge>
        {asking && <span className="run-card__title">Pick an answer to continue</span>}
        {stuck && <span className="run-card__title">No change was made</span>}
        <span className="run-card__model">
          {run.provider_id} · {run.model_id}
        </span>
      </div>
      {isActive && (
        <WorkProgress key={run.id} label={run.status === 'queued' ? 'Waiting to start' : 'Revising the drawing'} />
      )}
      {run.summary && !summaryInThread && <p className="run-card__text">{run.summary}</p>}
      {pollingError && isActive && (
        <p className="run-card__note" role="status">
          Reconnecting to the run…
        </p>
      )}
      {errors.length > 0 && (
        <ul className="issue-list" data-tone="danger" aria-label="Validation errors">
          {errors.map((issue, index) => <li key={`${issue.code}-${index}`}>{issue.message}</li>)}
        </ul>
      )}
      {asking && (
        <>
          {options.length > 0 && (
            <div className="run-card__choices" role="group" aria-label="Answer the question">
              {options.map((option, index) => (
                <button
                  key={`${option.message}-${index}`}
                  type="button"
                  className="run-choice"
                  disabled={!canAct}
                  onClick={() => onSend(answerPrompt(run, messages, option.message))}
                >
                  <span className="run-choice__index" aria-hidden="true">{index + 1}</span>
                  <span className="run-choice__label">{option.message}</span>
                  <ArrowRightIcon className="run-choice__go" aria-hidden="true" />
                </button>
              ))}
            </div>
          )}
          <div className="run-card__footer">
            <CustomAnswer
              disabled={!canAct}
              placeholder={options.length ? 'Or type your own answer…' : 'Type your answer…'}
              onSubmit={(answer) => onSend(answerPrompt(run, messages, answer))}
            />
            <Button type="button" size="1" variant="ghost" color="gray" onClick={onOpenRules}>
              <MixerHorizontalIcon aria-hidden="true" /> Plan rules…
            </Button>
          </div>
        </>
      )}
      {stuck && (
        <div className="run-card__footer" role="group" aria-label="Resolve the failure">
          {canRetry && (
            <Button
              type="button"
              size="1"
              variant="soft"
              disabled={!canAct}
              onClick={() => onSend(runPrompt(run, messages))}
            >
              <ReloadIcon aria-hidden="true" /> Try again
            </Button>
          )}
          {canResolve && (
            <Button
              type="button"
              size="1"
              variant="soft"
              disabled={!canAct}
              onClick={() => onSend(resolvePrompt(run, messages, errors.length ? errors : [
                { code: 'summary', entity_ids: [], message: run.summary ?? 'No change was made.', severity: 'error' }]))}
            >
              <MagicWandIcon aria-hidden="true" /> Ask AI to resolve
            </Button>
          )}
          <Button type="button" size="1" variant="soft" color="gray" onClick={onOpenRules}>
            <MixerHorizontalIcon aria-hidden="true" /> Plan rules…
          </Button>
        </div>
      )}
      {!isActive && run.trace && run.trace.length > 0 && <RunTrace steps={run.trace} />}
      {warnings.length > 0 && (
        <details className="run-card__warnings">
          <summary>
            <ExclamationTriangleIcon aria-hidden="true" />
            {warnings.length === 1 ? '1 warning to review' : `${warnings.length} warnings to review`}
          </summary>
          <ul className="issue-list">
            {warnings.map((issue, index) => <li key={`${issue.code}-${index}`}>{issue.message}</li>)}
          </ul>
        </details>
      )}
    </article>
  )
}

function Workspace({
  themeMenu,
}: {
  themeMenu: ReactNode
}) {
  const [projects, setProjects] = useState<ProjectSummary[]>([])
  const [providers, setProviders] = useState<ProviderProfile[]>([])
  const [project, setProject] = useState<ProjectDetail | null>(null)
  const [selectedProjectId, setSelectedProjectId] = useState('')
  const [history, setHistory] = useState<DrawingHistory | null>(null)
  const [messages, setMessages] = useState<ProjectMessage[]>([])
  const [run, setRun] = useState<AgentRun | null>(null)
  const [activeRunId, setActiveRunId] = useState<string | null>(null)
  const [providerId, setProviderId] = useState('')
  const [policySaving, setPolicySaving] = useState(false)
  const [providersLoaded, setProvidersLoaded] = useState(false)
  const [prompt, setPrompt] = useState('')
  const [references, setReferences] = useState<EntityReference[]>([])
  const [interactionMode, setInteractionMode] = useState<InteractionMode>('reference')
  const [selection, setSelection] = useState<SelectionMap | null>(null)
  const [revisionState, setRevisionState] = useState<RevisionState | null>(null)
  const [inspectedId, setInspectedId] = useState<string | null>(null)
  const [catalog, setCatalog] = useState<CatalogBlock[] | null>(null)
  const [rulesOpen, setRulesOpen] = useState(false)
  const [rulesError, setRulesError] = useState<string | null>(null)
  const [catalogLoading, setCatalogLoading] = useState(false)
  const [catalogError, setCatalogError] = useState<string | null>(null)
  const [paletteOpen, setPaletteOpen] = useState(false)
  const [placement, setPlacement] = useState<CatalogBlock | null>(null)
  const [customPlacement, setCustomPlacement] = useState<CustomFixtureDraft | null>(null)
  const [fixtureDraft, setFixtureDraft] = useState<DrawnFixtureShape | null>(null)
  const [roomDraft, setRoomDraft] = useState<{ min: [number, number]; max: [number, number] } | null>(null)
  const [noteDraft, setNoteDraft] = useState<[number, number] | null>(null)
  const [splitDraft, setSplitDraft] = useState<RoomSplit | null>(null)
  const [splitPreview, setSplitPreview] = useState<RoomSplit | null>(null)
  function clearDrafts() {
    setFixtureDraft(null)
    setRoomDraft(null)
    setSplitDraft(null)
    setSplitPreview(null)
    setNoteDraft(null)
  }
  const [drawingElementsOpen, setDrawingElementsOpen] = useState(false)
  const [paletteGhost, setPaletteGhost] = useState<SvgPoint[] | null>(null)
  const [canvasError, setCanvasError] = useState<string | null>(null)
  const [planDraft, setPlanDraft] = useState<PlanDraft | null>(null)
  const [zoom, setZoom] = useState(1)
  const [showSetup, setShowSetup] = useState(true)
  const [initialLoading, setInitialLoading] = useState(true)
  const [projectLoading, setProjectLoading] = useState(false)
  // Refreshes after an edit or undo keep the current workspace on screen.
  const [quietRefresh, setQuietRefresh] = useState(false)
  const [creating, setCreating] = useState(false)
  const [draftBusy, setDraftBusy] = useState(false)
  const [manualSaving, setManualSaving] = useState(false)
  const [sending, setSending] = useState(false)
  const [navigating, setNavigating] = useState(false)
  const [setupError, setSetupError] = useState<string | null>(null)
  const [draftError, setDraftError] = useState<string | null>(null)
  const [composerError, setComposerError] = useState<string | null>(null)
  const [inspectorError, setInspectorError] = useState<string | null>(null)
  const [providerError, setProviderError] = useState<string | null>(null)
  const [pollingError, setPollingError] = useState<string | null>(null)
  const [historyError, setHistoryError] = useState<string | null>(null)
  const [mobileView, setMobileView] = useState<'chat' | 'plan'>('chat')
  const [seenPlan, setSeenPlan] = useState<string | null>(null)
  const { width: railWidth, setWidth: setRailWidth } = useRailWidth()
  const { toasts, notify, dismiss } = useToasts()
  const workspaceRequest = useRef(0)
  const selectedProjectRef = useRef('')
  const promptRef = useRef<HTMLTextAreaElement>(null)
  const composerRef = useRef<HTMLFormElement>(null)
  const threadRef = useRef<HTMLDivElement>(null)
  const canvasSvgRef = useRef<SVGSVGElement>(null)
  const manualSaveInFlight = useRef(false)
  const historyNavigationInFlight = useRef(false)

  const loadWorkspace = useCallback(async (projectId: string, options?: { preserveZoom?: boolean }) => {
    const requestId = ++workspaceRequest.current
    setProjectLoading(true)
    setQuietRefresh(Boolean(options?.preserveZoom))
    try {
      const [nextProject, historyResult] = await Promise.all([
        getProject(projectId),
        getHistory(projectId).then(
          (value) => ({ value, error: null }),
          (error: unknown) => ({ value: null, error: messageFromError(error) }),
        ),
      ])
      if (requestId !== workspaceRequest.current) return
      selectedProjectRef.current = projectId
      setSelectedProjectId(projectId)
      setProject(nextProject)
      const historyMatches = historyResult.value?.current_id === nextProject.active_revision_id &&
        (nextProject.active_revision_id === null ||
          historyResult.value.entries.some((entry) => entry.id === nextProject.active_revision_id))
      const nextHistory = historyMatches ? historyResult.value : null
      setHistory(nextHistory)
      setHistoryError(historyResult.error
        ? `History is unavailable. ${historyResult.error}`
        : nextHistory ? null : 'The drawing changed while loading. Reload the workspace.')
      setMessages(nextProject.messages)
      setRun(nextProject.active_run)
      setActiveRunId(nextProject.active_run?.id ?? null)
      setShowSetup(false)
      if (!options?.preserveZoom) {
        setZoom(1)
        setInteractionMode('reference')
        setPlacement(null)
        setPaletteOpen(false)
        setPaletteGhost(null)
        setCanvasError(null)
      }
    } finally {
      if (requestId === workspaceRequest.current) setProjectLoading(false)
    }
  }, [])

  const refreshProviders = useCallback(async () => {
    try {
      const result = await listProviders()
      setProviders(result.providers)
      setProviderError(null)
    } catch (error) {
      setProviderError(messageFromError(error))
    } finally {
      setProvidersLoaded(true)
    }
  }, [])

  // Provider health refreshes on its own: when the window regains focus and every 30 s while visible.
  useEffect(() => {
    const refreshIfVisible = () => {
      if (document.visibilityState === 'visible') void refreshProviders()
    }
    const timer = window.setInterval(refreshIfVisible, 30_000)
    window.addEventListener('focus', refreshIfVisible)
    document.addEventListener('visibilitychange', refreshIfVisible)
    return () => {
      window.clearInterval(timer)
      window.removeEventListener('focus', refreshIfVisible)
      document.removeEventListener('visibilitychange', refreshIfVisible)
    }
  }, [refreshProviders])

  useEffect(() => {
    let cancelled = false
    void (async () => {
      try {
        const result = await listProjects()
        if (cancelled) return
        setProjects(result.projects)
        if (result.projects.length > 0) {
          await loadWorkspace(result.projects[0].id)
        }
      } catch (error) {
        if (!cancelled) notify(`Could not load projects. ${messageFromError(error)}`)
      } finally {
        if (!cancelled) setInitialLoading(false)
      }
    })()
    void listProviders()
      .then((result) => {
        if (cancelled) return
        setProviders(result.providers)
        setProviderError(null)
      })
      .catch((error: unknown) => {
        if (!cancelled) setProviderError(messageFromError(error))
      })
      .finally(() => {
        if (!cancelled) setProvidersLoaded(true)
      })

    return () => {
      cancelled = true
      workspaceRequest.current += 1
    }
  }, [loadWorkspace, notify])

  useEffect(() => {
    if (!activeRunId) return
    let cancelled = false
    let timer: ReturnType<typeof setTimeout> | undefined

    const poll = async () => {
      let latestRun: AgentRun
      try {
        latestRun = await getRun(activeRunId)
      } catch (error) {
        if (cancelled) return
        setPollingError(messageFromError(error))
        timer = setTimeout(poll, 2000)
        return
      }

      if (cancelled) return
      setRun(latestRun)
      setPollingError(null)
      if (isRunningStatus(latestRun.status)) {
        timer = setTimeout(poll, 1000)
        return
      }

      setActiveRunId(null)
      try {
        await loadWorkspace(latestRun.project_id)
        if (selectedProjectRef.current === latestRun.project_id) {
          setRun(latestRun)
          if (latestRun.status === 'succeeded') setMobileView('plan')
        }
      } catch (error) {
        if (selectedProjectRef.current === latestRun.project_id) {
          notify(`Could not reload the project. ${messageFromError(error)}`)
          setRun(latestRun)
        }
      }
    }

    void poll()
    return () => {
      cancelled = true
      if (timer) clearTimeout(timer)
    }
  }, [activeRunId, loadWorkspace, notify])

  useEffect(() => {
    const draftId = planDraft?.id
    if (!draftId || (planDraft.status !== 'queued' && planDraft.status !== 'running')) return
    let cancelled = false
    let timer: ReturnType<typeof setTimeout> | undefined

    const poll = async () => {
      try {
        const latest = await getPlanDraft(draftId)
        if (cancelled) return
        setPlanDraft(latest)
        if (latest.status === 'queued' || latest.status === 'running') {
          timer = setTimeout(poll, 1000)
        }
      } catch (error) {
        if (cancelled) return
        notify(`Could not refresh the plan draft. ${messageFromError(error)}`, 'warning')
        timer = setTimeout(poll, 2000)
      }
    }

    timer = setTimeout(poll, 400)
    return () => {
      cancelled = true
      if (timer) clearTimeout(timer)
    }
  }, [planDraft?.id, planDraft?.status, notify])

  const activeRevisionId = project?.active_revision_id ?? null
  // Entities can only be referenced on the active revision, because generation always edits it.
  useEffect(() => {
    if (!activeRevisionId) return
    let cancelled = false
    getSelectionMap(activeRevisionId)
      .then((map) => {
        if (!cancelled) setSelection(map)
      })
      .catch((error: unknown) => {
        if (!cancelled) notify(`Entity picking is unavailable. ${messageFromError(error)}`, 'warning')
      })
    return () => {
      cancelled = true
    }
  }, [activeRevisionId, notify])

  useEffect(() => {
    if (!activeRevisionId) return
    let cancelled = false
    getRevisionState(activeRevisionId)
      .then((state) => {
        if (!cancelled) setRevisionState(state)
      })
      .catch((error: unknown) => {
        if (!cancelled) notify(`Entity properties are unavailable. ${messageFromError(error)}`, 'warning')
      })
    return () => {
      cancelled = true
    }
  }, [activeRevisionId, notify])

  // Keep the newest message and run status in view.
  useEffect(() => {
    const thread = threadRef.current
    if (thread) thread.scrollTop = thread.scrollHeight
  }, [messages, run?.status, run?.id])

  const activeSelection = selection?.revision_id === activeRevisionId ? selection : null
  let fixtureDraftGhost: SvgPoint[] | null = null
  const roomGhost = roomDraft ?? (splitDraft ? splitArea(splitPreview ?? splitDraft) : null)
  if (roomGhost && activeSelection && hasCoordinateTransform(activeSelection)) {
    const { min, max } = roomGhost
    fixtureDraftGhost = ([min, [max[0], min[1]], max, [min[0], max[1]]] as [number, number][])
      .map((point) => modelToSvg(point, activeSelection))
  }
  if (fixtureDraft && activeSelection && hasCoordinateTransform(activeSelection)) {
    fixtureDraftGhost = customFixtureOutline({
      name: '', category: 'furniture', rotation_deg: 0, shape: fixtureDraft.shape,
      width_mm: fixtureDraft.width_mm, depth_mm: fixtureDraft.depth_mm,
    }, fixtureDraft.position, activeSelection)
  }
  const activeRevisionState =
    revisionState?.revision_id === activeRevisionId ? revisionState : null
  const inspectedOperation = findInspectableOperation(activeRevisionState, inspectedId)
  // Dock the properties panel away from the selected item so its resize handles stay reachable.
  const inspectedOutline = selection?.entities.find((entity) => entity.id === inspectedId)?.outline
  const inspectorSide: 'left' | 'right' = inspectedOutline?.length && selection &&
    inspectedOutline.reduce((sum, [x]) => sum + x, 0) / inspectedOutline.length > selection.view_box[0] * 0.55
    ? 'left' : 'right'
  const draftPreviewIsActive =
    planDraft?.status === 'review_required' && planDraft.candidate !== null
  const availableIds = useMemo(
    () => new Set(activeSelection?.entities.map((entity) => entity.id) ?? []),
    [activeSelection],
  )
  // Drop references that no longer exist after the active revision changes.
  const liveReferences = useMemo(
    () => references.filter((reference) => availableIds.has(reference.id)),
    [references, availableIds],
  )
  const selectedIds = useMemo(() => new Set(liveReferences.map((reference) => reference.id)), [liveReferences])

  const cloudAllowed = project?.inference_policy === 'CLOUD_ALLOWED'
  // Default to a provider this project may already use, preferring a healthy one.
  const selectedProvider =
    providers.find((provider) => provider.provider_id === providerId) ??
    providers.find((provider) =>
      (cloudAllowed || provider.deployment_class !== 'cloud') && provider.health.available !== false) ??
    providers.find((provider) => cloudAllowed || provider.deployment_class !== 'cloud') ??
    providers[0]
  const needsCloudConsent = Boolean(selectedProvider?.deployment_class === 'cloud' && !cloudAllowed)
  const historyIndex = history?.entries.findIndex((entry) => entry.id === activeRevisionId) ?? -1
  const historyReady = Boolean(history && history.current_id === activeRevisionId && historyIndex >= 0)
  const canNavigateHistory = Boolean(
    project && historyReady && !showSetup && !draftPreviewIsActive &&
      !activeRunId && !projectLoading && !manualSaving && !sending && !navigating,
  )
  const undoEntry = history?.entries[historyIndex - 1]
  const redoEntry = history?.entries[historyIndex + 1]
  const composerLocked =
    !selectedProvider ||
    selectedProvider.health.available === false ||
    needsCloudConsent ||
    !historyReady ||
    projectLoading ||
    Boolean(activeRunId) ||
    sending ||
    manualSaving ||
    navigating
  const canRun = Boolean(
    project &&
      activeRevisionId &&
      selectedProvider &&
      selectedProvider.health.available !== false &&
      !needsCloudConsent &&
      historyReady &&
      !activeRunId &&
      !projectLoading &&
      !sending &&
      !manualSaving &&
      !navigating,
  )
  const canGenerate = canRun && Boolean(prompt.trim())
  const canEditRevision = Boolean(
    project && activeRevisionId && historyReady &&
      activeSelection && activeRevisionState && !draftPreviewIsActive &&
      !activeRunId && !projectLoading && !manualSaving && !sending && !navigating,
  )
  const canvasEditable = canEditRevision && hasCoordinateTransform(activeSelection)
  const hasPreview = Boolean(activeRevisionId || draftPreviewIsActive)
  const planSignature = draftPreviewIsActive ? `draft:${planDraft?.id}` : activeRevisionId
  const planHasNews = mobileView === 'chat' && planSignature !== null && planSignature !== seenPlan

  function showView(view: 'chat' | 'plan') {
    setMobileView(view)
    if (view === 'plan') setSeenPlan(planSignature)
  }

  function toggleReference(entity: SelectableEntity) {
    setReferences((current) => {
      const live = current.filter((reference) => availableIds.has(reference.id))
      if (live.some((reference) => reference.id === entity.id)) {
        return live.filter((reference) => reference.id !== entity.id)
      }
      if (live.length >= MAX_REFERENCES) return live
      return [...live, toReference(entity)]
    })
  }

  async function createPlanFromBrief(data: {
    name: string
    brief: string
    providerId: ProviderProfile['provider_id']
    authorizeCloud: boolean
  }) {
    setCreating(true)
    setSetupError(null)
    setDraftError(null)
    try {
      const draft = await createPlanDraft({
        name: data.name.trim(),
        brief: data.brief.trim(),
        provider_id: data.providerId,
        inference_policy: data.authorizeCloud ? 'CLOUD_ALLOWED' : 'LOCAL_ONLY',
      })
      setPlanDraft(draft)
    } catch (error) {
      setSetupError(messageFromError(error))
    } finally {
      setCreating(false)
    }
  }

  async function answerPlanQuestion(answer: string) {
    if (!planDraft) return
    setDraftBusy(true)
    setDraftError(null)
    try {
      setPlanDraft(await answerPlanDraft(planDraft.id, answer))
    } catch (error) {
      setDraftError(messageFromError(error))
    } finally {
      setDraftBusy(false)
    }
  }

  async function acceptPlanCandidate() {
    if (!planDraft) return
    setDraftBusy(true)
    setDraftError(null)
    try {
      const created = await acceptPlanDraft(planDraft.id)
      setPlanDraft(null)
      setProjects((current) => [...current.filter((item) => item.id !== created.id), created])
      await loadWorkspace(created.id)
    } catch (error) {
      setDraftError(messageFromError(error))
    } finally {
      setDraftBusy(false)
    }
  }

  async function discardPlanCandidate() {
    if (!planDraft) return
    setDraftBusy(true)
    setDraftError(null)
    try {
      await discardPlanDraft(planDraft.id)
      setPlanDraft(null)
    } catch (error) {
      setDraftError(messageFromError(error))
    } finally {
      setDraftBusy(false)
    }
  }

  function openRules() {
    setRulesError(null)
    setRulesOpen(true)
    if (!catalog && !catalogLoading) void loadCatalog()
  }

  async function loadCatalog() {
    setCatalogLoading(true)
    setCatalogError(null)
    try {
      const response = await listCatalogBlocks()
      if (response.blocks.length === 0) throw new Error('No approved components are available.')
      setCatalog(response.blocks)
    } catch (error) {
      setCatalogError(messageFromError(error))
    } finally {
      setCatalogLoading(false)
    }
  }

  function palettePosition(clientPoint: [number, number]): [number, number] | null {
    const svg = canvasSvgRef.current
    if (!svg || !activeSelection) throw new Error('The drawing is not ready for editing.')
    const sheet = svg.closest('.preview-sheet')
    const target = document.elementFromPoint(clientPoint[0], clientPoint[1])
    if (!sheet || !target || !sheet.contains(target)) return null
    return clientToModel(clientPoint, svg.getBoundingClientRect(), activeSelection)
  }

  function previewPaletteDrag(block: CatalogBlock, clientPoint: [number, number] | null) {
    if (!clientPoint || !activeSelection) {
      setPaletteGhost(null)
      return
    }
    try {
      const position = palettePosition(clientPoint)
      setPaletteGhost(position ? blockOutline(block, position, activeSelection) : null)
    } catch (error) {
      setPaletteGhost(null)
      setCanvasError(messageFromError(error))
    }
  }

  function placeComponent(block: CatalogBlock, position: [number, number]) {
    if (!canvasEditable || !activeRevisionState) {
      setCanvasError('The active drawing is not available for editing.')
      return
    }
    try {
      void saveManualEdit(createBlock(block, position, activeRevisionState.drawing), 'canvas')
    } catch (error) {
      setCanvasError(messageFromError(error))
    }
  }

  function beginCustomPlacement(fixture: CustomFixtureDraft) {
    setCustomPlacement(fixture)
    setPlacement(null)
    setDrawingElementsOpen(false)
    setPaletteOpen(false)
    setInteractionMode('place_custom')
    setCanvasError(null)
  }

  function placeCustomFixture(position: [number, number]) {
    if (!canvasEditable || !activeRevisionState || !customPlacement) {
      setCanvasError('The active drawing is not available for editing.')
      return
    }
    try {
      const operation = createCustomFixture(customPlacement, position, activeRevisionState.drawing)
      void saveManualEdit(operation, 'canvas')
    } catch (error) {
      setCanvasError(messageFromError(error))
    }
  }

  function createDimension(start: [number, number], end: [number, number]) {
    if (!canvasEditable) {
      setCanvasError('The active drawing is not available for editing.')
      return
    }
    if (Math.hypot(end[0] - start[0], end[1] - start[1]) < 0.1) {
      setCanvasError('Choose two different points for the dimension.')
      return
    }
    setCanvasError(null)
    void saveManualEdit({
      action: 'create',
      entity_type: 'dimension',
      entity: {
        id: `dimension_${crypto.randomUUID().replaceAll('-', '')}`,
        start: [
          Math.round(start[0] * 10) / 10,
          Math.round(start[1] * 10) / 10,
        ],
        end: [
          Math.round(end[0] * 10) / 10,
          Math.round(end[1] * 10) / 10,
        ],
        offset_mm: 500,
      },
    }, 'canvas')
  }

  async function addDrawnFixture(name: string, category: 'furniture' | 'equipment') {
    if (!fixtureDraft || !activeRevisionState) return
    const mode = interactionMode
    try {
      const operation = createCustomFixture({
        name,
        category,
        width_mm: fixtureDraft.width_mm,
        depth_mm: fixtureDraft.depth_mm,
        rotation_deg: 0,
        ...(fixtureDraft.shape === 'circle' ? { shape: 'circle' as const } : {}),
      }, fixtureDraft.position, activeRevisionState.drawing)
      // Stay in the drawing tool so several fixtures can be sketched in a row.
      if (await saveManualEdit(operation, 'canvas', mode)) clearDrafts()
    } catch (error) {
      setCanvasError(messageFromError(error))
    }
  }

  function createCanvasWall(start: [number, number], end: [number, number]) {
    try {
      void saveManualEdit(createWall(start, end), 'canvas', interactionMode)
    } catch (error) {
      setCanvasError(messageFromError(error))
    }
  }

  function createCanvasOpening(kind: 'door' | 'window', opening: HostedOpening) {
    void saveManualEdit(createOpening(kind, opening), 'canvas', interactionMode)
  }

  async function addNamedRoom(name: string) {
    if (!roomDraft) return
    if (await saveManualEdit(createRoom(name, roomDraft), 'canvas', interactionMode)) clearDrafts()
  }

  async function addNote(text: string) {
    if (!noteDraft) return
    if (await saveManualEdit(createNote(text, noteDraft), 'canvas', interactionMode)) clearDrafts()
  }

  function deleteCanvasEntity(entity: SelectableEntity) {
    if (!canvasEditable) return
    void saveManualEdit({ action: 'delete', entity_type: entity.kind, id: entity.id }, 'canvas', interactionMode)
  }

  function dropPaletteComponent(block: CatalogBlock, clientPoint: [number, number]) {
    setPaletteGhost(null)
    try {
      const position = palettePosition(clientPoint)
      if (!position) throw new Error('Drop the component on the drawing.')
      placeComponent(block, position)
    } catch (error) {
      setCanvasError(messageFromError(error))
    }
  }

  async function saveManualEdit(
    operation: ManualOperation | ManualOperation[] | null,
    source: 'inspector' | 'canvas' | 'rules' = 'inspector',
    nextMode: InteractionMode = 'move',
    requirements?: Requirements,
  ): Promise<boolean> {
    if (!project || !activeRevisionId || !canEditRevision ||
        manualSaveInFlight.current || historyNavigationInFlight.current) {
      const message = 'The active drawing is not available for editing.'
      if (source === 'canvas') setCanvasError(message)
      else if (source === 'rules') setRulesError(message)
      else setInspectorError(message)
      return false
    }
    manualSaveInFlight.current = true
    setManualSaving(true)
    setInspectorError(null)
    setCanvasError(null)
    setRulesError(null)
    let saved = false
    try {
      const updated = await applyManualEdit(project.id, activeRevisionId, operation, requirements)
      saved = true
      setProject((current) => current?.id === updated.id
        ? { ...current, ...updated, active_revision: null }
        : current)
      setHistory(null)
      setInspectedId(null)
      if (source === 'rules') setRulesOpen(false)
      await loadWorkspace(project.id, { preserveZoom: true })
      if (source === 'canvas') {
        setPlacement(null)
        setCustomPlacement(null)
        clearDrafts()
        setPaletteOpen(false)
        setDrawingElementsOpen(false)
        setPaletteGhost(null)
        setInteractionMode(nextMode)
      }
    } catch (error) {
      if (saved) {
        setSelection(null)
        setRevisionState(null)
        setHistoryError(`The change was saved, but the workspace could not refresh: ${messageFromError(error)}`)
      } else if (!(error instanceof ApiError) || error.status === 404 || error.status === 409 || error.status >= 500) {
        setHistory(null)
        setSelection(null)
        setRevisionState(null)
        setHistoryError(`The edit could not be confirmed. ${messageFromError(error)} Reload the workspace.`)
      } else if (source === 'canvas') {
        setCanvasError(messageFromError(error))
      } else if (source === 'rules') {
        setRulesError(messageFromError(error))
      } else {
        setInspectorError(messageFromError(error))
      }
    } finally {
      manualSaveInFlight.current = false
      setManualSaving(false)
    }
    return saved
  }

  async function createWorkspace(data: {
    name: string
    drawingFile: File | null
    requirementsFile: File | null
    authorizeCloud: boolean
  }) {
    const name = data.name.trim()
    if (!data.drawingFile || !data.requirementsFile) {
      setSetupError('Choose both a drawing JSON file and a requirements JSON file.')
      return
    }

    setCreating(true)
    setSetupError(null)
    try {
      const [drawing, requirements] = await Promise.all([
        readJsonFile(data.drawingFile, 'drawing'),
        readJsonFile(data.requirementsFile, 'requirements'),
      ])
      const created = await createProjectRequest({
        name,
        inference_policy: data.authorizeCloud ? 'CLOUD_ALLOWED' : 'LOCAL_ONLY',
        drawing,
        requirements,
      })
      setPlanDraft(null)
      const projectList = await listProjects()
      setProjects(projectList.projects)
      setSelectedProjectId(created.id)
      setReferences([])
      await loadWorkspace(created.id)
    } catch (error) {
      setSetupError(messageFromError(error))
    } finally {
      setCreating(false)
    }
  }

  async function createBlankWorkspace(data: { name: string; widthMm: number; depthMm: number; authorizeCloud: boolean }) {
    setCreating(true)
    setSetupError(null)
    try {
      const { drawing, requirements } = shellDrawing(data.widthMm, data.depthMm)
      const created = await createProjectRequest({
        name: data.name.trim(),
        inference_policy: data.authorizeCloud ? 'CLOUD_ALLOWED' : 'LOCAL_ONLY',
        drawing: drawing as unknown as Record<string, unknown>,
        requirements: requirements as unknown as Record<string, unknown>,
      })
      setPlanDraft(null)
      const projectList = await listProjects()
      setProjects(projectList.projects)
      setSelectedProjectId(created.id)
      setReferences([])
      await loadWorkspace(created.id)
      // A blank shell starts with the first build step ready to go.
      setInteractionMode('draw_wall')
    } catch (error) {
      setSetupError(messageFromError(error))
    } finally {
      setCreating(false)
    }
  }

  function submitPrompt(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const text = prompt.trim()
    if (!text) return
    // A typed reply to the AI's question keeps the question's context.
    void sendPrompt(run?.status === 'needs_clarification' ? answerPrompt(run, messages, text) : text, true)
  }

  async function sendPrompt(text: string, fromComposer = false) {
    if (!project || !selectedProvider || !text.trim() || !canRun || historyNavigationInFlight.current) return

    setSending(true)
    setComposerError(null)
    setPollingError(null)
    try {
      const newRun = await generate(project.id, {
        prompt: text.trim().slice(0, 4000),
        base_revision_id: activeRevisionId ?? '',
        provider_id: selectedProvider.provider_id,
        ...(fromComposer && liveReferences.length > 0
          ? { references: liveReferences.map((reference) => reference.id) } : {}),
      })
      if (fromComposer) {
        setPrompt('')
        setReferences([])
      }
      setRun(newRun)
      setActiveRunId(newRun.id)
      const latestProject = await getProject(project.id)
      setProject(latestProject)
      setMessages(latestProject.messages)
    } catch (error) {
      setComposerError(messageFromError(error))
      if (!(error instanceof ApiError) || error.status === 404 || error.status === 409 || error.status >= 500) {
        setHistory(null)
        setHistoryError(`The run state may have changed. ${messageFromError(error)} Reload the workspace.`)
      }
    } finally {
      setSending(false)
    }
  }

  function sendOnEnter(event: ReactKeyboardEvent<HTMLTextAreaElement>) {
    if (event.key !== 'Enter' || event.shiftKey || event.nativeEvent.isComposing) return
    event.preventDefault()
    if (canGenerate) composerRef.current?.requestSubmit()
  }

  const handleHistoryNavigate = useCallback(async (entryId: string) => {
    if (!project || !activeRevisionId || !canNavigateHistory ||
        manualSaveInFlight.current || historyNavigationInFlight.current) return
    if (entryId === activeRevisionId) return
    historyNavigationInFlight.current = true
    setNavigating(true)
    setHistoryError(null)
    let changed = false
    try {
      const updated = await navigateHistory(project.id, entryId, activeRevisionId)
      changed = true
      setProject((current) => current?.id === updated.id
        ? { ...current, ...updated, active_revision: null }
        : current)
      setHistory(null)
      setSelection(null)
      setRevisionState(null)
      setReferences([])
      setInspectedId(null)
      setInspectorError(null)
      setPaletteOpen(false)
      setPlacement(null)
      setPaletteGhost(null)
      setCanvasError(null)
      setInteractionMode('reference')
      await loadWorkspace(project.id, { preserveZoom: true })
    } catch (error) {
      setHistory(null)
      setSelection(null)
      setRevisionState(null)
      setHistoryError(changed
        ? `The drawing changed, but the workspace could not refresh. ${messageFromError(error)}`
        : `Could not change history. ${messageFromError(error)}`)
    } finally {
      historyNavigationInFlight.current = false
      setNavigating(false)
    }
  }, [activeRevisionId, canNavigateHistory, loadWorkspace, project])

  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if (event.defaultPrevented || event.isComposing || event.altKey || !(event.metaKey || event.ctrlKey)) return
      const target = event.target instanceof Element ? event.target : null
      if (target?.closest('input, textarea, select, [role="textbox"], [contenteditable]:not([contenteditable="false"])')) return
      const key = event.key.toLowerCase()
      const entry = key === 'z'
        ? event.shiftKey ? redoEntry : undoEntry
        : key === 'y' && event.ctrlKey && !event.metaKey && !event.shiftKey ? redoEntry : undefined
      if (!entry || !canNavigateHistory) return
      event.preventDefault()
      void handleHistoryNavigate(entry.id)
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [canNavigateHistory, handleHistoryNavigate, redoEntry, undoEntry])

  async function reloadHistory() {
    if (!project || historyNavigationInFlight.current) return
    setHistoryError(null)
    try {
      await loadWorkspace(project.id, { preserveZoom: true })
    } catch (error) {
      setHistoryError(`Could not reload the workspace. ${messageFromError(error)}`)
    }
  }

  function handleProjectChange(id: string) {
    if (!id || id === selectedProjectId || manualSaveInFlight.current || historyNavigationInFlight.current) return
    selectedProjectRef.current = id
    setSelectedProjectId(id)
    setProject(null)
    setHistory(null)
    setHistoryError(null)
    setMessages([])
    setReferences([])
    setRun(null)
    setActiveRunId(null)
    setComposerError(null)
    setInspectedId(null)
    void loadWorkspace(id).catch((error: unknown) =>
      notify(`Could not open the project. ${messageFromError(error)}`),
    )
  }

  function openSetup() {
    setSetupError(null)
    setShowSetup(true)
    setMobileView('chat')
  }

  const TOOL_MODES: Partial<Record<ToolId, InteractionMode>> = {
    move: 'move', inspect: 'inspect', reference: 'reference',
    wall: 'draw_wall', room: 'draw_room', door: 'draw_door', window: 'draw_window',
    rectangle: 'draw_rectangle', circle: 'draw_circle', dimension: 'dimension', note: 'draw_note',
  }

  function selectTool(tool: ToolId) {
    const current = activeTool
    setPaletteOpen(false)
    setDrawingElementsOpen(false)
    setPlacement(null)
    setCustomPlacement(null)
    setPaletteGhost(null)
    clearDrafts()
    setInspectedId(null)
    setCanvasError(null)
    // Choosing the active tool again puts it down and returns to Move.
    if (tool === current && tool !== 'move') {
      setInteractionMode('move')
      return
    }
    if (tool === 'catalog') {
      setInteractionMode('move')
      setPaletteOpen(true)
      if (!catalog && !catalogLoading) void loadCatalog()
      return
    }
    if (tool === 'coordinates') {
      setInteractionMode('off')
      setDrawingElementsOpen(true)
      return
    }
    setInteractionMode(TOOL_MODES[tool] ?? 'move')
  }

  const isCloud = project?.inference_policy === 'CLOUD_ALLOWED'
  const draftRunning = Boolean(planDraft && isRunningStatus(planDraft.status))
  const toolsDisabled = !activeSelection || !historyReady || draftPreviewIsActive ||
    projectLoading || manualSaving || navigating || sending || Boolean(activeRunId)
  const activeTool: ToolId | null = paletteOpen || interactionMode === 'place' ? 'catalog'
    : drawingElementsOpen || interactionMode === 'place_custom' ? 'coordinates'
      : (Object.keys(TOOL_MODES) as ToolId[]).find((tool) => TOOL_MODES[tool] === interactionMode) ?? null
  const railLocked = !project || !activeRevisionId || !historyReady || !activeRevisionState ||
    draftPreviewIsActive || projectLoading || navigating || sending || manualSaving || Boolean(activeRunId)
  const railCanvasLocked = railLocked || !hasCoordinateTransform(activeSelection)
  const providerNotice = providersLoaded && !providerError && providers.length === 0
    ? 'No AI provider is configured. Manual edits on the plan still work.'
    : null
  const changePolicy = async (policy: 'LOCAL_ONLY' | 'CLOUD_ALLOWED') => {
    if (!project) return
    setPolicySaving(true)
    try {
      await setInferencePolicy(project.id, policy)
      if (policy === 'LOCAL_ONLY' && selectedProvider?.deployment_class === 'cloud') {
        const local = providers.find((provider) => provider.deployment_class !== 'cloud')
        setProviderId(local?.provider_id ?? '')
      }
      await loadWorkspace(project.id, { preserveZoom: true })
      void refreshProviders()
    } catch (error) {
      notify(`Could not change the inference policy. ${messageFromError(error)}`, 'warning')
    } finally {
      setPolicySaving(false)
    }
  }
  const policyLocked = policySaving || Boolean(activeRunId) || sending

  return (
    <div className="app-shell">
      <header className="appbar">
        <a className="brand" href="/" aria-label="DraftForge home">
          <span className="brand__mark" aria-hidden="true"><BrandGlyph /></span>
          <span className="brand__name">DraftForge</span>
        </a>
        <div className="appbar__project">
          <Select.Root
            value={selectedProjectId}
            onValueChange={handleProjectChange}
            disabled={projects.length === 0 || projectLoading || draftRunning || manualSaving || navigating}
          >
            <Select.Trigger
              className="project-switcher"
              variant="ghost"
              color="gray"
              aria-label="Project"
              placeholder="No project"
            />
            <Select.Content position="popper" sideOffset={6}>
              {projects.map((item) => (
                <Select.Item value={item.id} key={item.id}>
                  {item.name}
                </Select.Item>
              ))}
            </Select.Content>
          </Select.Root>
          {project && (
            <Tooltip
              content={
                isCloud
                  ? 'Cloud inference was explicitly authorized for this project.'
                  : 'Project data never leaves this device.'
              }
            >
              <span className="policy-badge" data-cloud={isCloud || undefined} tabIndex={0}>
                {isCloud ? <GlobeIcon aria-hidden="true" /> : <LockClosedIcon aria-hidden="true" />}
                <span className="appbar__label">{POLICY_LABEL[project.inference_policy] ?? project.inference_policy}</span>
              </span>
            </Tooltip>
          )}
        </div>
        <div className="appbar__actions">
          <Button
            variant="soft"
            color="gray"
            size="2"
            className="appbar__new"
            type="button"
            aria-label="New project"
            disabled={manualSaving || navigating}
            onClick={openSetup}
          >
            <PlusIcon aria-hidden="true" />
            <span className="appbar__label" aria-hidden="true">New project</span>
          </Button>
          {themeMenu}
        </div>
      </header>

      <h1 className="visually-hidden">DraftForge workspace</h1>

      <div className="view-tabs" role="tablist" aria-label="Workspace view">
        <button
          type="button"
          role="tab"
          className="view-tabs__tab"
          aria-selected={mobileView === 'chat'}
          aria-controls="pane-chat"
          onClick={() => showView('chat')}
        >
          <ChatBubbleIcon aria-hidden="true" />
          Chat
        </button>
        <button
          type="button"
          role="tab"
          className="view-tabs__tab"
          aria-selected={mobileView === 'plan'}
          aria-controls="pane-plan"
          onClick={() => showView('plan')}
        >
          <SizeIcon aria-hidden="true" />
          Plan
          {planHasNews && <span className="activity-dot"><span className="visually-hidden">(updated)</span></span>}
        </button>
      </div>

      <main
        className="workspace"
        data-mobile-view={mobileView}
        style={{ '--rail-width': `${railWidth}px` } as CSSProperties}
      >
        <section className="rail" id="pane-chat" aria-label="Conversation">
          {initialLoading || (projectLoading && !showSetup && !quietRefresh) ? (
            <div className="rail-loading" role="status">
              <span className="rail-loading__bar" />
              <span className="rail-loading__bar" />
              <span className="visually-hidden">Loading workspace</span>
            </div>
          ) : showSetup ? (
            <div className="rail-scroll">
              {planDraft ? (
                <PlanDraftPanel
                  draft={planDraft}
                  busy={draftBusy}
                  error={draftError}
                  onAnswer={(answer) => void answerPlanQuestion(answer)}
                  onAccept={() => void acceptPlanCandidate()}
                  onDiscard={() => void discardPlanCandidate()}
                />
              ) : (
                <SetupForm
                  canCancel={Boolean(project)}
                  isSubmitting={creating}
                  error={setupError}
                  providers={providers}
                  onCancel={() => setShowSetup(false)}
                  onCreate={createWorkspace}
                  onCreateBlank={createBlankWorkspace}
                  onCreateDraft={createPlanFromBrief}
                />
              )}
            </div>
          ) : project ? (
            <>
              <div className="rail-scroll thread" ref={threadRef}>
                <MessageList messages={messages} entries={history?.entries ?? []} />
                <RunSummary
                  run={run}
                  isActive={Boolean(activeRunId)}
                  pollingError={pollingError}
                  messages={messages}
                  canAct={canRun}
                  onSend={(text) => void sendPrompt(text)}
                  onOpenRules={openRules}
                />
              </div>
              <form className="composer" ref={composerRef} onSubmit={submitPrompt}>
                {needsCloudConsent && selectedProvider && (
                  <p className="note" data-tone="warning">
                    <GlobeIcon aria-hidden="true" />
                    <span>
                      This project is local-only. {selectedProvider.provider_id} is a cloud model: prompts and
                      drawing data would leave this device.
                    </span>
                    <Button
                      size="1"
                      variant="soft"
                      color="amber"
                      type="button"
                      onClick={() => void changePolicy('CLOUD_ALLOWED')}
                      disabled={policyLocked}
                    >
                      Allow cloud for this project
                    </Button>
                  </p>
                )}
                {isCloud && (
                  <p className="note" data-tone="warning">
                    <GlobeIcon aria-hidden="true" />
                    <span>Cloud inference is authorized. Prompts and drawing data may leave this device.</span>
                    <Button
                      size="1"
                      variant="soft"
                      color="gray"
                      type="button"
                      onClick={() => void changePolicy('LOCAL_ONLY')}
                      disabled={policyLocked}
                    >
                      Make local-only
                    </Button>
                  </p>
                )}
                {providerNotice && (
                  <p className="note" data-tone="warning">
                    <InfoCircledIcon aria-hidden="true" />
                    <span>{providerNotice}</span>
                  </p>
                )}
                {providerError && (
                  <p className="note" data-tone="danger" role="status">
                    <ExclamationTriangleIcon aria-hidden="true" />
                    <span>Provider status could not be loaded. {providerError}</span>
                  </p>
                )}
                {selectedProvider?.health.available === false && (
                  <p className="note" data-tone="danger" role="status">
                    <ExclamationTriangleIcon aria-hidden="true" />
                    <span>{selectedProvider.provider_id} is unavailable. {selectedProvider.health.message}</span>
                  </p>
                )}
                {composerError && <InlineError>{composerError}</InlineError>}
                <div className="composer__box" data-disabled={composerLocked || undefined}>
                  {liveReferences.length > 0 && (
                    <div className="composer__references">
                      <ReferenceChips
                        references={liveReferences}
                        onRemove={(id) =>
                          setReferences((current) => current.filter((reference) => reference.id !== id))
                        }
                      />
                      <Button variant="ghost" color="gray" size="1" type="button" onClick={() => setReferences([])}>
                        Clear
                      </Button>
                    </div>
                  )}
                  <TextArea
                    ref={promptRef}
                    id="prompt-input"
                    className="composer__input"
                    aria-label="Describe a drawing change"
                    size="2"
                    value={prompt}
                    onChange={(event) => setPrompt(event.currentTarget.value)}
                    onKeyDown={sendOnEnter}
                    maxLength={4000}
                    rows={2}
                    resize="none"
                    placeholder={
                      liveReferences.length > 0
                        ? 'What should change about the referenced items?'
                        : 'Describe one change to the plan'
                    }
                    disabled={composerLocked}
                  />
                  <div className="composer__bar">
                    {providers.length > 0 && (
                      <Select.Root
                        value={selectedProvider?.provider_id ?? ''}
                        onValueChange={setProviderId}
                        onOpenChange={(open) => { if (open) void refreshProviders() }}
                        disabled={Boolean(activeRunId) || sending}
                      >
                        <Select.Trigger
                          variant="ghost"
                          color="gray"
                          className="provider-trigger"
                          aria-label="Configured provider"
                        />
                        <Select.Content position="popper" sideOffset={6}>
                          {providers.map((provider) => (
                            <Select.Item
                              value={provider.provider_id}
                              key={provider.provider_id}
                              textValue={`${provider.provider_id} · ${provider.model_id}`}
                            >
                              <span className="provider-option">
                                <span
                                  className="provider-option__health"
                                  data-health={
                                    provider.health.available === true
                                      ? 'up'
                                      : provider.health.available === false
                                        ? 'down'
                                        : 'unknown'
                                  }
                                  aria-hidden="true"
                                />
                                {provider.provider_id} · {provider.model_id}
                                {provider.deployment_class === 'cloud' ? ' · cloud' : ' · local'}
                                {provider.health.available === false ? ' · unavailable' : ''}
                              </span>
                            </Select.Item>
                          ))}
                        </Select.Content>
                      </Select.Root>
                    )}
                    <span className="composer__hint" aria-hidden="true">
                      <kbd>Enter</kbd> to send · <kbd>Shift</kbd>+<kbd>Enter</kbd> new line
                    </span>
                    <span className="composer__actions">
                      <IconButton
                        type="submit"
                        size="2"
                        className="composer__send"
                        aria-label={activeRunId ? 'Run in progress' : 'Generate change'}
                        disabled={!canGenerate}
                        loading={sending || Boolean(activeRunId)}
                      >
                        <ArrowUpIcon />
                      </IconButton>
                    </span>
                  </div>
                </div>
              </form>
            </>
          ) : (
            <div className="thread-empty thread-empty--first">
              <p className="thread-empty__title">No project open.</p>
              <Button type="button" onClick={openSetup}>
                <PlusIcon aria-hidden="true" />
                New project
              </Button>
            </div>
          )}
        </section>

        <RailResizer width={railWidth} onChange={setRailWidth} />

        <section className="canvas" id="pane-plan" aria-label="Drawing preview and history">
          <div className="canvas-strip">
            <div className="canvas-strip__history">
              {draftPreviewIsActive ? (
                <span className="draft-badge">
                  <span className="draft-badge__dot" aria-hidden="true" />
                  Draft · not saved yet
                </span>
              ) : (
                <>
                  <Tooltip content="Undo (Ctrl/⌘ Z)">
                    <Button
                      type="button"
                      variant="ghost"
                      color="gray"
                      size="2"
                      className="history-action"
                      aria-label="Undo"
                      aria-keyshortcuts="Control+Z Meta+Z"
                      disabled={!canNavigateHistory || !undoEntry}
                      onClick={() => undoEntry && void handleHistoryNavigate(undoEntry.id)}
                    >
                      <ArrowLeftIcon aria-hidden="true" />
                      <span className="history-action__label">Undo</span>
                    </Button>
                  </Tooltip>
                  <Tooltip content="Redo (Ctrl/⌘ Shift Z or Ctrl Y)">
                    <Button
                      type="button"
                      variant="ghost"
                      color="gray"
                      size="2"
                      className="history-action"
                      aria-label="Redo"
                      aria-keyshortcuts="Control+Shift+Z Meta+Shift+Z Control+Y"
                      disabled={!canNavigateHistory || !redoEntry}
                      onClick={() => redoEntry && void handleHistoryNavigate(redoEntry.id)}
                    >
                      <ArrowRightIcon aria-hidden="true" />
                      <span className="history-action__label">Redo</span>
                    </Button>
                  </Tooltip>
                </>
              )}
            </div>
            {!draftPreviewIsActive && activeRevisionId && (
              <div className="canvas-strip__exports" role="group" aria-label="Plan rules and exports">
                <Tooltip content="Footprint, seats, required items and geometry checks">
                  <Button
                    type="button"
                    variant="ghost"
                    color="gray"
                    size="2"
                    disabled={!activeRevisionState || !canEditRevision}
                    onClick={openRules}
                  >
                    <MixerHorizontalIcon aria-hidden="true" />
                    Rules
                  </Button>
                </Tooltip>
                <Button variant="ghost" color="gray" size="2" asChild>
                  <a href={exportUrl(activeRevisionId, 'dxf')} download aria-label="Download DXF">
                    <DownloadIcon aria-hidden="true" />
                    DXF
                  </a>
                </Button>
                <Button variant="ghost" color="gray" size="2" asChild>
                  <a href={exportUrl(activeRevisionId, 'pdf')} download aria-label="Download PDF">
                    <DownloadIcon aria-hidden="true" />
                    PDF
                  </a>
                </Button>
              </div>
            )}
          </div>

          <div className="stage">
            <DrawingPreview
              revisionId={draftPreviewIsActive ? planDraft?.id ?? null : activeRevisionId}
              previewSource={draftPreviewIsActive && planDraft ? planDraftPreviewUrl(planDraft.id) : null}
              pending={draftRunning}
              zoom={zoom}
              selection={draftPreviewIsActive ? null : selection}
              interactionMode={toolsDisabled ? 'off' : interactionMode}
              selectedIds={selectedIds}
              inspectedId={inspectedId}
              revisionState={activeRevisionState}
              svgRef={canvasSvgRef}
              placement={placement}
              customPlacement={customPlacement}
              paletteGhost={paletteGhost ?? fixtureDraftGhost}
              onToggleEntity={(entity) => {
                toggleReference(entity)
                promptRef.current?.focus({ preventScroll: true })
              }}
              onSelectEntity={(entity) => {
                setInspectorError(null)
                setInspectedId(entity.id)
                setInteractionMode('inspect')
              }}
              onMoveEntity={async (operation) => { await saveManualEdit(operation, 'canvas') }}
              onResizeEntity={async (operations, entity) => {
                if (await saveManualEdit(operations, 'canvas', 'inspect')) setInspectedId(entity.id)
              }}
              onResizeFootprint={activeRevisionState && canEditRevision && !draftPreviewIsActive
                ? async (boundary) => {
                  await saveManualEdit(null, 'canvas', 'inspect', { ...activeRevisionState.requirements, ...boundary })
                }
                : undefined}
              onPlace={(position) => {
                if (placement) placeComponent(placement, position)
              }}
              onPlaceCustom={placeCustomFixture}
              onCreateDimension={createDimension}
              onDrawFixture={(shape) => {
                setCanvasError(null)
                setFixtureDraft(shape)
              }}
              onCreateWall={createCanvasWall}
              onPickRoom={(area) => {
                setCanvasError(null)
                setRoomDraft(area)
              }}
              onSplitRoom={(split) => {
                setCanvasError(null)
                clearDrafts()
                setSplitDraft(split)
              }}
              onCreateOpening={createCanvasOpening}
              onPickNote={(position) => {
                setCanvasError(null)
                setNoteDraft(position)
              }}
              onDeleteEntity={deleteCanvasEntity}
              onCanvasError={setCanvasError}
            />

            {hasPreview && (
              <ToolRail
                active={activeTool}
                busy={manualSaving}
                isDisabled={(tool) => tool === 'reference' || tool === 'inspect' ? railLocked : railCanvasLocked}
                onSelect={selectTool}
                onEscape={() => selectTool('move')}
              />
            )}

            {hasPreview && (
              <div className="zoom-pill" role="group" aria-label="Zoom">
                <IconButton
                  variant="ghost"
                  color="gray"
                  size="2"
                  type="button"
                  aria-label="Zoom out"
                  disabled={zoom <= 0.6}
                  onClick={() => setZoom((current) => Math.max(0.6, Number((current - 0.2).toFixed(1))))}
                >
                  <MinusIcon />
                </IconButton>
                <button
                  type="button"
                  className="zoom-pill__value"
                  aria-label="Fit drawing to view"
                  title="Fit to view"
                  onClick={() => setZoom(1)}
                >
                  {Math.round(zoom * 100)}%
                </button>
                <IconButton
                  variant="ghost"
                  color="gray"
                  size="2"
                  type="button"
                  aria-label="Zoom in"
                  disabled={zoom >= 2}
                  onClick={() => setZoom((current) => Math.min(2, Number((current + 0.2).toFixed(1))))}
                >
                  <PlusIcon />
                </IconButton>
              </div>
            )}

            {paletteOpen && !manualSaving && !toolsDisabled && (
              <ComponentPalette
                blocks={catalog}
                loading={catalogLoading}
                error={catalogError}
                onClose={() => {
                  setPaletteOpen(false)
                  setPaletteGhost(null)
                }}
                onRetry={() => void loadCatalog()}
                onSelect={(block) => {
                  setPaletteOpen(false)
                  setPaletteGhost(null)
                  setPlacement(block)
                  setInteractionMode('place')
                  setCanvasError(null)
                }}
                onDrag={previewPaletteDrag}
                onDrop={dropPaletteComponent}
              />
            )}

            {drawingElementsOpen && activeRevisionState && !draftPreviewIsActive && (
              <DrawingElementPanel
                drawing={activeRevisionState.drawing}
                busy={toolsDisabled}
                onCreate={(operation) => void saveManualEdit(operation, 'canvas')}
                onPlaceCustom={beginCustomPlacement}
                onClose={() => {
                  setDrawingElementsOpen(false)
                  setInteractionMode('move')
                }}
              />
            )}

            {fixtureDraft && !draftPreviewIsActive && (
              <NamePopover
                key={`${fixtureDraft.position.join(',')}-${fixtureDraft.width_mm}-${fixtureDraft.depth_mm}`}
                label="Name the new fixture"
                title={<><strong>New {fixtureDraft.shape === 'circle' ? 'round' : 'rectangular'} fixture</strong> · {fixtureDraft.shape === 'circle'
                  ? `Ø ${formatMillimetres(fixtureDraft.width_mm)}`
                  : `${formatMillimetres(fixtureDraft.width_mm).replace(' mm', '')} × ${formatMillimetres(fixtureDraft.depth_mm)}`}</>}
                fieldLabel="Fixture name"
                placeholder="Name, e.g. Prep table"
                submitLabel="Add fixture"
                emptyMessage="Give the fixture a name."
                withCategory
                busy={manualSaving || !canvasEditable}
                onSubmit={(name, category) => void addDrawnFixture(name, category)}
                onCancel={() => {
                  clearDrafts()
                  setCanvasError(null)
                }}
              />
            )}

            {roomDraft && !draftPreviewIsActive && (
              <NamePopover
                key={`${roomDraft.min.join(',')}-${roomDraft.max.join(',')}`}
                label="Name the new room"
                title={<><strong>New room</strong> · {formatMillimetres(roomDraft.max[0] - roomDraft.min[0]).replace(' mm', '')} × {formatMillimetres(roomDraft.max[1] - roomDraft.min[1])}</>}
                fieldLabel="Room name"
                placeholder="Name, e.g. Kitchen"
                submitLabel="Add room"
                emptyMessage="Give the room a name."
                busy={manualSaving || !canvasEditable}
                onSubmit={(name) => void addNamedRoom(name)}
                onCancel={() => {
                  clearDrafts()
                  setCanvasError(null)
                }}
              />
            )}

            {splitDraft && project && activeRevisionId && !draftPreviewIsActive && (
              <RoomSplitPopover
                key={`${splitDraft.host.id}-${splitDraft.side}-${splitDraft.size_mm}`}
                split={splitDraft}
                projectId={project.id}
                revisionId={activeRevisionId}
                busy={manualSaving || !canvasEditable}
                canAskAI={canRun}
                onPreview={setSplitPreview}
                onCommit={(operations) => void saveManualEdit(operations, 'canvas', interactionMode)}
                onAskAI={(text) => {
                  clearDrafts()
                  void sendPrompt(text)
                }}
                onOpenRules={openRules}
                onCancel={() => {
                  clearDrafts()
                  setCanvasError(null)
                }}
              />
            )}

            {noteDraft && !draftPreviewIsActive && (
              <NamePopover
                key={noteDraft.join(',')}
                label="Write the note"
                title={<strong>New note</strong>}
                fieldLabel="Note text"
                placeholder="e.g. Ceiling height 3 m"
                submitLabel="Add note"
                emptyMessage="Write the note text."
                busy={manualSaving || !canvasEditable}
                onSubmit={(text) => void addNote(text)}
                onCancel={() => {
                  clearDrafts()
                  setCanvasError(null)
                }}
              />
            )}

            {placement && interactionMode === 'place' && !draftPreviewIsActive && (
              <PlacementControls
                key={placement.id}
                block={placement}
                busy={!canvasEditable}
                onPlace={(position) => placeComponent(placement, position)}
                onCancel={() => {
                  setPlacement(null)
                  setInteractionMode('move')
                  setCanvasError(null)
                }}
              />
            )}

            {(historyError || canvasError || (activeSelection && activeRevisionState && !hasCoordinateTransform(activeSelection))) &&
              !draftPreviewIsActive && (
              <div className="canvas-notice" role={historyError || canvasError ? 'alert' : 'status'}>
                <span>
                  {historyError ?? canvasError ?? 'Canvas editing needs the updated backend. Restart the backend to enable it.'}
                </span>
                {historyError && project ? (
                  <Button type="button" variant="soft" color="gray" size="1" disabled={projectLoading} onClick={() => void reloadHistory()}>
                    Reload
                  </Button>
                ) : canvasError && (
                  <IconButton type="button" variant="ghost" color="gray" size="1" aria-label="Dismiss drawing error" onClick={() => setCanvasError(null)}>
                    <Cross2Icon aria-hidden="true" />
                  </IconButton>
                )}
              </div>
            )}

            {hasPreview && <p className="stage-stamp">Preliminary · not for construction</p>}

            {interactionMode === 'inspect' && inspectedOperation && activeRevisionState && !draftPreviewIsActive && (
              <PropertyInspector
                key={`${activeRevisionId}:${inspectedOperation.entity_type}:${inspectedOperation.entity.id}`}
                operation={inspectedOperation}
                drawing={activeRevisionState.drawing}
                side={inspectorSide}
                busy={manualSaving}
                disabled={!canEditRevision}
                serverError={inspectorError}
                onSave={(operation) => void saveManualEdit(operation)}
                onTransform={(operations) => void saveManualEdit(operations)}
                onDelete={(operation) => void saveManualEdit(operation)}
                onClose={() => {
                  setInspectorError(null)
                  setInspectedId(null)
                }}
              />
            )}
          </div>
        </section>
      </main>

      <ToastRegion toasts={toasts} onDismiss={dismiss} />
      {activeRevisionState && (
        <PlanRulesDialog
          open={rulesOpen && !draftPreviewIsActive}
          requirements={activeRevisionState.requirements}
          drawing={activeRevisionState.drawing}
          catalog={catalog}
          saving={manualSaving}
          error={rulesError}
          onOpenChange={(open) => {
            if (!open && manualSaving) return
            setRulesOpen(open)
            if (!open) setRulesError(null)
          }}
          onSave={(requirements) => void saveManualEdit(null, 'rules', interactionMode, requirements)}
        />
      )}
    </div>
  )
}

function App() {
  const { preference, resolved, setPreference, palette, setPalette } = useAppearance()
  const scales = PALETTE_SCALES[palette]
  return (
    <Theme
      appearance={resolved}
      accentColor={scales.accent}
      grayColor={scales.gray}
      radius="medium"
      panelBackground="solid"
      className="app-theme"
    >
      <Workspace
        themeMenu={
          <ThemeMenu
            preference={preference}
            resolved={resolved}
            palette={palette}
            onChange={setPreference}
            onPaletteChange={setPalette}
          />
        }
      />
    </Theme>
  )
}

export default App
