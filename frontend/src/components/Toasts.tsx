import { useEffect, useState } from 'react'
import { IconButton } from '@radix-ui/themes'
import { Cross2Icon, CrossCircledIcon, ExclamationTriangleIcon } from '@radix-ui/react-icons'
import type { Toast } from '../hooks/useToasts'

const DWELL_MS = 6000

function ToastItem({ toast, onDismiss }: { toast: Toast; onDismiss: (id: number) => void }) {
  const [paused, setPaused] = useState(false)

  useEffect(() => {
    if (paused || toast.leaving) return
    const timer = window.setTimeout(() => onDismiss(toast.id), DWELL_MS)
    return () => window.clearTimeout(timer)
  }, [paused, toast.id, toast.leaving, onDismiss])

  const Icon = toast.tone === 'error' ? CrossCircledIcon : ExclamationTriangleIcon
  return (
    <li
      className="toast"
      data-tone={toast.tone}
      data-leaving={toast.leaving || undefined}
      role={toast.tone === 'error' ? 'alert' : 'status'}
      onPointerEnter={() => setPaused(true)}
      onPointerLeave={() => setPaused(false)}
      onFocus={() => setPaused(true)}
      onBlur={() => setPaused(false)}
    >
      <Icon className="toast__icon" aria-hidden="true" />
      <p className="toast__message">{toast.message}</p>
      <IconButton
        size="1"
        variant="ghost"
        color="gray"
        type="button"
        aria-label="Dismiss notification"
        onClick={() => onDismiss(toast.id)}
      >
        <Cross2Icon />
      </IconButton>
    </li>
  )
}

export function ToastRegion({ toasts, onDismiss }: { toasts: Toast[]; onDismiss: (id: number) => void }) {
  return (
    <section className="toast-region" aria-label="Notifications">
      {toasts.length > 0 && (
        <ol className="toast-list">
          {toasts.map((toast) => (
            <ToastItem toast={toast} onDismiss={onDismiss} key={toast.id} />
          ))}
        </ol>
      )}
    </section>
  )
}
