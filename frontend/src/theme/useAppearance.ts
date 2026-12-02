import { useCallback, useEffect, useState, useSyncExternalStore } from 'react'

export type AppearancePreference = 'light' | 'dark' | 'system'
export type ResolvedAppearance = 'light' | 'dark'
export type Palette = 'technical' | 'blueprint' | 'graphite'

/** Radix scales per palette; semantic roles in tokens.css stay the same. */
export const PALETTE_SCALES: Record<Palette, { accent: 'indigo' | 'blue' | 'brown'; gray: 'slate' | 'sand' }> = {
  technical: { accent: 'indigo', gray: 'slate' },
  blueprint: { accent: 'blue', gray: 'slate' },
  graphite: { accent: 'brown', gray: 'sand' },
}

const STORAGE_KEY = 'draftforge.appearance'
const PALETTE_KEY = 'draftforge.palette'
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

function readPalette(): Palette {
  try {
    const stored = window.localStorage.getItem(PALETTE_KEY)
    if (stored === 'technical' || stored === 'blueprint' || stored === 'graphite') return stored
  } catch {
    // Fall back to the default palette.
  }
  return 'technical'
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
  const [palette, setPaletteState] = useState(readPalette)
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

  const setPalette = useCallback((next: Palette) => {
    setPaletteState(next)
    try {
      window.localStorage.setItem(PALETTE_KEY, next)
    } catch {
      // The choice still applies for this session.
    }
  }, [])

  useEffect(() => {
    const root = document.documentElement
    root.dataset.appearance = resolved
    root.style.colorScheme = resolved
  }, [resolved])

  useEffect(() => {
    document.documentElement.dataset.palette = palette
  }, [palette])

  return { preference, resolved, setPreference, palette, setPalette }
}
