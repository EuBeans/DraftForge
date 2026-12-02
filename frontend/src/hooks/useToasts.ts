import { useCallback, useRef, useState } from 'react'

export type ToastTone = 'error' | 'warning'

export interface Toast {
  id: number
  tone: ToastTone
  message: string
  leaving?: boolean
}

const EXIT_MS = 300
const MAX_TOASTS = 3

/** Toasts are reserved for failures that have no visible origin; success stays silent. */
export function useToasts() {
  const [toasts, setToasts] = useState<Toast[]>([])
  const nextId = useRef(1)

  const dismiss = useCallback((id: number) => {
    setToasts((current) => current.map((toast) => (toast.id === id ? { ...toast, leaving: true } : toast)))
    window.setTimeout(() => setToasts((current) => current.filter((toast) => toast.id !== id)), EXIT_MS)
  }, [])

  const notify = useCallback((message: string, tone: ToastTone = 'error') => {
    setToasts((current) => {
      if (current.some((toast) => toast.message === message && !toast.leaving)) return current
      const toast = { id: nextId.current++, tone, message }
      return [...current, toast].slice(-MAX_TOASTS)
    })
  }, [])

  return { toasts, notify, dismiss }
}
