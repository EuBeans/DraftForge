# DraftForge visual language — "Drafting table"

This is the locked design system for the DraftForge web app. [`tokens.css`](./tokens.css)
is its CSS rule set; [`frontend/src/App.css`](./frontend/src/App.css) consumes those tokens
and must never introduce raw colour, font, duration or easing values.

## 1. Principles

1. **The sheet is the hero.** The plan drawing gets every pixel the chat does not need.
   Chrome is thin, flat and quiet so line work stays the highest-contrast thing on screen.
2. **One voice per surface.** The app bar orients, the chat rail converses, the canvas
   shows and edits. Controls live next to the thing they act on.
3. **Say it once.** No captions that repeat a control's value, no "click here to…" filler,
   no duplicate status. If a label restates what the user can already see, delete it.
4. **Feedback where the action happened.** Errors appear inline next to the control that
   failed. Background failures use a toast. Success is silent: the new revision itself, a
   one-line event in the thread, and a single pulse on the revision chip.
5. **Local-first is visible, never noisy.** The policy badge is always in the app bar;
   cloud authorisation adds one amber line to the composer, nothing more.

## 2. Genre, structure, theme

| Axis | Pick |
| --- | --- |
| Genre | modern-minimal (professional tool) |
| Macrostructure | Workbench, app variant: app bar · chat rail · canvas |
| Nav | Full-bleed app bar, 48 px |
| Footer | None. "PRELIMINARY · NOT FOR CONSTRUCTION" is stamped on the canvas |
| Theme | Quiet. Neutral surfaces, one cool accent |
| Tone | Technical, calm, exact |

## 3. Colour

Colours resolve through Radix Themes scales (matched light and dark steps, P3 aware). The
semantic roles below are the only names components may use.

| Role | Token | Light / dark source | Use |
| --- | --- | --- | --- |
| Canvas | `--color-canvas` | gray 2 | Page behind everything |
| Surface | `--color-surface` | panel solid | App bar, chat rail, composer |
| Stage | `--color-stage` | gray 3 + gray a4 dot grid | Drawing area behind the sheet |
| Raised | `--color-raised` | panel solid | Floating tool bar, inspector, toasts |
| Ink | `--color-ink` | gray 12 | Primary text |
| Ink muted | `--color-ink-muted` | gray 11 | Secondary text, meta |
| Ink faint | `--color-ink-faint` | gray 10 | Timestamps, disabled hints |
| Rule | `--color-rule` / `--color-rule-strong` | gray a5 / a7 | Hairlines, dividers |
| Accent | `--color-accent` / `--color-accent-strong` / `--color-accent-soft` | accent 11 / 9 / a3 | Links, active tools, user bubble |
| Focus | `--color-focus` | focus 8 | Focus ring (≥ 3:1 on every surface) |
| Success | `--color-success` / `--color-success-soft` | grass 11 / a3 | Saved revision events |
| Warning | `--color-warning` / `--color-warning-soft` | amber 11 / a3 | Cloud policy, validation warnings |
| Danger | `--color-danger` / `--color-danger-soft` | red 11 / a3 | Errors, failed runs |
| Pick | `--color-pick-*` | accent a4 / a6 / 9 | Entity hover and selection on the sheet |

**Palettes.** The user can choose a palette in the theme menu. Each one swaps the Radix
accent and gray scales; roles never change.

| Palette | Accent | Gray | Character |
| --- | --- | --- | --- |
| Technical (default) | indigo | slate | Cool, neutral, software-native |
| Blueprint | blue | slate | Brighter drafting blue, cooler canvas |
| Graphite | brown | sand | Warm paper, graphite ink, pencil-lead accent |

**Dark mode.** Surfaces step down the same scales. The white CAD sheet is rendered as a
dimmed negative (`--color-sheet-filter`) so it is never a glare panel. Exports are unchanged.

**Rules.** Status is never colour-only: every status pairs colour with an icon or a word.
Accent covers ≤ 10 % of any screen. No gradients, no glows.

## 4. Typography

