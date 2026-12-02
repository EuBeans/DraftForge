import { DesktopIcon, MoonIcon, SunIcon } from '@radix-ui/react-icons'
import { DropdownMenu, IconButton } from '@radix-ui/themes'
import type { AppearancePreference, ResolvedAppearance } from '../theme/useAppearance'

const OPTIONS: { value: AppearancePreference; label: string; icon: typeof SunIcon }[] = [
  { value: 'light', label: 'Light', icon: SunIcon },
  { value: 'dark', label: 'Dark', icon: MoonIcon },
  { value: 'system', label: 'Follow system', icon: DesktopIcon },
]

export function ThemeMenu({
  preference,
  resolved,
  onChange,
}: {
  preference: AppearancePreference
  resolved: ResolvedAppearance
  onChange: (next: AppearancePreference) => void
}) {
  const TriggerIcon = resolved === 'dark' ? MoonIcon : SunIcon
  return (
    <DropdownMenu.Root>
      <DropdownMenu.Trigger>
        <IconButton variant="ghost" color="gray" size="2" aria-label="Color theme">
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
      </DropdownMenu.Content>
    </DropdownMenu.Root>
  )
}
