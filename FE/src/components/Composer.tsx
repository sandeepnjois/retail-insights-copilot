/*
 * The message box: text with autocomplete, file attachments, speech-to-text dictation, voice mode, and the send /
 * stop button. While an answer is being written, Enter queues the question instead (sent when the answer is done),
 * and a queued question can steer the answer still being written instead. A hint in the empty box rotates between
 * "Esc to stop" and "Enter to queue".
 */
import type { ReactNode } from 'react'
import { useEffect, useRef, useState } from 'react'
import { transcribe } from '../api'
import type { Completer } from '../complete'
import { ACCEPT, describeSize, formatBytes, kindOf, pendingState, type PendingFile } from '../files'
import { Recorder, recording, speaker } from '../voice'
import { FileChip } from './FileChip'
import { CheckIcon, CloseIcon, MicIcon, PaperclipIcon, QueueIcon, SteerIcon, StopIcon, WaveIcon } from './Icons'

const MAX_SECONDS = 120
const HINT_SECONDS = 4.5               // the busy hint swaps between its lines this often

/** A question typed while an answer was being written: sent when it is done, or used to steer it. */
export interface QueuedQuestion {
  id: string
  text: string
  state: 'queued' | 'steering'           // steering: sent to the running answer, waiting for it to be taken
}

/** The lines shown in the empty box while an answer is being written, one at a time, sliding up. */
function BusyHint({ queueing }: { queueing: boolean }) {
  const lines = queueing ? ['Working on your answer… press Esc to stop', 'Type a new question and press Enter to queue it']
                         : ['Working on your answer… press Esc to stop']
  const [tick, setTick] = useState(0)
  useEffect(() => {
    if (lines.length < 2) return
    const t = setInterval(() => setTick((n) => n + 1), HINT_SECONDS * 1000)
    return () => clearInterval(t)
  }, [lines.length])
  const now = lines[tick % lines.length]
  const before = tick > 0 ? lines[(tick - 1) % lines.length] : null
  return (
    <div className="busy-hint" aria-hidden>
      {before && before !== now && <span key={`out-${tick}`} className="busy-line is-out">{before}</span>}
      <span key={`in-${tick}`} className={`busy-line ${tick > 0 ? 'is-in' : ''}`}>{now}</span>
    </div>
  )
}