| Role | Family | Size token | Weight | Use |
| --- | --- | --- | --- | --- |
| Display | Geist | `--text-lg` / `--text-xl` | 600 | Setup and review headings |
| Body | IBM Plex Sans | `--text-sm` (14 px) | 400 | Chat, forms |
| UI label | IBM Plex Sans | `--text-sm` | 520 | Buttons, tabs, selects |
| Meta | IBM Plex Sans | `--text-xs` (12 px) | 400 | Timestamps, hints, captions |
| Data | Geist Mono | `--text-xs` | 450, tabular | Entity IDs, zoom %, mm values |
| Stamp | Geist Mono | `--text-2xs` (11 px) | 500, `--tracking-caps` | Canvas stamp |

Line height: `--leading-tight` (1.25) for headings and labels, `--leading-body` (1.5) for
chat text. Chat measure is capped at `--measure-chat` (62 ch). Headings wrap inside long
words (`overflow-wrap: anywhere`). Clickable text never wraps.

## 5. Icons

- Radix Icons only (15 × 15 grid, filled outlines). No mixed icon sets, no emoji.
- Sizes: `--icon-sm` 12 px in chips and dense meta, `--icon-md` 15 px default (native
  grid, crisp), `--icon-lg` 20 px for empty states and the brand mark.
- Custom marks (brand, empty sheet) are drawn on the same visual weight:
  `--icon-stroke` 1.25, round joins, `currentColor`.
- Icon-only buttons always carry `aria-label` and a tooltip; touch targets stay ≥ 44 px.
- Icon meaning is fixed: Cursor = reference, Pencil = inspect, Lock = local only,
  Globe = cloud, Check = saved, Cross circle = failed, Triangle = warning, Counter-clockwise
  arrow = restore, Download = export.

## 6. Space, shape, depth

- **4 pt scale.** `--space-1` (4 px) to `--space-12` (48 px). Semantic aliases: `--gap-tight`
  (4), `--gap-control` (8), `--gap-group` (12), `--gap-section` (16), `--pad-panel` (16),
  `--pad-stage` (24).
