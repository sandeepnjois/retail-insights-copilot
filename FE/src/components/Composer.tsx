import { useEffect, useRef, useState } from 'react'

export function Composer({ onSend, disabled, placeholder }: {
  onSend: (text: string) => void
  disabled: boolean
  placeholder: string
}) {
  const [text, setText] = useState('')
  const ref = useRef<HTMLTextAreaElement>(null)

  useEffect(() => {                         // auto-grow up to ~8 lines
    const el = ref.current
    if (!el) return
    el.style.height = 'auto'
    el.style.height = `${Math.min(el.scrollHeight, 200)}px`
    el.style.overflowY = el.scrollHeight > 200 ? 'auto' : 'hidden'   // scrollbar only on demand
  }, [text])
  useEffect(() => { if (!disabled) ref.current?.focus() }, [disabled])

  const send = () => {
    const t = text.trim()
    if (!t || disabled) return
    onSend(t)
    setText('')
  }

  return (
    <form className="composer" onSubmit={(e) => { e.preventDefault(); send() }}>
      <textarea
        ref={ref}
        rows={1}
        value={text}
        placeholder={placeholder}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
            e.preventDefault()
            send()
          }
        }}
      />
      <button type="submit" className="send" disabled={disabled || !text.trim()} aria-label="Send">
        {disabled ? <span className="spinner light" /> : '↑'}
      </button>
    </form>
  )
}