export function Composer({ onSend, disabled, locked, placeholder, attachments = [], onAttach, onRemoveAttachment, completer, fill, onStop, stopping, onLiveVoice, liveOn, liveFloater, focusKey, onQueue, queued = [], onSteer, onUnqueue }: {
  onSend: (text: string) => void
  disabled: boolean
  focusKey?: string                        // changes on a new chat / another chat: the box takes the focus
  onQueue?: (text: string) => void         // an answer is being written: Enter queues the question instead
  queued?: QueuedQuestion[]
  onSteer?: (id: string) => void           // use a queued question to steer the answer being written
  onUnqueue?: (id: string) => void
  onStop?: () => void                      // an answer is being generated: the send button becomes Stop (also Esc)
  stopping?: boolean
  onLiveVoice?: () => void                 // turn voice mode on / off (button next to dictation)
  liveOn?: boolean
  liveFloater?: ReactNode            // shown above the button while voice mode is on
  locked?: string | null            // e.g. out of credits: nothing can be sent; shown as the placeholder
  placeholder: string
  attachments?: PendingFile[]
  onAttach?: (files: File[]) => void
  onRemoveAttachment?: (key: string) => void
  completer?: Completer                       // inline completion (ghost text, Tab to accept)
  fill?: { text: string; n: number } | null   // put a suggested question in the box to edit (n changes per click)
}) {
  const fileInput = useRef<HTMLInputElement>(null)
  const uploading = attachments.some((a) => pendingState(a) === 'uploading')
  const [text, setText] = useState('')
  const ref = useRef<HTMLTextAreaElement>(null)
  const ghostRef = useRef<HTMLDivElement>(null)
  const [atEnd, setAtEnd] = useState(true)                 // completion only when the caret is at the end
  const [dismissed, setDismissed] = useState<string | null>(null)
  const ghost = completer && atEnd && text !== dismissed ? completer.complete(text) : null
  const accept = () => {
    if (!ghost) return false
    setText(text + ghost)
    setAtEnd(true)
    return true
  }
  const caret = () => {
    const el = ref.current
    if (el) setAtEnd(el.selectionStart === el.value.length && el.selectionEnd === el.value.length)
  }

  useEffect(() => {                         // a clicked suggestion lands in the box, ready to edit
    if (!fill) return
    setText(fill.text)
    setDismissed(fill.text)
    requestAnimationFrame(() => {
      const el = ref.current
      if (!el) return
      el.focus()
      el.setSelectionRange(fill.text.length, fill.text.length)
    })
  }, [fill])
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
    if (ghostRef.current) ghostRef.current.scrollTop = el.scrollTop
  }, [text, mode, ghost])
  useEffect(() => { if (!disabled && mode === 'type') ref.current?.focus() }, [disabled, mode])
  useEffect(() => {                         // a new chat (button or shortcut) or another chat: ready to type
    if (focusKey === undefined) return
    const r = requestAnimationFrame(() => ref.current?.focus())
    return () => cancelAnimationFrame(r)
  }, [focusKey])

  const queueing = disabled && !!onQueue && !locked
  const send = () => {
    const t = text.trim()
    if (!t || locked || uploading) return
    if (disabled) {
      if (!queueing) return
      onQueue!(t)                           // sent when the current answer is done (or used to steer it)
      setText('')
      return
    }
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
    <form className={`composer ${attachments.length || queued.length ? 'has-files' : ''}`} data-tour="composer" onSubmit={(e) => { e.preventDefault(); send() }}>
      {attachments.length > 0 && (
        <div className="attach-row">
          {attachments.map((a) => {
            const st = pendingState(a)
            const meta = st === 'failed' ? (a.error ?? a.upload?.error ?? 'Failed')
              : st === 'uploading' ? `Uploading… ${Math.round(a.progress * 100)}%`
              : st === 'processing' ? 'Reading file…'
              : a.upload ? `${describeSize(a.upload)} · ${formatBytes(a.size)}` : formatBytes(a.size)
            return <FileChip key={a.key} name={a.name} kind={a.upload?.doc_kind ?? kindOf(a.name)} state={st}
                             progress={a.progress} meta={meta} title={st === 'failed' ? meta : a.name}
                             onRemove={onRemoveAttachment && (() => onRemoveAttachment(a.key))} />
          })}
        </div>
      )}
      {queued.length > 0 && (
        <ul className="queue-row" aria-label="Queued questions">
          {queued.map((q) => (
            <li key={q.id} className={`queued is-${q.state}`}>
              <span className="queued-tag">{q.state === 'steering' ? 'Steering' : 'Queued'}</span>
              <span className="queued-text" title={q.text}>{q.text}</span>
              {q.state === 'steering'
                ? <span className="queued-wait"><span className="spinner" /> waiting for the answer to take it</span>
                : onSteer && (
                  <button type="button" className="queued-steer" onClick={() => onSteer(q.id)}
                          title="Use this to change the answer being written, instead of asking it next">
                    <SteerIcon /> Steer the answer
                  </button>
                )}
              {onUnqueue && q.state === 'queued' && (
                <button type="button" className="icon-btn queued-x" onClick={() => onUnqueue(q.id)}
                        title="Remove from the queue" aria-label={`Remove “${q.text}” from the queue`}><CloseIcon size={14} /></button>
              )}
            </li>
          ))}
        </ul>
      )}
      {onAttach && mode === 'type' && (
        <>
          <button type="button" className="icon-btn voice-btn attach-btn" data-tour="attach" onClick={() => fileInput.current?.click()}
                  title="Attach files (PDF, PowerPoint, Word, Excel, CSV, Markdown, text)" aria-label="Attach files">
            <PaperclipIcon />
          </button>
          <input ref={fileInput} type="file" multiple accept={ACCEPT} hidden
                 onChange={(e) => { const f = [...(e.target.files ?? [])]; e.target.value = ''; if (f.length) onAttach(f) }} />
        </>
      )}
      {mode === 'type' ? (
        <div className="input-wrap">
        {disabled && !text && !locked && !ghost && <BusyHint queueing={queueing} />}
        {ghost && (
          <div className="ghost" ref={ghostRef} aria-hidden>
            <span className="ghost-typed">{text}</span><span className="ghost-text">{ghost}</span>
            <kbd className="ghost-key">Tab</kbd>
          </div>
        )}
        <textarea
          ref={ref}
          rows={1}
          value={text}
          placeholder={locked ?? (disabled && !text ? '' : placeholder)}
          disabled={!!locked}
          aria-autocomplete="inline"
          aria-label="Message"
          onChange={(e) => { setText(e.target.value); caret() }}
          onSelect={caret}
          onScroll={(e) => { if (ghostRef.current) ghostRef.current.scrollTop = e.currentTarget.scrollTop }}
          onPaste={(e) => {
            const f = [...e.clipboardData.files]
            if (f.length && onAttach) { e.preventDefault(); onAttach(f) }
          }}
          onKeyDown={(e) => {
            if (e.nativeEvent.isComposing) return
            if (ghost && ((e.key === 'Tab' && !e.shiftKey) || e.key === 'ArrowRight') && accept()) {
              e.preventDefault()
              return
            }
            if (ghost && e.key === 'Escape') { setDismissed(text); return }
            if (e.key === 'Escape' && onStop) { e.preventDefault(); onStop(); return }
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault()
              send()
            }
          }}
        />
        </div>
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
          <span className="composer-actions">
          <button type="button" className="icon-btn voice-btn" data-tour="voice" onClick={startRecording}
                  disabled={mode === 'transcribing' || speaking || !!locked}
                  title={speaking ? 'Stop read-aloud to dictate' : 'Dictate'} aria-label="Dictate a message"><MicIcon /></button>
          {onLiveVoice && (
            <span className="live-wrap">
              {liveOn && liveFloater}
              <button type="button" className={`icon-btn voice-btn live-btn ${liveOn ? 'is-on' : ''}`} onClick={onLiveVoice}
                      disabled={!liveOn && (mode === 'transcribing' || !!locked)}
                      title={liveOn ? 'End voice mode' : 'Voice mode: talk with the copilot'} aria-pressed={!!liveOn}
                      aria-label={liveOn ? 'End voice mode' : 'Start voice mode'}><WaveIcon /></button>
            </span>
          )}
          {queueing && text.trim() && mode === 'type' && (
            <button type="button" className="icon-btn voice-btn queue-btn" onClick={send} disabled={uploading}
                    title="Queue this question: it is sent when the answer is done (Enter)" aria-label="Queue this question">
              <QueueIcon />
            </button>
          )}
          {onStop ? (
            <button type="button" className="send stop" onClick={onStop} disabled={stopping}
                    aria-label={stopping ? 'Stopping' : 'Stop generating'} title={stopping ? 'Stopping…' : 'Stop (Esc)'}>
              {stopping ? <span className="spinner light" /> : <StopIcon size={14} />}
            </button>
          ) : (
            <button type="submit" className="send" disabled={disabled || !!locked || uploading || !text.trim() || mode !== 'type'}
                    aria-label="Send" title={uploading ? 'Waiting for the upload to finish' : undefined}>
              {disabled ? <span className="spinner light" /> : '↑'}
            </button>
          )}
          </span>
        </>
      )}
    </form>
  )
}
