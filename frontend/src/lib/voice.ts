import type { ChatMessage } from '@/types'

interface SpeechRecognitionAlternativeLike {
  transcript: string
}

interface SpeechRecognitionResultLike {
  isFinal: boolean
  0: SpeechRecognitionAlternativeLike
}

interface SpeechRecognitionEventLike {
  resultIndex: number
  results: ArrayLike<SpeechRecognitionResultLike>
}

interface SpeechRecognitionErrorEventLike {
  error: string
}

export interface SpeechRecognitionLike {
  continuous: boolean
  interimResults: boolean
  lang: string
  onresult: ((event: SpeechRecognitionEventLike) => void) | null
  onerror: ((event: SpeechRecognitionErrorEventLike) => void) | null
  onend: (() => void) | null
  start: () => void
  stop: () => void
  abort: () => void
}

type SpeechRecognitionConstructor = new () => SpeechRecognitionLike

function getSpeechRecognitionCtor(): SpeechRecognitionConstructor | null {
  if (typeof window === 'undefined') return null
  const win = window as unknown as {
    SpeechRecognition?: SpeechRecognitionConstructor
    webkitSpeechRecognition?: SpeechRecognitionConstructor
  }
  return win.SpeechRecognition || win.webkitSpeechRecognition || null
}

export function isSpeechRecognitionSupported(): boolean {
  return getSpeechRecognitionCtor() !== null
}

export function isSpeechSynthesisSupported(): boolean {
  return typeof window !== 'undefined' && 'speechSynthesis' in window && typeof SpeechSynthesisUtterance !== 'undefined'
}

export function createSpeechRecognition(): SpeechRecognitionLike | null {
  const Ctor = getSpeechRecognitionCtor()
  if (!Ctor) return null
  const recognition = new Ctor()
  recognition.continuous = false
  recognition.interimResults = true
  recognition.lang = 'en-US'
  return recognition
}

/**
 * Strip markdown syntax, URLs, and citation brackets so text sounds natural when spoken aloud.
 */
export function cleanTextForSpeech(raw: string): string {
  return raw
    .replace(/```[\s\S]*?```/g, ' code block ')
    .replace(/`([^`]+)`/g, '$1')
    .replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '$1')
    .replace(/https?:\/\/\S+/g, '')
    .replace(/\[\d+\]/g, '')
    .replace(/[*_~#>]+/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
}

export function getSpeakableMessageText(msg: ChatMessage): string {
  const fetchSummary = msg.artifacts_json?.fetch_summary
  if (fetchSummary) {
    const parts = [fetchSummary.headline, fetchSummary.ai_summary].filter(Boolean)
    if (parts.length > 0) {
      return cleanTextForSpeech(parts.join('. '))
    }
  }
  return cleanTextForSpeech(msg.content || '')
}

export function stopSpeaking(): void {
  if (!isSpeechSynthesisSupported()) return
  try {
    window.speechSynthesis.cancel()
  } catch {
    // Ignore synthesis cancel errors in restricted environments
  }
}

export function speakText(
  text: string,
  callbacks?: {
    onStart?: () => void
    onEnd?: () => void
    onError?: () => void
  },
): boolean {
  const cleaned = cleanTextForSpeech(text)
  if (!cleaned || !isSpeechSynthesisSupported()) {
    callbacks?.onError?.()
    return false
  }

  try {
    window.speechSynthesis.cancel()
    const utterance = new SpeechSynthesisUtterance(cleaned)
    utterance.rate = 1.02
    utterance.pitch = 1.0

    const voices = window.speechSynthesis.getVoices()
    const preferred =
      voices.find((v) => v.lang.startsWith('en') && /natural|google|microsoft|samantha/i.test(v.name)) ||
      voices.find((v) => v.lang.startsWith('en'))
    if (preferred) {
      utterance.voice = preferred
    }

    utterance.onstart = () => callbacks?.onStart?.()
    utterance.onend = () => callbacks?.onEnd?.()
    utterance.onerror = () => callbacks?.onError?.()

    window.speechSynthesis.speak(utterance)
    return true
  } catch {
    callbacks?.onError?.()
    return false
  }
}
