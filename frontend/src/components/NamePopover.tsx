import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { Button, IconButton, SegmentedControl, TextField } from '@radix-ui/themes'
import { Cross2Icon } from '@radix-ui/react-icons'

type Category = 'furniture' | 'equipment'

interface NamePopoverProps {
  /** Accessible name of the form, e.g. "Name the new room". */
  label: string
  title: ReactNode
  fieldLabel: string
  placeholder: string
  submitLabel: string
  emptyMessage: string
  /** Show the furniture/equipment choice used by custom fixtures. */
  withCategory?: boolean
  busy: boolean
  onSubmit: (name: string, category: Category) => void
  onCancel: () => void
}

/** A small prompt that asks for the one thing a canvas tool cannot infer: a name. */
export function NamePopover({
  label,
  title,
  fieldLabel,
  placeholder,
  submitLabel,
  emptyMessage,
  withCategory = false,
  busy,
  onSubmit,
  onCancel,
}: NamePopoverProps) {
  const [name, setName] = useState('')
  const [category, setCategory] = useState<Category>('furniture')
  const [error, setError] = useState<string | null>(null)
  const input = useRef<HTMLInputElement>(null)

  useEffect(() => {
    input.current?.focus({ preventScroll: true })
  }, [])

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const trimmed = name.trim()
    if (!trimmed) {
      setError(emptyMessage)
      return
    }
    if (trimmed.length > 120) {
      setError('Use 120 characters or fewer.')
      return
    }
    setError(null)
    onSubmit(trimmed, category)
  }

  return (
    <form
      className="name-popover"
      aria-label={label}
      onSubmit={submit}
      onKeyDown={(event) => {
        if (event.key === 'Escape') {
          event.stopPropagation()
          onCancel()
        }
      }}
    >
      <div className="name-popover__head">
        <p>{title}</p>
        <IconButton type="button" variant="ghost" color="gray" size="1" aria-label="Discard" onClick={onCancel} disabled={busy}>
          <Cross2Icon aria-hidden="true" />
        </IconButton>
      </div>
      <TextField.Root
        ref={input}
        size="2"
        value={name}
        maxLength={120}
        placeholder={placeholder}
        aria-label={fieldLabel}
        onChange={(event) => setName(event.currentTarget.value)}
        disabled={busy}
      />
      <div className="name-popover__row">
        {withCategory ? (
          <SegmentedControl.Root
            size="1"
            value={category}
            onValueChange={(value) => setCategory(value as Category)}
            aria-label="Fixture category"
          >
            <SegmentedControl.Item value="furniture">Furniture</SegmentedControl.Item>
            <SegmentedControl.Item value="equipment">Equipment</SegmentedControl.Item>
          </SegmentedControl.Root>
        ) : <span />}
        <Button type="submit" size="2" loading={busy}>{submitLabel}</Button>
      </div>
      {error && <p className="name-popover__error" role="alert">{error}</p>}
    </form>
  )
}
