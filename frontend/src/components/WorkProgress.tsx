import { useEffect, useState } from 'react'

function useElapsedSeconds() {
  const [startedAt] = useState(() => Date.now())
  const [now, setNow] = useState(startedAt)
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [])
  return Math.max(0, Math.floor((now - startedAt) / 1000))
}

const formatElapsed = (seconds: number) =>
  seconds < 60 ? `${seconds}s` : `${Math.floor(seconds / 60)}m ${String(seconds % 60).padStart(2, '0')}s`

/** Indeterminate progress: the provider reports no step-level progress, so no percentage is shown. */
export function WorkProgress({ label, detail }: { label: string; detail?: string }) {
  const elapsed = useElapsedSeconds()
  return (
    <div className="work-progress">
      <div className="work-progress__header">
        <span className="work-progress__label" role="status">
          {label}
        </span>
        <span className="work-progress__elapsed" aria-hidden="true">
          {formatElapsed(elapsed)}
        </span>
      </div>
      <div className="work-progress__track" role="progressbar" aria-label={label} aria-busy="true">
        <span className="work-progress__bar" />
      </div>
      {detail && <span className="work-progress__detail">{detail}</span>}
    </div>
  )
}
