import { useEffect, type ReactNode } from 'react'
import { Tooltip } from '@radix-ui/themes'
import {
  ChatBubbleIcon,
  CircleIcon,
  Component1Icon,
  CursorArrowIcon,
  DotsHorizontalIcon,
  Pencil1Icon,
  RulerSquareIcon,
  SquareIcon,
  TextIcon,
} from '@radix-ui/react-icons'

export type ToolId =
  | 'move' | 'inspect' | 'reference'
  | 'wall' | 'room' | 'door' | 'window'
  | 'rectangle' | 'circle' | 'catalog'
  | 'dimension' | 'note' | 'coordinates'

const glyph = (children: ReactNode) => (
  <svg width="15" height="15" viewBox="0 0 15 15" fill="none" stroke="currentColor" aria-hidden="true">
    {children}
  </svg>
)

const WallIcon = () => glyph(<path d="M1.5 6h12v3h-12z" fill="currentColor" fillOpacity="0.35" strokeLinejoin="round" />)
const RoomIcon = () => glyph(
  <>
    <path d="M2 2h11v11H2z" strokeWidth="1.6" />
    <path d="M4.5 4.5h6v6h-6z" strokeDasharray="1.5 1.5" />
  </>,
)
const DoorIcon = () => glyph(
  <>
    <path d="M1 12.5h3M11 12.5h3" strokeWidth="1.6" />
    <path d="M4 12.5V3.5M4 3.5a9 9 0 0 1 7 9" />
  </>,
)
const WindowIcon = () => glyph(
  <>
    <path d="M1 6h2.5v3H1zM11.5 6H14v3h-2.5z" fill="currentColor" />
    <path d="M3.5 6h8M3.5 7.5h8M3.5 9h8" />
  </>,
)

interface ToolSpec {
  id: ToolId
  label: string
  description: string
  shortcut?: string
  icon: ReactNode
}

const GROUPS: { label: string; tools: ToolSpec[] }[] = [
  {
    label: 'Select',
    tools: [
      { id: 'move', label: 'Move', description: 'Drag fixtures, doors and windows · Del removes', shortcut: 'V', icon: <CursorArrowIcon /> },
      { id: 'inspect', label: 'Edit', description: 'Click anything to edit its size, name or position', shortcut: 'E', icon: <Pencil1Icon /> },
      { id: 'reference', label: 'Ask AI', description: 'Point at items to mention them in chat', shortcut: 'A', icon: <ChatBubbleIcon /> },
    ],
  },
  {
    label: 'Build',
    tools: [
      { id: 'wall', label: 'Wall', description: 'Draw a wall between two points', shortcut: 'W', icon: <WallIcon /> },
      { id: 'room', label: 'Room', description: 'Click inside walls to name a space, or inside a room to split a new one off it', shortcut: 'R', icon: <RoomIcon /> },
      { id: 'door', label: 'Door', description: 'Click on a wall to add a door', shortcut: 'D', icon: <DoorIcon /> },
      { id: 'window', label: 'Window', description: 'Click on a wall to add a window', shortcut: 'N', icon: <WindowIcon /> },
    ],
  },
  {
    label: 'Furnish',
    tools: [
      { id: 'rectangle', label: 'Box', description: 'Drag out a rectangular fixture and name it', shortcut: 'B', icon: <SquareIcon /> },
      { id: 'circle', label: 'Round', description: 'Drag out a round fixture and name it', shortcut: 'O', icon: <CircleIcon /> },
      { id: 'catalog', label: 'Library', description: 'Tables, counters and equipment from the catalog', shortcut: 'L', icon: <Component1Icon /> },
    ],
  },
  {
    label: 'Annotate',
    tools: [
      { id: 'dimension', label: 'Measure', description: 'Add a dimension between two points', shortcut: 'M', icon: <RulerSquareIcon /> },
      { id: 'note', label: 'Note', description: 'Click to place a text note', shortcut: 'T', icon: <TextIcon /> },
      { id: 'coordinates', label: 'Exact', description: 'Add any item by typing exact coordinates', icon: <DotsHorizontalIcon /> },
    ],
  },
]

const SHORTCUTS = new Map(GROUPS.flatMap((group) =>
  group.tools.filter((tool) => tool.shortcut).map((tool) => [tool.shortcut!.toLowerCase(), tool.id] as const)))

interface ToolRailProps {
  active: ToolId | null
  /** Tools are briefly disabled while an edit saves; dims them less than a real lock. */
  busy?: boolean
  isDisabled: (tool: ToolId) => boolean
  onSelect: (tool: ToolId) => void
  onEscape: () => void
}

/** Grouped, labelled drawing tools with single-key shortcuts, in the order a plan is usually built. */
export function ToolRail({ active, busy, isDisabled, onSelect, onEscape }: ToolRailProps) {
  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if (event.defaultPrevented || event.isComposing || event.metaKey || event.ctrlKey || event.altKey) return
      const target = event.target instanceof Element ? event.target : null
      if (target?.closest('input, textarea, select, [role="textbox"], [role="dialog"], form, [contenteditable]:not([contenteditable="false"])')) return
      if (event.key === 'Escape') {
        if (active && active !== 'move') {
          event.preventDefault()
          onEscape()
        }
        return
      }
      const tool = SHORTCUTS.get(event.key.toLowerCase())
      if (!tool || isDisabled(tool)) return
      event.preventDefault()
      onSelect(tool)
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [active, isDisabled, onEscape, onSelect])

  return (
    <nav className="tool-rail" aria-label="Drawing tools" aria-busy={busy || undefined}>
      {GROUPS.map((group) => (
        <div className="tool-rail__group" role="group" aria-label={group.label} key={group.label}>
          <span className="tool-rail__heading" aria-hidden="true">{group.label}</span>
          {group.tools.map((tool) => (
            <Tooltip
              key={tool.id}
              side="right"
              content={(
                <span className="tool-tip">
                  {tool.description}
                  {tool.shortcut && <kbd>{tool.shortcut}</kbd>}
                </span>
              )}
            >
              <button
                type="button"
                className="tool-rail__tool"
                aria-pressed={active === tool.id}
                aria-keyshortcuts={tool.shortcut}
                disabled={isDisabled(tool.id)}
                onClick={() => onSelect(tool.id)}
              >
                {tool.icon}
                <span className="tool-rail__label">{tool.label}</span>
              </button>
            </Tooltip>
          ))}
        </div>
      ))}
    </nav>
  )
}
