import { useEffect, useRef, useState } from 'react'
import { transcribe } from '../api'
import { Recorder, recording, speaker } from '../voice'
import { CheckIcon, CloseIcon, MicIcon } from './Icons'

const MAX_SECONDS = 120

export function Composer({ onSend, disabled, placeholder }: {
  onSend: (text: string) => void
  disabled: boolean
  placeholder: string
}) {
  const [text, setText] = useState('')
  const ref = useRef<HTMLTextAreaElement>(null)
  const [mode, setMode] = useState<'type' | 'recording' | 'transcribing'>('type')
  const [secs, setSecs] = useState(0)
  const [level, setLevel] = useState(0)
  const [voiceError, setVoiceError] = useState<string | null>(null)
  const recorder = useRef<Recorder | null>(null)
  const [speaking, setSpeaking] = useState(speaker.busy)      // read-aloud in progress -> no dictation
  useEffect(() => speaker.subscribe((_, s) => setSpeaking(s !== 'idle')), [])
  useEffect(() => { recording.set(mode === 'recording') }, [mode])

  useEffect(() => {                         // auto-grow up to ~8 lines
    const el = ref.current
    if (!el) return
    el.style.height = 'auto'
    el.style.height = `${Math.min(el.scrollHeight, 200)}px`
    el.style.overflowY = el.scrollHeight > 200 ? 'auto' : 'hidden'   // scrollbar only on demand
  }, [text, mode])
  useEffect(() => { if (!disabled && mode === 'type') ref.current?.focus() }, [disabled, mode])

  const send = () => {
    const t = text.trim()
    if (!t || disabled) return
    onSend(t)
    setText('')
  }

  // ---- speech to text ------------------------------------------------------------------------
  const startRecording = async () => {
    setVoiceError(null)
    const r = new Recorder()
    let last = 0
    r.onLevel = (v) => {                    // throttle meter updates (~12 fps)
      const now = performance.now()
      if (now - last > 80) { last = now; setLevel(v) }
    }
    try {
      await r.start()
    } catch {
      r.cancel()
      setVoiceError('Microphone access is blocked. Allow it in your browser to dictate.')
      return
    }
    recorder.current = r
    setSecs(0)
    setMode('recording')
  }

  const finishRecording = async () => {
    const r = recorder.current
    recorder.current = null
    if (!r) return
    setMode('transcribing')
    try {
      const audio = await r.stop()
      const heard = audio ? (await transcribe(audio)).trim() : ''
      if (heard) setText((t) => (t.trim() ? `${t.trimEnd()} ${heard}` : heard))
      else setVoiceError("Didn't catch that. Try again.")
    } catch {
      setVoiceError('Transcription failed. Please try again.')
    } finally {
      setMode('type')
      setLevel(0)
    }
  }

  const cancelRecording = () => {
    recorder.current?.cancel()
    recorder.current = null
    setMode('type')
    setLevel(0)
  }

  useEffect(() => {                         // timer, auto-stop, Esc to cancel
    if (mode !== 'recording') return
    const t = setInterval(() => setSecs((s) => s + 1), 1000)
    const key = (e: KeyboardEvent) => { if (e.key === 'Escape') cancelRecording(); if (e.key === 'Enter') finishRecording() }
    document.addEventListener('keydown', key)
    return () => { clearInterval(t); document.removeEventListener('keydown', key) }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mode])
  useEffect(() => { if (mode === 'recording' && secs >= MAX_SECONDS) finishRecording() },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [secs, mode])
  useEffect(() => () => recorder.current?.cancel(), [])
  useEffect(() => { if (!voiceError) return; const t = setTimeout(() => setVoiceError(null), 4000); return () => clearTimeout(t) }, [voiceError])

  const clock = `${Math.floor(secs / 60)}:${String(secs % 60).padStart(2, '0')}`
  const bars = [0.55, 0.8, 1, 0.8, 0.55].map((w) => Math.max(0.12, Math.min(1, level * 9 * w)))

  return (
    <form className="composer" onSubmit={(e) => { e.preventDefault(); send() }}>
      {mode === 'type' ? (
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
      ) : (
        <div className="voice-bar" aria-live="polite">
          {mode === 'recording' ? (
            <>
              <span className="rec-dot" aria-hidden />
              <span className="voice-label">Listening</span>
              <span className="meter" aria-hidden>{bars.map((b, i) => <i key={i} style={{ transform: `scaleY(${b})` }} />)}</span>
              <span className="voice-clock">{clock}</span>
            </>
          ) : (
            <><span className="spinner" /><span className="voice-label">Transcribing…</span></>
          )}
        </div>
      )}

      {voiceError && <div className="voice-error" role="status">{voiceError}</div>}

      {mode === 'recording' ? (
        <>
          <button type="button" className="icon-btn voice-btn" onClick={cancelRecording} title="Cancel (Esc)" aria-label="Cancel recording">
            <CloseIcon />
          </button>
          <button type="button" className="send" onClick={finishRecording} title="Done (Enter)" aria-label="Stop and transcribe">
            <CheckIcon size={17} />
          </button>
        </>
      ) : (
        <>
          <button type="button" className="icon-btn voice-btn" onClick={startRecording}
                  disabled={mode === 'transcribing' || speaking}
                  title={speaking ? 'Stop read-aloud to dictate' : 'Dictate'} aria-label="Dictate a message"><MicIcon /></button>
          <button type="submit" className="send" disabled={disabled || !text.trim() || mode !== 'type'} aria-label="Send">
            {disabled ? <span className="spinner light" /> : '↑'}
          </button>
        </>
      )}
    </form>
  )
}
