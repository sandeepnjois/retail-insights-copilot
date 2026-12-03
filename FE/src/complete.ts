// Inline completion for the composer (ghost text, Tab to accept). Runs locally on every keystroke:
//   1. whole questions: what's typed is the start of a known question (persona starters, earlier "ask next"
//      suggestions, the user's own past questions)
//   2. terms: the last 1-4 typed words are the start of a domain term (KPI, scope unit, tenant value, knowledge document, file, metric)
//      e.g. "out-of-st" -> "ock rate", "net sales v" -> "s plan", "Tac" -> "oma Mall"

export interface Vocabulary {
  terms: { text: string; weight: number; kind: string }[]
  questions: string[]
}

export interface Completer {
  complete: (text: string) => string | null
  learn: (question: string) => void          // questions asked / suggested in this session
}

const WORD = /[\p{L}\p{N}][\p{L}\p{N}'’%-]*/gu
const MIN_PHRASE = 4                          // characters typed before a whole question is offered
const MIN_WORD = 3                            // characters of a single word before it is completed
const STRONG = 5                              // weight of terms a finished word may continue into (metrics, KPIs, scope units)

export function makeCompleter(vocab: Vocabulary | null): Completer {
  const terms = (vocab?.terms ?? []).map((t) => ({ text: t.text, lower: t.text.toLowerCase(), weight: t.weight }))   // ranked by the server
  const questions = [...(vocab?.questions ?? [])]
  // words that are already complete on their own: don't "extend" them ("site" -> "sites")
  const words = new Set<string>()
  const addWords = (s: string) => { for (const w of s.toLowerCase().match(WORD) ?? []) words.add(w) }
  terms.forEach((t) => addWords(t.text))
  questions.forEach(addWords)

  // user's own words (from their questions), so their vocabulary completes too
  const learned = new Map<string, number>()
  const learnWords = (s: string) => {
    for (const w of s.match(WORD) ?? []) if (w.length >= 5) learned.set(w, (learned.get(w) ?? 0) + 1)
  }
  questions.forEach(learnWords)

  return {
    learn(q: string) {
      const t = q.trim()
      if (t.length < 12) return
      const i = questions.findIndex((x) => x.toLowerCase() === t.toLowerCase())
      if (i >= 0) questions.splice(i, 1)
      questions.unshift(t)
      addWords(t)
      learnWords(t)
    },

    complete(text: string): string | null {
      if (!text.trim()) return null
      const lower = text.toLowerCase()

      // 1. whole question
      if (text.trim().length >= MIN_PHRASE) {
        const q = questions.find((x) => x.length > text.length && x.toLowerCase().startsWith(lower))
        if (q) return q.slice(text.length)
      }

      // 2. term / word: only while a word is being typed
      if (/\s$/.test(text)) return null
      const spans = [...text.matchAll(WORD)]
      const last = spans[spans.length - 1]
      if (!last || last.index! + last[0].length !== text.length) return null
      const minK = last[0].length < MIN_WORD ? 2 : 1                // "net sales v": the phrase carries it
      for (let k = Math.min(4, spans.length); k >= minK; k--) {
        const tail = lower.slice(spans[spans.length - k].index!)
        // a finished word only continues into a longer term ("foot" -> " traffic"), never into another word
        const whole = words.has(tail.slice(tail.lastIndexOf(' ') + 1))
        const hit = terms.find((t) => t.lower.length > tail.length && t.lower.startsWith(tail)
                                      && (!whole || (t.lower[tail.length] === ' ' && t.weight >= STRONG)))
        if (hit) return hit.text.slice(tail.length)
      }
      if (last[0].length < MIN_WORD || words.has(last[0].toLowerCase())) return null
      // the user's own frequent words
      const partial = last[0].toLowerCase()
      let best: [string, number] | null = null
      for (const [w, n] of learned) {
        if (w.length > partial.length && w.toLowerCase().startsWith(partial) && (!best || n > best[1])) best = [w, n]
      }
      return best ? best[0].slice(partial.length) : null
    },
  }
}