- **Radius.** `--radius-xs` 4 (kbd, chips' inner), `--radius-sm` 6 (inputs, buttons),
  `--radius-md` 10 (cards, bubbles, inspector), `--radius-lg` 14 (sheets, toasts),
  `--radius-pill` (floating tool bar, tabs, badges).
- **Elevation.** Three levels, shadows only on things that float above the stage:
  `--shadow-1` floating tool bar and stamp, `--shadow-2` inspector and popovers,
  `--shadow-3` toasts and the mobile bottom sheet. Docked surfaces use hairlines, not shadows.
- **Z-order.** `--z-stage-ui` 10 < `--z-resizer` 20 < `--z-appbar` 30 < `--z-sheet` 40 <
  `--z-toast` 50. Radix popovers portal above all of these.

## 7. Layout and responsive behaviour

```
≥ 48 rem (768 px)                         < 48 rem
┌──────────────── app bar 48 ───────────┐ ┌──────── app bar 48 ───────┐
│ chat rail ║ revision strip            │ │ [ Chat • | Plan ]  tabs   │
│ 20–36 rem ║ ┌ stage ─────── tools ┐   │ ├───────────────────────────┤
│ thread    ║ │      sheet          │   │ │ one view at a time        │
│           ║ │ stamp      inspector│   │ │ composer docked at bottom │
│ composer  ║ └─────────────────────┘   │ │ inspector = bottom sheet  │
└───────────╨───────────────────────────┘ └───────────────────────────┘
```

- Mobile-first CSS; one layout breakpoint at `48rem`, one density step at `64rem`.
- The rail width defaults to `--rail-default` (24 rem). Drag the divider or focus it and use
  ← / → (Shift for larger steps, Home / End for limits). Double-click resets. The width
  persists per browser.
- The sheet fits the stage on both axes (container query units) and zooms from that fit.
- Below 48 rem: a Chat / Plan segmented switch. A dot on the hidden tab means it changed.
  A successful run switches to Plan. Touch targets are ≥ 44 px (`--hit-min`).
- Verified widths: 320, 375, 414, 768, 1024, 1280, 1440. No horizontal scroll at any of them.

## 8. Motion

| Token | Value | Use |
| --- | --- | --- |
| `--dur-micro` | 120 ms | Press, colour shifts, pick highlight |
| `--dur-short` | 220 ms | Message entry, tab crossfade, sheet image fade |
| `--dur-long` | 420 ms | Toast entry, bottom-sheet entry |
| `--dur-pulse` | 900 ms | One-shot revision-chip pulse |
| `--ease-out` | `cubic-bezier(0.16, 1, 0.3, 1)` | Entering |
| `--ease-in` | `cubic-bezier(0.7, 0, 0.84, 0)` | Leaving (≈ 75 % of the enter duration) |
| `--ease-in-out` | `cubic-bezier(0.65, 0, 0.35, 1)` | State toggles |

Only `transform` and `opacity` animate. No bounce, no parallax, no infinite loops except the
indeterminate progress bar. **Reduced motion:** `--motion-distance` becomes 0, so every
spatial move becomes an opacity crossfade, and durations cap at 150 ms. The progress bar
keeps running, slower. Focus rings never animate.

## 9. Microinteractions

| Name | Trigger | Behaviour |
| --- | --- | --- |
| Press | Pointer down on any button | `translateY(1px)`, `--dur-micro` |
| Message entry | New thread item | Fade + rise `--space-1`, `--dur-short`, last item only |
| Run card | Run queued/running | Indeterminate bar + elapsed time; ends as a status line with collapsible issues |
| Revision settle | Active revision changes | Chip ring pulses once (`--dur-pulse`) |
| Sheet crossfade | New preview image loads | Opacity 0 → 1, `--dur-short` |
| Pick | Hover/focus an entity | Fill + stroke, `--dur-micro`; rooms dash on hover |
| Hover hint | Pointer over an entity | Floating pill names the entity and the click result; hidden otherwise |
| Tab switch | Chat / Plan | Indicator slides `--dur-short`, panel crossfades |
| Activity dot | Hidden tab changed | Scales in once |
| Resizer | Hover / drag / arrow keys | Hairline turns accent; `col-resize` cursor; live `aria-valuenow` |
| Toast | Background failure | Rise + fade in `--dur-long`, dwell 6 s, pauses on hover/focus, exit ≈ 300 ms |
| Composer | Enter / Shift + Enter | Enter sends, Shift + Enter inserts a newline, IME-safe |

## 10. Feedback and copy

- **Inline errors** (with `role="alert"`) for the setup form, plan-draft actions, the composer
  and the inspector. Format: what failed, then the specific reason(s), at most three.
- **Toasts** only for failures with no visible origin: loading a project, polling, restoring,
  selection-map loading. No success toasts.
- **Thread events.** Accept, restore and manual edits appear as one muted line with an icon
  and time. Revision UUIDs are always shown as "Revision NN".
- **Buttons** use verb-first labels: "Generate plan draft", "Restore", "Save revision".
  Icon-only buttons are reserved for tool bars and the send action.
- **Banned:** "Successfully …", "Click here", raw enum values (`LOCAL_ONLY`), raw UUIDs,
  captions that repeat a select's value, persistent hints that describe an obvious action.

## 11. Accessibility

- Focus ring: 2 px `--color-focus`, 2 px offset, instant, on every interactive element.
- Text contrast ≥ 4.5:1 (ink and ink-muted on all surfaces); UI strokes ≥ 3:1.
- The thread is a list with `aria-label`; the run card is `aria-live="polite"`.
- Tabs follow the WAI-ARIA tabs pattern; the resizer is a focusable `separator`.
- `prefers-reduced-motion` and `prefers-color-scheme` are honoured.

## 12. MUST share / MAY differ

- **MUST share** across every DraftForge screen: tokens, type roles, icon set, focus ring,
  feedback rules, copy bans, motion tokens.
- **MAY differ:** density (dense inspector vs. relaxed setup), panel arrangement, palette.

## Exports

`tokens.css` (repo root) is the only export; it is imported by `frontend/src/index.css`.
The project uses no Tailwind, DTCG or shadcn consumers, so those formats are not generated.
