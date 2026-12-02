import { useCallback, useEffect, useState, useSyncExternalStore } from 'react'

export type AppearancePreference = 'light' | 'dark' | 'system'
export type ResolvedAppearance = 'light' | 'dark'

const STORAGE_KEY = 'draftforge.appearance'
const DARK_QUERY = '(prefers-color-scheme: dark)'

function readPreference(): AppearancePreference {
  try {
    const stored = window.localStorage.getItem(STORAGE_KEY)
    if (stored === 'light' || stored === 'dark' || stored === 'system') return stored
  } catch {
    // Storage can be unavailable in hardened browser profiles; fall back to the system theme.
  }
  return 'system'
}

function subscribe(onChange: () => void) {
  if (typeof window.matchMedia !== 'function') return () => {}
  const media = window.matchMedia(DARK_QUERY)
  media.addEventListener('change', onChange)
  return () => media.removeEventListener('change', onChange)
}

function systemPrefersDark() {
  return typeof window.matchMedia === 'function' && window.matchMedia(DARK_QUERY).matches
}

export function useAppearance() {
  const [preference, setPreferenceState] = useState(readPreference)
  const prefersDark = useSyncExternalStore(subscribe, systemPrefersDark, () => false)
  const resolved: ResolvedAppearance =
    preference === 'system' ? (prefersDark ? 'dark' : 'light') : preference

  const setPreference = useCallback((next: AppearancePreference) => {
    setPreferenceState(next)
    try {
      window.localStorage.setItem(STORAGE_KEY, next)
    } catch {
      // The choice still applies for this session.
    }
  }, [])

  useEffect(() => {
    const root = document.documentElement
    root.dataset.appearance = resolved
    root.style.colorScheme = resolved
  }, [resolved])

  return { preference, resolved, setPreference }
}
