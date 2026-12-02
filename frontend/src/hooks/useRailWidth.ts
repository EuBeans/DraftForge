import { useCallback, useState } from 'react'

const STORAGE_KEY = 'draftforge.railWidth'
const REM = 16
export const RAIL_MIN = 20 * REM
export const RAIL_DEFAULT = 24 * REM
export const RAIL_MAX = 36 * REM

const clamp = (value: number) => Math.round(Math.min(RAIL_MAX, Math.max(RAIL_MIN, value)))

function readWidth(): number {
  try {
    const stored = Number(window.localStorage.getItem(STORAGE_KEY))
    if (Number.isFinite(stored) && stored > 0) return clamp(stored)
  } catch {
    // Fall back to the default width.
  }
  return RAIL_DEFAULT
}

export function useRailWidth() {
  const [width, setWidthState] = useState(readWidth)
  const setWidth = useCallback((next: number, persist = true) => {
    const value = clamp(next)
    setWidthState(value)
    if (!persist) return
    try {
      window.localStorage.setItem(STORAGE_KEY, String(value))
    } catch {
      // The width still applies for this session.
    }
  }, [])
  return { width, setWidth }
}
