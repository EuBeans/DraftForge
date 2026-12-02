import { DesktopIcon, MoonIcon, SunIcon } from '@radix-ui/react-icons'
import { DropdownMenu, IconButton } from '@radix-ui/themes'
import type { AppearancePreference, Palette, ResolvedAppearance } from '../theme/useAppearance'

const OPTIONS: { value: AppearancePreference; label: string; icon: typeof SunIcon }[] = [
  { value: 'light', label: 'Light', icon: SunIcon },
  { value: 'dark', label: 'Dark', icon: MoonIcon },
  { value: 'system', label: 'Follow system', icon: DesktopIcon },
]

const PALETTES: { value: Palette; label: string }[] = [
  { value: 'technical', label: 'Technical' },
  { value: 'blueprint', label: 'Blueprint' },
  { value: 'graphite', label: 'Graphite' },
]

export function ThemeMenu({
  preference,
  resolved,
  palette,
  onChange,
  onPaletteChange,
}: {
  preference: AppearancePreference
  resolved: ResolvedAppearance
  palette: Palette
  onChange: (next: AppearancePreference) => void
  onPaletteChange: (next: Palette) => void
}) {
  const TriggerIcon = resolved === 'dark' ? MoonIcon : SunIcon
  return (
    <DropdownMenu.Root>
      <DropdownMenu.Trigger>
        <IconButton variant="ghost" color="gray" size="2" aria-label="Color theme" className="appbar__icon">
          <TriggerIcon width="16" height="16" />
        </IconButton>
      </DropdownMenu.Trigger>
      <DropdownMenu.Content align="end" variant="soft">
        <DropdownMenu.Label>Theme</DropdownMenu.Label>
        <DropdownMenu.RadioGroup
          value={preference}
          onValueChange={(value) => onChange(value as AppearancePreference)}
        >
          {OPTIONS.map(({ value, label, icon: Icon }) => (
            <DropdownMenu.RadioItem value={value} key={value}>
              <Icon aria-hidden="true" />
              {label}
            </DropdownMenu.RadioItem>
          ))}
        </DropdownMenu.RadioGroup>
        <DropdownMenu.Separator />
        <DropdownMenu.Label>Palette</DropdownMenu.Label>
        <DropdownMenu.RadioGroup value={palette} onValueChange={(value) => onPaletteChange(value as Palette)}>
          {PALETTES.map(({ value, label }) => (
            <DropdownMenu.RadioItem value={value} key={value}>
              <span className="palette-swatch" data-swatch={value} aria-hidden="true" />
              {label}
            </DropdownMenu.RadioItem>
          ))}
        </DropdownMenu.RadioGroup>
      </DropdownMenu.Content>
    </DropdownMenu.Root>
  )
}
