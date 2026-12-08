/*
 * Voice mode while it is on: owns the live voice call (microphone in, answers read aloud) and shows a small
 * floater with its state above the voice button.
 */
import { useEffect, useRef, useState, type MutableRefObject } from 'react'
import { LiveVoiceCall, type LiveMessage, type LiveState } from '../liveVoice'

const LABEL: Record<LiveState, string> = {
  connecting: 'Connecting…', listening: 'Listening', thinking: 'Thinking', speaking: 'Speaking', ended: 'Voice off',
}
const clock = (s: number) => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`

/** Voice mode while it is on: owns the call and shows a small floater above the wave button (the button itself
 *  turns voice mode on and off). What the user says is posted to the chat (`onUtterance`); the chat feeds its
 *  answers to `callRef` to be read aloud. Tap the floater while it speaks to stop it. */
export function VoiceFloater({ callRef, conversationId, busy, detail, onUtterance, onEnded }: {
  callRef: MutableRefObject<LiveVoiceCall | null>
  conversationId: string | null
  busy: boolean                                   // the chat is working on an answer
  detail?: string                                 // what it is doing (the running agent step)
  onUtterance: (text: string) => void
  onEnded: () => void                             // the call ended on its own (error, time or credit limit)
}) {
  const [phase, setPhase] = useState<'connecting' | 'live' | 'ended'>('connecting')
  const [playing, setPlaying] = useState(false)
  const [started, setStarted] = useState<number | null>(null)
  const [now, setNow] = useState(() => Date.now())
  const [error, setError] = useState<string | null>(null)
  const pill = useRef<HTMLButtonElement>(null)
  const utter = useRef(onUtterance)
  const ended = useRef(onEnded)
  useEffect(() => { utter.current = onUtterance; ended.current = onEnded }, [onUtterance, onEnded])

  useEffect(() => {
    const c = new LiveVoiceCall()
    callRef.current = c
    c.onMessage = (m: LiveMessage) => {
      if (m.type === 'ready') { setStarted(Date.now()); setPhase('live') }
      else if (m.type === 'transcript') {
        const text = String(m.text ?? '').trim()
        if (m.role === 'user' && /[\p{L}\p{N}]/u.test(text) && text.length > 1) utter.current(text)
      } else if (m.type === 'error') setError(m.message as string)
      else if (m.type === 'ended' || m.type === 'closed') setPhase('ended')
    }
    c.onPlaying = setPlaying
    c.onLevel = (mic, out) => {
      const level = Math.min(1, Math.max(mic * 4, out * 3))
      pill.current?.style.setProperty('--level', level.toFixed(3))
    }
    c.start({ conversationId }).catch((e: Error) => {
      setError(e.name === 'NotAllowedError' ? 'Microphone access is blocked' : 'Voice is unavailable')
      setPhase('ended')
    })
    return () => { c.end(); if (callRef.current === c) callRef.current = null }   // one call while voice mode is on
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // A chat created by the first spoken question: record it on the call
  useEffect(() => { if (conversationId) callRef.current?.setConversation(conversationId) }, [conversationId, phase, callRef])

  useEffect(() => {
    if (phase === 'ended') { const t = setTimeout(() => ended.current(), error ? 4000 : 800); return () => clearTimeout(t) }
    if (phase !== 'live') return
    const t = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(t)
  }, [phase, error])

  const state: LiveState = phase === 'ended' ? 'ended' : phase === 'connecting' ? 'connecting'
    : playing ? 'speaking' : busy ? 'thinking' : 'listening'
  const seconds = started ? Math.max(0, Math.round((now - started) / 1000)) : 0
  const title = state === 'speaking' ? 'Tap to stop speaking'
    : state === 'thinking' && detail ? detail
    : started ? `Voice mode on · ${clock(seconds)}` : undefined

  return (
    <button ref={pill} type="button" className={`voice-floater is-${state}`} role="status" title={title}
            onClick={() => state === 'speaking' && callRef.current?.interrupt()}>
      <span className="vf-bars" aria-hidden><i /><i /><i /><i /></span>
      <span className="vf-label">{error && state === 'ended' ? error : LABEL[state]}</span>
    </button>
  )
}
