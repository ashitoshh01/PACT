import React, { useCallback, useEffect, useRef, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import {
  AlertTriangle,
  BookOpen,
  Bot,
  CheckCircle2,
  ChevronUp,
  Database,
  ExternalLink,
  Eye,
  FileText,
  FolderOpen,
  Lock,
  Mail,
  Mic,
  MicOff,
  Plug,
  RotateCw,
  Send,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Square,
  Table2,
  Volume2,
  VolumeX,
  X,
  XCircle,
} from 'lucide-react'
import { useAuth } from '@/contexts/AuthContext'
import { api, getCachedData, invalidateApiCache, subscribeSSE } from '@/lib/api'
import { AttackChainGraph } from '@/components/AttackChainGraph'
import { Button, SensitivityBadge, StatusPill } from '@/components/ui/primitives'
import { formatDateTime } from '@/lib/utils'
import {
  createSpeechRecognition,
  getSpeakableMessageText,
  isSpeechRecognitionSupported,
  isSpeechSynthesisSupported,
  speakText,
  stopSpeaking,
  type SpeechRecognitionLike,
} from '@/lib/voice'
import type { ChatMessage, CitationItem, ConversationDetail, KnowledgeBase, TaskDetail } from '@/types'

function getTimeGreeting(date = new Date()): string {
  const hour = date.getHours()
  if (hour < 12) return 'Good Morning'
  if (hour < 17) return 'Good Afternoon'
  return 'Good Evening'
}

export function ChatWorkspacePage() {
  const { conversationId } = useParams<{ conversationId?: string }>()
  const navigate = useNavigate()
  const { user, refreshConversations, lastWorkspaceEvent } = useAuth()

  const [conversation, setConversation] = useState<ConversationDetail | null>(() =>
    conversationId ? getCachedData<ConversationDetail>(`/conversations/${conversationId}`) ?? null : null,
  )
  const [prompt, setPrompt] = useState('')
  const [priority, setPriority] = useState<'normal' | 'high'>('normal')
  const [sending, setSending] = useState(false)
  const [loadingConv, setLoadingConv] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [inspectTask, setInspectTask] = useState<TaskDetail | null>(null)
  const [actionBusy, setActionBusy] = useState(false)
  const [availableKBs, setAvailableKBs] = useState<KnowledgeBase[]>(
    () => getCachedData<KnowledgeBase[]>('/knowledge/bases') ?? [],
  )
  const [selectedKbIds, setSelectedKbIds] = useState<string[]>([])
  const [isListening, setIsListening] = useState(false)
  const [voiceAutoSpeak, setVoiceAutoSpeak] = useState(false)
  const [speakingMessageId, setSpeakingMessageId] = useState<string | null>(null)

  const bottomRef = useRef<HTMLDivElement>(null)
  const recognitionRef = useRef<SpeechRecognitionLike | null>(null)
  const basePromptBeforeListenRef = useRef('')
  const lastSpokenMsgIdRef = useRef<string | null>(null)
  const activeConvIdRef = useRef<string | undefined>(conversationId)
  const convRefreshTimerRef = useRef<number | null>(null)
  activeConvIdRef.current = conversationId

  useEffect(() => {
    if (typeof api.listKnowledgeBases === 'function') {
      void api
        .listKnowledgeBases()
        .then(setAvailableKBs)
        .catch(() => {})
    }
  }, [])

  const loadConversation = useCallback(async (id: string) => {
    const cached = getCachedData<ConversationDetail>(`/conversations/${id}`)
    if (cached) {
      setConversation(cached)
      setLoadingConv(false)
    } else {
      setConversation(null)
      setLoadingConv(true)
    }
    try {
      const detail = await api.getConversation(id)
      if (activeConvIdRef.current !== id) return
      setConversation(detail)
      setError(null)
    } catch (err) {
      if (activeConvIdRef.current !== id) return
      setError(err instanceof Error ? err.message : 'Unable to load conversation')
    } finally {
      if (activeConvIdRef.current === id) setLoadingConv(false)
    }
  }, [])

  const scheduleConversationRefresh = useCallback(
    (id: string) => {
      if (convRefreshTimerRef.current !== null) {
        window.clearTimeout(convRefreshTimerRef.current)
      }
      convRefreshTimerRef.current = window.setTimeout(() => {
        convRefreshTimerRef.current = null
        invalidateApiCache([`/conversations/${id}`])
        void api
          .getConversation(id)
          .then((updated) => {
            if (activeConvIdRef.current !== id) return
            setConversation(updated)
            setInspectTask((curr) => {
              if (!curr) return curr
              return updated.messages.find((m) => m.task_id === curr.id)?.task ?? curr
            })
          })
          .catch(() => {})
      }, 220)
    },
    [],
  )

  useEffect(() => {
    stopSpeaking()
    setSpeakingMessageId(null)
    if (recognitionRef.current) {
      recognitionRef.current.abort()
      recognitionRef.current = null
      setIsListening(false)
    }
    if (!conversationId) {
      setConversation(null)
      lastSpokenMsgIdRef.current = null
      return
    }
    void loadConversation(conversationId)
  }, [conversationId, loadConversation])

  useEffect(() => {
    return () => {
      stopSpeaking()
      recognitionRef.current?.abort()
      if (convRefreshTimerRef.current !== null) {
        window.clearTimeout(convRefreshTimerRef.current)
        convRefreshTimerRef.current = null
      }
    }
  }, [])

  // Refresh active conversation whenever a relevant task workspace SSE event arrives
  useEffect(() => {
    if (!conversationId || !lastWorkspaceEvent) return
    const eventTaskId = lastWorkspaceEvent.task_id
    if (
      eventTaskId &&
      conversation?.messages?.length &&
      !conversation.messages.some((m) => m.task_id === eventTaskId)
    ) {
      return
    }
    scheduleConversationRefresh(conversationId)
  }, [conversationId, lastWorkspaceEvent?.event_id, scheduleConversationRefresh])

  // Direct SSE stream for any running task in the current thread
  const runningTaskIds = (conversation?.messages || [])
    .map((m) => m.task)
    .filter((t): t is TaskDetail => Boolean(t && ['QUEUED', 'PLANNING', 'RUNNING'].includes(t.status)))
    .map((t) => t.id)

  useEffect(() => {
    if (!conversationId || runningTaskIds.length === 0) return
    const unsubs = runningTaskIds.map((tid) =>
      subscribeSSE(
        `/tasks/${tid}/events`,
        () => {
          scheduleConversationRefresh(conversationId)
        },
        () => {
          scheduleConversationRefresh(conversationId)
          void refreshConversations(true)
        },
      ),
    )
    return () => {
      unsubs.forEach((u) => u())
    }
  }, [conversationId, runningTaskIds.join(','), refreshConversations, scheduleConversationRefresh])

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [conversation?.messages.length])

  // Auto-speak new completed assistant responses when Voice Mode is enabled
  useEffect(() => {
    if (!voiceAutoSpeak || !conversation?.messages?.length) return
    const latest = conversation.messages[conversation.messages.length - 1]
    if (!latest || latest.role !== 'assistant' || latest.id === lastSpokenMsgIdRef.current) return
    const taskStatus = latest.task?.status
    if (taskStatus && ['QUEUED', 'PLANNING', 'RUNNING'].includes(taskStatus)) return

    const text = getSpeakableMessageText(latest)
    if (!text) return
    lastSpokenMsgIdRef.current = latest.id
    speakText(text, {
      onStart: () => setSpeakingMessageId(latest.id),
      onEnd: () => setSpeakingMessageId((curr) => (curr === latest.id ? null : curr)),
      onError: () => setSpeakingMessageId((curr) => (curr === latest.id ? null : curr)),
    })
  }, [voiceAutoSpeak, conversation?.messages])

  const handleToggleSpeak = (msg: ChatMessage) => {
    if (speakingMessageId === msg.id) {
      stopSpeaking()
      setSpeakingMessageId(null)
      return
    }
    if (!isSpeechSynthesisSupported()) {
      setError('Voice playback is not supported in this browser.')
      return
    }
    const text = getSpeakableMessageText(msg)
    if (!text) return
    lastSpokenMsgIdRef.current = msg.id
    speakText(text, {
      onStart: () => setSpeakingMessageId(msg.id),
      onEnd: () => setSpeakingMessageId((curr) => (curr === msg.id ? null : curr)),
      onError: () => setSpeakingMessageId((curr) => (curr === msg.id ? null : curr)),
    })
  }

  const handleToggleListen = () => {
    if (isListening) {
      recognitionRef.current?.stop()
      setIsListening(false)
      return
    }
    if (!isSpeechRecognitionSupported()) {
      setError('Voice microphone input is not supported in this browser. Try Chrome or Edge.')
      return
    }
    const recognition = createSpeechRecognition()
    if (!recognition) return

    stopSpeaking()
    setSpeakingMessageId(null)
    setError(null)
    basePromptBeforeListenRef.current = prompt.trim()

    // Enable voice reply automatically when the user initiates voice input
    setVoiceAutoSpeak(true)

    recognition.onresult = (event) => {
      let transcript = ''
      for (let i = 0; i < event.results.length; i += 1) {
        transcript += event.results[i][0].transcript
      }
      const prefix = basePromptBeforeListenRef.current
      const combined = prefix ? `${prefix} ${transcript.trim()}` : transcript.trim()
      setPrompt(combined)
    }

    recognition.onerror = (event) => {
      setIsListening(false)
      if (event.error !== 'aborted' && event.error !== 'no-speech') {
        setError(`Microphone error: ${event.error}`)
      }
    }

    recognition.onend = () => {
      setIsListening(false)
      recognitionRef.current = null
    }

    recognitionRef.current = recognition
    try {
      recognition.start()
      setIsListening(true)
    } catch {
      setIsListening(false)
      setError('Unable to start microphone. Please check browser microphone permissions.')
    }
  }

  const sendPromptText = async (rawText: string) => {
    const text = rawText.trim()
    if (!text || sending) return
    if (isListening) {
      recognitionRef.current?.stop()
      setIsListening(false)
    }
    stopSpeaking()
    setSpeakingMessageId(null)
    setSending(true)
    setError(null)
    try {
      let targetConvId = conversationId
      if (!targetConvId) {
        const created = await api.createConversation(text.slice(0, 72))
        targetConvId = created.id
        navigate(`/c/${targetConvId}`)
      }
      setPrompt('')
      // Optimistically show the user's message immediately for instant feedback
      const optimisticId = `optimistic-${Date.now()}`
      const nowIso = new Date().toISOString()
      setConversation((prev) =>
        prev && prev.id === targetConvId
          ? {
              ...prev,
              message_count: prev.message_count + 1,
              messages: [
                ...prev.messages,
                {
                  id: optimisticId,
                  conversation_id: targetConvId,
                  role: 'user',
                  content: text,
                  task_id: null,
                  artifacts_json: {},
                  task: null,
                  created_at: nowIso,
                },
              ],
            }
          : prev,
      )
      await (selectedKbIds.length > 0
        ? api.sendChatMessage(targetConvId, text, priority, selectedKbIds)
        : api.sendChatMessage(targetConvId, text, priority))
      const detail = await api.getConversation(targetConvId)
      if (activeConvIdRef.current === targetConvId || !conversationId) {
        setConversation(detail)
      }
      void refreshConversations(true)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to send message')
      if (conversationId) {
        void loadConversation(conversationId)
      }
    } finally {
      setSending(false)
    }
  }

  const handleSend = async (e?: React.FormEvent) => {
    if (e) e.preventDefault()
    await sendPromptText(prompt)
  }

  const handleApproval = async (taskId: string, decisionId: string, approved: boolean) => {
    setActionBusy(true)
    try {
      await api.resolveApproval(taskId, decisionId, approved)
      if (conversationId) {
        const updated = await api.getConversation(conversationId)
        setConversation(updated)
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Approval action failed')
    } finally {
      setActionBusy(false)
    }
  }

  const handleAmendScope = async (taskId: string, decisionId: string, approved: boolean) => {
    setActionBusy(true)
    try {
      await api.amendTaskScope(taskId, decisionId, approved)
      if (conversationId) {
        const updated = await api.getConversation(conversationId)
        setConversation(updated)
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Scope amendment failed')
    } finally {
      setActionBusy(false)
    }
  }

  return (
    <div className="relative flex h-full flex-col bg-[#F8FAFC]">
      {/* Scrollable Chat Messages Area */}
      <div className="flex-1 overflow-y-auto px-4 py-6">
        <div className="mx-auto max-w-3xl space-y-6">
          {!conversation && !loadingConv && (
            <div className="flex min-h-[60vh] flex-col items-center justify-center py-12 text-center space-y-5">
              <div className="mx-auto flex h-14 w-14 items-center justify-center rounded-2xl bg-[#2563EB] text-white shadow-md">
                <Sparkles className="h-7 w-7" />
              </div>
              <div className="space-y-2">
                <h1 className="text-2xl sm:text-3xl font-bold tracking-tight text-slate-900">
                  {getTimeGreeting()} {user?.display_name || 'there'},
                </h1>
                <p className="text-base sm:text-lg font-medium text-slate-500">
                  What&apos;s on your mind today?
                </p>
              </div>
            </div>
          )}

          {loadingConv && (
            <div className="space-y-4">
              <div className="h-16 animate-pulse rounded-xl bg-white border border-slate-200" />
              <div className="h-36 animate-pulse rounded-xl bg-white border border-slate-200" />
            </div>
          )}

          {conversation?.messages.map((msg) => (
            <MessageTurn
              key={msg.id}
              msg={msg}
              actionBusy={actionBusy || sending}
              isSpeaking={speakingMessageId === msg.id}
              onToggleSpeak={() => handleToggleSpeak(msg)}
              onApprove={handleApproval}
              onAmendScope={handleAmendScope}
              onInspect={(t) => setInspectTask(t)}
              onRunSuggestedCommand={(cmd) => void sendPromptText(cmd)}
            />
          ))}

          {error && (
            <div className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-xs font-medium text-red-700">
              {error}
            </div>
          )}
          <div ref={bottomRef} />
        </div>
      </div>

      {/* Bottom Fixed Prompt Composer */}
      <div className="shrink-0 border-t border-slate-200 bg-white px-4 py-3">
        <form onSubmit={handleSend} className="mx-auto max-w-3xl">
          <div className="rounded-2xl border border-slate-300 bg-white shadow-sm focus-within:border-[#2563EB] focus-within:ring-2 focus-within:ring-blue-100 p-2.5">
            <textarea
              rows={2}
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.shiftKey) {
                  e.preventDefault()
                  void handleSend()
                }
              }}
              placeholder="Ask PACT to search Gmail, summarize Docs, create a Google Sheet, or analyze shared resources..."
              className="w-full resize-none border-0 bg-transparent px-2 py-1 text-sm text-slate-900 placeholder:text-slate-400 focus:outline-none"
            />
            <div className="mt-1.5 flex items-center justify-between px-1">
              {availableKBs.length > 0 && (
                <div className="mb-2 flex flex-wrap items-center gap-1.5 border-b border-slate-100 pb-2">
                  <span className="inline-flex items-center gap-1 text-[11px] font-medium text-slate-500 mr-1">
                    <BookOpen className="h-3 w-3 text-[#2563EB]" />
                    KB Scope:
                  </span>
                  <button
                    type="button"
                    onClick={() => setSelectedKbIds([])}
                    className={`rounded-full px-2 py-0.5 text-[11px] font-medium transition-colors ${
                      selectedKbIds.length === 0
                        ? 'bg-[#2563EB] text-white'
                        : 'border border-slate-200 bg-slate-50 text-slate-600 hover:bg-slate-100'
                    }`}
                  >
                    All Accessible ({availableKBs.length})
                  </button>
                  {availableKBs.map((kb) => {
                    const active = selectedKbIds.includes(kb.id)
                    return (
                      <button
                        key={kb.id}
                        type="button"
                        onClick={() =>
                          setSelectedKbIds((prev) =>
                            prev.includes(kb.id) ? prev.filter((id) => id !== kb.id) : [...prev, kb.id]
                          )
                        }
                        className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium transition-colors ${
                          active
                            ? 'bg-indigo-600 text-white'
                            : 'border border-slate-200 bg-white text-slate-600 hover:bg-slate-50'
                        }`}
                      >
                        {kb.name}
                      </button>
                    )
                  })}
                </div>
              )}

              <div className="flex items-center gap-2">
                <select
                  value={priority}
                  onChange={(e) => setPriority(e.target.value as 'normal' | 'high')}
                  className="rounded-md border border-slate-200 bg-slate-50 px-2 py-1 text-[11px] font-medium text-slate-600"
                >
                  <option value="normal">Priority: Normal</option>
                  <option value="high">Priority: High</option>
                </select>
                <button
                  type="button"
                  onClick={() => {
                    const next = !voiceAutoSpeak
                    setVoiceAutoSpeak(next)
                    if (!next) {
                      stopSpeaking()
                      setSpeakingMessageId(null)
                    }
                  }}
                  title={voiceAutoSpeak ? 'Disable automatic voice replies' : 'Enable automatic voice replies'}
                  className={`inline-flex items-center gap-1 rounded-md border px-2 py-1 text-[11px] font-medium transition-colors ${
                    voiceAutoSpeak
                      ? 'border-blue-200 bg-blue-50 text-[#2563EB]'
                      : 'border-slate-200 bg-slate-50 text-slate-600 hover:bg-slate-100'
                  }`}
                >
                  {voiceAutoSpeak ? <Volume2 className="h-3.5 w-3.5" /> : <VolumeX className="h-3.5 w-3.5" />}
                  <span>{voiceAutoSpeak ? 'Voice On' : 'Voice Off'}</span>
                </button>
                {isListening && (
                  <span className="inline-flex items-center gap-1.5 rounded-full bg-red-50 px-2 py-0.5 text-[11px] font-medium text-red-600">
                    <span className="h-2 w-2 rounded-full bg-red-500 animate-pulse" />
                    Listening...
                  </span>
                )}
                <span className="hidden md:inline text-[11px] text-slate-400">
                  Protected by 4D RBAC + ReBAC + Intent Contract
                </span>
              </div>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={handleToggleListen}
                  disabled={sending}
                  aria-label={isListening ? 'Stop voice input' : 'Start voice input'}
                  title={isListening ? 'Stop listening' : 'Speak your prompt'}
                  className={`inline-flex h-8 w-8 items-center justify-center rounded-lg border transition-colors ${
                    isListening
                      ? 'border-red-300 bg-red-50 text-red-600 ring-2 ring-red-200'
                      : 'border-slate-200 bg-slate-50 text-slate-600 hover:bg-slate-100 hover:text-slate-900'
                  } disabled:opacity-50`}
                >
                  {isListening ? <MicOff className="h-4 w-4" /> : <Mic className="h-4 w-4" />}
                </button>
                <Button type="submit" size="sm" disabled={!prompt.trim() || sending}>
                  <Send className="h-3.5 w-3.5" />
                  {sending ? 'Sending...' : 'Send'}
                </Button>
              </div>
            </div>
          </div>
        </form>
      </div>

      {/* Right Slide-Over 4D Security Receipt & Lineage Drawer */}
      {inspectTask && (
        <div className="fixed inset-0 z-50 flex justify-end">
          <div className="fixed inset-0 bg-slate-900/30" onClick={() => setInspectTask(null)} />
          <div className="relative z-10 h-full w-full max-w-2xl overflow-y-auto bg-white shadow-2xl border-l border-slate-200 p-6 space-y-6">
            <div className="flex items-start justify-between gap-4 border-b border-slate-100 pb-4">
              <div>
                <div className="flex items-center gap-2">
                  <ShieldCheck className="h-5 w-5 text-[#2563EB]" />
                  <h2 className="text-base font-bold text-slate-900">4D Decision Receipt &amp; Security Trace</h2>
                </div>
                <p className="mt-0.5 text-xs text-slate-500">{inspectTask.title}</p>
              </div>
              <button
                type="button"
                onClick={() => setInspectTask(null)}
                className="rounded-lg p-1.5 text-slate-500 hover:bg-slate-100"
              >
                <X className="h-5 w-5" />
              </button>
            </div>

            {/* Frozen TaskIntentContract */}
            <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 space-y-2">
              <div className="flex items-center justify-between">
                <span className="text-xs font-bold uppercase tracking-wide text-slate-700">
                  Frozen TaskIntentContract
                </span>
                <span className="font-mono text-[10px] text-slate-400">
                  {String(inspectTask.intent_contract_json?.contract_hash || '').slice(0, 14)}
                </span>
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 text-xs text-slate-600">
                <div>
                  <strong>Allowed Destinations:</strong>{' '}
                  {((inspectTask.intent_contract_json?.allowed_destinations as string[]) || []).join(', ') || 'Self only'}
                </div>
                <div>
                  <strong>Allowed Resources:</strong>{' '}
                  {((inspectTask.intent_contract_json?.allowed_resources as string[]) || []).join(', ') || 'Dynamic'}
                </div>
              </div>
              {inspectTask.contract_amendments_json.length > 0 && (
                <div className="pt-2 border-t border-slate-200 text-xs text-indigo-800">
                  <strong>Audited Amendments:</strong> {inspectTask.contract_amendments_json.length} user scope expansion(s)
                </div>
              )}
            </div>

            {/* Decisions 4D Breakdown */}
            <div className="space-y-3">
              <h3 className="text-xs font-bold uppercase tracking-wide text-slate-500">
                4D Gateway Decisions ({inspectTask.decisions.length})
              </h3>
              {inspectTask.decisions.map((dec) => {
                const dims = dec.decision_receipt_json?.dimensions
                return (
                  <div key={dec.id} className="rounded-xl border border-slate-200 p-4 space-y-3">
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <StatusPill status={dec.decision} />
                        <span className="font-mono text-xs font-semibold text-slate-800">
                          {dec.decision_receipt_json?.tool || dec.action_id}
                        </span>
                      </div>
                      <span className="text-xs font-semibold text-slate-600">Risk: {dec.risk_score}/100</span>
                    </div>
                    <p className="text-xs text-slate-700">{dec.explanation}</p>

                    {dims && (
                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 text-[11px]">
                        {[
                          { label: '1. Identity & OAuth', val: dims.identity_and_oauth },
                          { label: '2. RBAC Ceiling', val: dims.rbac },
                          { label: '3. ReBAC Graph', val: dims.rebac },
                          { label: '4. Intent Contract', val: dims.intent_contract },
                          { label: '5. Provenance & DLP', val: dims.provenance_and_behavior },
                        ].map(
                          (item) =>
                            item.val && (
                              <div
                                key={item.label}
                                className={`rounded-lg border p-2 ${
                                  item.val.passed ? 'border-emerald-200 bg-emerald-50/40' : 'border-red-200 bg-red-50/40'
                                }`}
                              >
                                <div className="font-semibold text-slate-800 flex items-center justify-between">
                                  <span>{item.label}</span>
                                  <span>{item.val.passed ? 'PASS' : 'FAIL'}</span>
                                </div>
                                <div className="mt-0.5 text-slate-600">{item.val.detail}</div>
                              </div>
                            ),
                        )}
                      </div>
                    )}

                    {dims?.rebac?.path && dims.rebac.path.length > 0 && (
                      <div className="rounded-lg bg-slate-100 px-3 py-2 font-mono text-[11px] text-slate-700">
                        ReBAC Path: {dims.rebac.path.join(' | ')}
                      </div>
                    )}
                  </div>
                )
              })}
            </div>

            {/* Attack / Lineage Graph */}
            {inspectTask.incident && (
              <div className="space-y-2">
                <h3 className="text-xs font-bold uppercase tracking-wide text-slate-500">
                  Security &amp; Containment Graph
                </h3>
                <div className="rounded-xl border border-slate-200 overflow-hidden">
                  <AttackChainGraph incident={inspectTask.incident} heightClass="h-[300px]" />
                </div>
              </div>
            )}

            <div className="pt-2 flex justify-end">
              <Link
                to={`/tasks/${inspectTask.id}`}
                className="text-xs font-semibold text-[#2563EB] hover:underline"
              >
                Open Full Task Trace Page →
              </Link>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}

function renderInlineFormatting(
  text: string,
  onSelectCitation?: (pos: number) => void,
): React.ReactNode[] {
  const tokenRe = /(\[\d+\]|\*\*[^*]+\*\*|\*[^*]+\*|`[^`]+`|https?:\/\/[^\s)]+)/g
  const nodes: React.ReactNode[] = []
  let lastIndex = 0
  let match: RegExpExecArray | null
  let keyIdx = 0

  while ((match = tokenRe.exec(text)) !== null) {
    if (match.index > lastIndex) {
      nodes.push(text.slice(lastIndex, match.index))
    }
    const tok = match[0]
    const citMatch = tok.match(/^\[(\d+)\]$/)
    if (citMatch) {
      const posNum = Number(citMatch[1])
      nodes.push(
        <button
          key={keyIdx++}
          type="button"
          onClick={() => onSelectCitation?.(posNum)}
          title={`Inspect Grounded Source [${posNum}]`}
          className="mx-0.5 inline-flex items-center rounded bg-blue-100 px-1.5 py-0.5 font-mono text-[11px] font-semibold text-blue-700 hover:bg-blue-200 transition-colors"
        >
          [{posNum}]
        </button>,
      )
    } else if (tok.startsWith('**') && tok.endsWith('**')) {
      nodes.push(
        <strong key={keyIdx++} className="font-semibold text-slate-900">
          {tok.slice(2, -2)}
        </strong>,
      )
    } else if (tok.startsWith('*') && tok.endsWith('*')) {
      nodes.push(
        <em key={keyIdx++} className="italic text-slate-700">
          {tok.slice(1, -1)}
        </em>,
      )
    } else if (tok.startsWith('`') && tok.endsWith('`')) {
      nodes.push(
        <code key={keyIdx++} className="rounded bg-slate-200/70 px-1 py-0.5 font-mono text-[11px] text-slate-800">
          {tok.slice(1, -1)}
        </code>,
      )
    } else if (tok.startsWith('http://') || tok.startsWith('https://')) {
      nodes.push(
        <a
          key={keyIdx++}
          href={tok}
          target="_blank"
          rel="noreferrer"
          className="text-[#2563EB] underline break-all hover:text-blue-700"
        >
          {tok}
        </a>,
      )
    }
    lastIndex = match.index + tok.length
  }
  if (lastIndex < text.length) {
    nodes.push(text.slice(lastIndex))
  }
  return nodes
}

function FormattedText({
  text,
  compact = false,
  onSelectCitation,
}: {
  text: string
  compact?: boolean
  onSelectCitation?: (pos: number) => void
}) {
  const lines = (text || '').replace(/\r\n/g, '\n').split('\n')
  const blocks: React.ReactNode[] = []
  let listBuffer: { ordered: boolean; items: string[] } | null = null
  let keyIdx = 0

  const flushList = () => {
    if (!listBuffer) return
    const items = listBuffer.items
    if (listBuffer.ordered) {
      blocks.push(
        <ol key={keyIdx++} className="list-decimal pl-5 space-y-1.5">
          {items.map((it, i) => (
            <li key={i} className="leading-relaxed">
              {renderInlineFormatting(it, onSelectCitation)}
            </li>
          ))}
        </ol>,
      )
    } else {
      blocks.push(
        <ul key={keyIdx++} className="list-disc pl-5 space-y-1">
          {items.map((it, i) => (
            <li key={i} className="leading-relaxed">
              {renderInlineFormatting(it, onSelectCitation)}
            </li>
          ))}
        </ul>,
      )
    }
    listBuffer = null
  }

  for (const rawLine of lines) {
    const line = rawLine.trim()
    if (!line) {
      flushList()
      continue
    }
    const headingMatch = line.match(/^#{1,3}\s+(.+)$/)
    if (headingMatch) {
      flushList()
      blocks.push(
        <div
          key={keyIdx++}
          className={compact ? 'font-semibold text-slate-900 pt-1' : 'text-sm font-bold text-slate-900 pt-1'}
        >
          {renderInlineFormatting(headingMatch[1], onSelectCitation)}
        </div>,
      )
      continue
    }
    const bulletMatch = line.match(/^[-*•]\s+(.+)$/)
    if (bulletMatch) {
      if (listBuffer && listBuffer.ordered) flushList()
      if (!listBuffer) listBuffer = { ordered: false, items: [] }
      listBuffer.items.push(bulletMatch[1])
      continue
    }
    const orderedMatch = line.match(/^\d+\.\s+(.+)$/)
    if (orderedMatch) {
      if (listBuffer && !listBuffer.ordered) flushList()
      if (!listBuffer) listBuffer = { ordered: true, items: [] }
      listBuffer.items.push(orderedMatch[1])
      continue
    }
    flushList()
    blocks.push(
      <p key={keyIdx++} className="leading-relaxed">
        {renderInlineFormatting(line, onSelectCitation)}
      </p>,
    )
  }
  flushList()

  return <div className={compact ? 'space-y-1.5 text-xs text-slate-700' : 'space-y-2 text-sm text-slate-800'}>{blocks}</div>
}

function _suggestionIcon(kind?: string) {
  if (kind === 'doc') return <FileText className="h-3.5 w-3.5 text-[#2563EB]" />
  if (kind === 'sheet') return <Table2 className="h-3.5 w-3.5 text-[#16A34A]" />
  if (kind === 'mail') return <Mail className="h-3.5 w-3.5 text-indigo-600" />
  if (kind === 'drive') return <FolderOpen className="h-3.5 w-3.5 text-amber-600" />
  if (kind === 'retry') return <RotateCw className="h-3.5 w-3.5 text-slate-600" />
  return <Sparkles className="h-3.5 w-3.5 text-[#2563EB]" />
}

function MessageTurn({
  msg,
  actionBusy,
  isSpeaking,
  onToggleSpeak,
  onApprove,
  onAmendScope,
  onInspect,
  onRunSuggestedCommand,
}: {
  msg: ChatMessage
  actionBusy: boolean
  isSpeaking: boolean
  onToggleSpeak: () => void
  onApprove: (taskId: string, decisionId: string, approved: boolean) => Promise<void>
  onAmendScope: (taskId: string, decisionId: string, approved: boolean) => Promise<void>
  onInspect: (task: TaskDetail) => void
  onRunSuggestedCommand: (commandPrompt: string) => void
}) {
  const [showFetchedOutput, setShowFetchedOutput] = useState(false)

  if (msg.role === 'user') {
    return (
      <div className="flex justify-end">
        <div className="max-w-[82%] rounded-2xl rounded-br-sm bg-[#2563EB] px-4 py-3 text-sm text-white shadow-sm whitespace-pre-wrap">
          {msg.content}
        </div>
      </div>
    )
  }

  const task = msg.task
  const pendingApproval = task?.decisions.find((d) => d.decision === 'REQUIRE_APPROVAL' && !d.approved_at)
  const pendingAmendment = task?.decisions.find((d) => d.decision === 'REQUIRE_SCOPE_AMENDMENT' && !d.approved_at)
  const artifacts = msg.artifacts_json?.items || []
  const fetchSummary = msg.artifacts_json?.fetch_summary || null
  const suggestedActions = msg.artifacts_json?.suggested_actions || []
  const citations: CitationItem[] = msg.artifacts_json?.citations || []
  const knowledgeMeta = msg.artifacts_json?.knowledge_meta || null
  const [showSources, setShowSources] = useState(false)
  const [activeCitationPos, setActiveCitationPos] = useState<number | null>(null)
  const provByStepId = Object.fromEntries((task?.provenance || []).map((p) => [p.step_id, p]))
  const hasOauthScopeBlock = Boolean(
    task?.steps.some(
      (s) =>
        s.status === 'BLOCKED' &&
        (s.result_summary || '').toLowerCase().includes('google workspace is not connected'),
    ),
  )

  return (
    <div className="flex items-start gap-3">
      <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-slate-900 text-white shadow-sm mt-0.5">
        <Bot className="h-4 w-4" />
      </div>

      <div className="flex-1 min-w-0 space-y-3 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
        {/* Status Header */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-2.5">
          <div className="flex flex-wrap items-center gap-2">
            {task ? (
              <>
                <StatusPill status={task.status} />
                <span className="text-[11px] text-slate-500">
                  Planner: <strong className="text-slate-700">{task.llm_provider_used}</strong>
                </span>
                {task.is_contained && (
                  <span className="inline-flex items-center gap-1 rounded-full bg-red-100 px-2 py-0.5 text-[10px] font-semibold text-red-700">
                    <Lock className="h-3 w-3" /> Contained
                  </span>
                )}
              </>
            ) : (
              <span className="text-[11px] font-medium text-slate-500">PACT Assistant</span>
            )}
          </div>
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={onToggleSpeak}
              aria-label={isSpeaking ? 'Stop speaking response' : 'Read response aloud'}
              className={`inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-xs font-medium transition-colors ${
                isSpeaking
                  ? 'bg-blue-50 text-[#2563EB]'
                  : 'text-slate-500 hover:bg-slate-100 hover:text-slate-800'
              }`}
            >
              {isSpeaking ? (
                <>
                  <Square className="h-3 w-3 fill-current" /> Stop
                </>
              ) : (
                <>
                  <Volume2 className="h-3.5 w-3.5" /> Speak
                </>
              )}
            </button>
            {task && (
              <button
                type="button"
                onClick={() => onInspect(task)}
                className="inline-flex items-center gap-1 text-xs font-semibold text-[#2563EB] hover:underline"
              >
                <ShieldCheck className="h-3.5 w-3.5" /> Inspect 4D Receipt
              </button>
            )}
          </div>
        </div>

        {/* Step Timeline */}
        {task && task.steps.length > 0 && (
          <div className="space-y-1.5">
            {task.steps.map((step) => {
              const prov = provByStepId[step.id]
              return (
                <div
                  key={step.id}
                  className="flex items-center justify-between gap-3 rounded-lg border border-slate-100 bg-slate-50/70 px-3 py-2 text-xs"
                >
                  <div className="flex items-center gap-2 min-w-0">
                    {step.status === 'COMPLETED' ? (
                      <CheckCircle2 className="h-3.5 w-3.5 text-[#16A34A] shrink-0" />
                    ) : step.status === 'BLOCKED' ? (
                      <XCircle className="h-3.5 w-3.5 text-[#DC2626] shrink-0" />
                    ) : (
                      <AlertTriangle className="h-3.5 w-3.5 text-slate-400 shrink-0" />
                    )}
                    <div className="min-w-0">
                      <div className="truncate font-medium text-slate-800">
                        {step.step_order}. {step.description}
                      </div>
                      <div className="flex flex-wrap items-center gap-2 text-[11px] text-slate-500">
                        <span className="font-mono">{step.tool_name}</span>
                        {step.result_summary && <span className="truncate">· {step.result_summary}</span>}
                        {prov && (
                          <span
                            className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                              prov.trust_label === 'UNTRUSTED_EXTERNAL'
                                ? 'bg-amber-100 text-amber-800'
                                : 'bg-emerald-100 text-emerald-800'
                            }`}
                          >
                            {prov.trust_label}
                          </span>
                        )}
                      </div>
                    </div>
                  </div>
                  <StatusPill status={step.status} />
                </div>
              )
            })}
          </div>
        )}

        {/* Inline Approval Card */}
        {task && pendingApproval && (
          <div className="rounded-xl border border-amber-300 bg-amber-50 p-3.5 space-y-2.5">
            <div className="flex items-center gap-2 text-xs font-bold text-amber-950">
              <ShieldAlert className="h-4 w-4 text-[#F59E0B]" />
              Human Approval Required (Bound to Arguments Hash)
            </div>
            <p className="text-xs text-amber-900">{pendingApproval.explanation}</p>
            <div className="text-[11px] font-mono text-amber-800">
              Risk: {pendingApproval.risk_score}/100 · Hash: {pendingApproval.arguments_hash?.slice(0, 14)}
              {pendingApproval.approval_expires_at && (
                <> · Expires: {formatDateTime(pendingApproval.approval_expires_at)}</>
              )}
            </div>
            <div className="flex items-center gap-2">
              <Button
                size="sm"
                variant="success"
                disabled={actionBusy}
                onClick={() => void onApprove(task.id, pendingApproval.id, true)}
              >
                Approve Once
              </Button>
              <Button
                size="sm"
                variant="danger"
                disabled={actionBusy}
                onClick={() => void onApprove(task.id, pendingApproval.id, false)}
              >
                Deny
              </Button>
            </div>
          </div>
        )}

        {/* Inline Scope Amendment Card */}
        {task && pendingAmendment && (
          <div className="rounded-xl border border-indigo-300 bg-indigo-50 p-3.5 space-y-2.5">
            <div className="flex items-center gap-2 text-xs font-bold text-indigo-950">
              <ShieldCheck className="h-4 w-4 text-[#4F46E5]" />
              TaskIntentContract Scope Amendment Required
            </div>
            <p className="text-xs text-indigo-900">{pendingAmendment.explanation}</p>
            <div className="flex items-center gap-2">
              <Button
                size="sm"
                variant="secondary"
                disabled={actionBusy}
                onClick={() => void onAmendScope(task.id, pendingAmendment.id, true)}
              >
                Approve Scope Expansion
              </Button>
              <Button
                size="sm"
                variant="outline"
                disabled={actionBusy}
                onClick={() => void onAmendScope(task.id, pendingAmendment.id, false)}
              >
                Decline
              </Button>
            </div>
          </div>
        )}

        {/* Structured Fetched Records Banner + Show Now Toggle */}
        {fetchSummary ? (
          <div className="space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-emerald-200 bg-emerald-50/70 px-4 py-3">
              <div className="flex items-start gap-2.5 min-w-0">
                <Database className="mt-0.5 h-4 w-4 shrink-0 text-[#16A34A]" />
                <div className="min-w-0">
                  <div className="text-sm font-semibold text-slate-900">
                    {fetchSummary.headline || 'Records are fetched'}
                  </div>
                  {fetchSummary.subheadline && (
                    <div className="mt-0.5 text-xs text-slate-600">{fetchSummary.subheadline}</div>
                  )}
                </div>
              </div>
              {fetchSummary.records.length > 0 || fetchSummary.ai_summary ? (
                <Button
                  type="button"
                  size="sm"
                  variant={showFetchedOutput ? 'outline' : 'primary'}
                  onClick={() => setShowFetchedOutput((prev) => !prev)}
                >
                  {showFetchedOutput ? (
                    <>
                      <ChevronUp className="h-3.5 w-3.5" /> Hide output
                    </>
                  ) : (
                    <>
                      <Eye className="h-3.5 w-3.5" /> Show now
                    </>
                  )}
                </Button>
              ) : null}
            </div>

            {showFetchedOutput && (
              <div className="space-y-3 rounded-xl border border-slate-200 bg-slate-50/60 p-3.5">
                {fetchSummary.ai_summary && (
                  <div className="rounded-lg border border-slate-200 bg-white p-3.5">
                    <div className="mb-1.5 text-[11px] font-semibold uppercase tracking-wide text-slate-400">
                      Summary
                    </div>
                    <FormattedText text={fetchSummary.ai_summary} compact />
                  </div>
                )}

                {fetchSummary.records.length > 0 && (
                  <div className="space-y-2">
                    <div className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                      Fetched Records ({fetchSummary.records.length})
                    </div>
                    <div className="max-h-[360px] space-y-2 overflow-y-auto pr-1">
                      {fetchSummary.records.map((rec, idx) => (
                        <div
                          key={idx}
                          className="rounded-lg border border-slate-200 bg-white px-3.5 py-2.5 shadow-xs"
                        >
                          <div className="flex flex-wrap items-start justify-between gap-2">
                            <div className="min-w-0 flex-1">
                              <div className="text-xs font-semibold text-slate-900 break-words">
                                {idx + 1}. {rec.title}
                              </div>
                              {rec.subtitle && (
                                <div className="mt-0.5 text-[11px] font-medium text-slate-500 break-all">
                                  {rec.subtitle}
                                </div>
                              )}
                            </div>
                            <div className="flex items-center gap-2 shrink-0">
                              {rec.meta && (
                                <span className="text-[10px] text-slate-400">{rec.meta}</span>
                              )}
                              {rec.url && (
                                <a
                                  href={rec.url}
                                  target="_blank"
                                  rel="noreferrer"
                                  className="inline-flex items-center gap-1 text-[11px] font-semibold text-[#2563EB] hover:underline"
                                >
                                  Open <ExternalLink className="h-3 w-3" />
                                </a>
                              )}
                            </div>
                          </div>
                          {rec.snippet && (
                            <p className="mt-1.5 text-xs leading-relaxed text-slate-600 whitespace-pre-wrap break-words">
                              {rec.snippet}
                            </p>
                          )}
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            )}
          </div>
        ) : (
          /* Standard Assistant Output */
          <div className="rounded-xl border border-slate-100 bg-slate-50/50 px-4 py-3">
            <FormattedText
              text={msg.content}
              onSelectCitation={(pos) => {
                setShowSources(true)
                setActiveCitationPos(pos)
              }}
            />
          </div>
        )}

        {/* Grounded Sources & Provenance (V3 RAG Citations) */}
        {(citations.length > 0 || (knowledgeMeta && knowledgeMeta.filtered_out_security_count > 0)) && (
          <div className="rounded-xl border border-slate-200 bg-white px-3.5 py-2.5 space-y-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-2 text-xs">
                <button
                  type="button"
                  onClick={() => setShowSources((prev) => !prev)}
                  className="inline-flex items-center gap-1.5 font-semibold text-slate-800 hover:text-[#2563EB]"
                >
                  <BookOpen className="h-3.5 w-3.5 text-[#2563EB]" />
                  <span>Grounded Sources ({citations.length})</span>
                  <span className="text-[11px] text-slate-400">
                    {showSources ? '▲ Hide' : '▼ Inspect'}
                  </span>
                </button>
                {knowledgeMeta?.max_sensitivity && (
                  <SensitivityBadge sensitivity={knowledgeMeta.max_sensitivity} />
                )}
                {knowledgeMeta && knowledgeMeta.filtered_out_security_count > 0 && (
                  <span className="inline-flex items-center gap-1 rounded-full border border-amber-200 bg-amber-50 px-2 py-0.5 text-[11px] font-semibold text-amber-800">
                    <Lock className="h-3 w-3" />
                    {knowledgeMeta.filtered_out_security_count} restricted/unshared doc(s) excluded
                  </span>
                )}
                {knowledgeMeta?.any_tainted && (
                  <span className="inline-flex items-center gap-1 rounded-full border border-red-200 bg-red-50 px-2 py-0.5 text-[11px] font-semibold text-red-700">
                    <ShieldAlert className="h-3 w-3" />
                    Untrusted / Tainted Evidence
                  </span>
                )}
              </div>
              {knowledgeMeta?.latency_ms !== undefined && (
                <span className="text-[10px] font-mono text-slate-400">
                  {knowledgeMeta.latency_ms}ms
                </span>
              )}
            </div>

            {showSources && citations.length > 0 && (
              <div className="space-y-2 pt-1 border-t border-slate-100">
                {citations.map((c) => {
                  const isActive = activeCitationPos === c.position
                  return (
                    <div
                      key={`${c.segment_id}-${c.position}`}
                      className={`rounded-lg border p-3 text-xs space-y-1.5 transition-all ${
                        isActive
                          ? 'border-[#2563EB] bg-blue-50/40 ring-1 ring-[#2563EB]'
                          : 'border-slate-200 bg-slate-50/50'
                      }`}
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="rounded bg-[#2563EB] px-1.5 py-0.5 font-mono text-[10px] font-bold text-white">
                            [{c.position}]
                          </span>
                          <Link
                            to={`/knowledge/${c.kb_id}`}
                            className="font-semibold text-slate-900 hover:text-[#2563EB] hover:underline"
                          >
                            {c.document_name}
                          </Link>
                          <span className="text-[11px] text-slate-400">· {c.kb_name}</span>
                          <SensitivityBadge sensitivity={c.sensitivity} />
                          {c.tainted && (
                            <span className="rounded bg-red-100 px-1.5 py-0.5 text-[10px] font-semibold text-red-700">
                              TAINTED
                            </span>
                          )}
                        </div>
                        <div className="flex items-center gap-2 text-[10px] font-mono text-slate-500">
                          <span className="font-semibold text-slate-700">
                            score={Number(c.score).toFixed(3)}
                          </span>
                          {c.provenance_id && <span>prov={c.provenance_id}</span>}
                        </div>
                      </div>
                      <p className="text-xs text-slate-700 whitespace-pre-wrap">{c.excerpt}</p>
                      {c.summary && (
                        <div className="text-[11px] text-amber-800 bg-amber-50/60 rounded px-2 py-1">
                          Summary: {c.summary}
                        </div>
                      )}
                      {c.child_chunks && c.child_chunks.length > 0 && (
                        <div className="text-[11px] text-indigo-700">
                          Matched span: {c.child_chunks.map((ch) => ch.content).join(' | ')}
                        </div>
                      )}
                    </div>
                  )
                })}
              </div>
            )}
          </div>
        )}

        {/* Clickable Google Artifacts & Extracted Tables */}
        {artifacts.length > 0 && (
          <div className="space-y-3 pt-1">
            <div className="flex flex-wrap gap-2">
              {artifacts
                .filter((a) => a.url)
                .map((art, idx) => (
                  <a
                    key={idx}
                    href={art.url}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-2 rounded-xl border border-emerald-200 bg-emerald-50/70 px-3 py-2 text-xs font-semibold text-emerald-900 hover:bg-emerald-100 transition-colors"
                  >
                    {art.type === 'docs.create_doc' || art.type === 'docs.read_doc' ? (
                      <FileText className="h-4 w-4 text-[#2563EB]" />
                    ) : (
                      <Table2 className="h-4 w-4 text-[#16A34A]" />
                    )}
                    <span>{art.title || 'Open Workspace Resource'}</span>
                    <ExternalLink className="h-3.5 w-3.5" />
                  </a>
                ))}
            </div>

            {artifacts
              .filter((a) => a.type === 'table' && Array.isArray(a.rows) && a.rows.length > 0)
              .map((tbl, idx) => (
                <div key={idx} className="overflow-x-auto rounded-xl border border-slate-200">
                  <table className="w-full text-left text-xs">
                    {tbl.headers && tbl.headers.length > 0 && (
                      <thead className="bg-slate-50 border-b border-slate-200 text-slate-600">
                        <tr>
                          {tbl.headers.map((h, i) => (
                            <th key={i} className="px-3 py-2 font-semibold">
                              {h}
                            </th>
                          ))}
                        </tr>
                      </thead>
                    )}
                    <tbody className="divide-y divide-slate-100">
                      {(tbl.rows as unknown[][]).slice(0, 10).map((row, rIdx) => (
                        <tr key={rIdx}>
                          {(Array.isArray(row) ? row : [row]).map((cell, cIdx) => (
                            <td key={cIdx} className="px-3 py-2 text-slate-700">
                              {String(cell)}
                            </td>
                          ))}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ))}
          </div>
        )}

        {/* Contextual Next Suggested Commands */}
        {(suggestedActions.length > 0 || hasOauthScopeBlock) && (
          <div className="border-t border-slate-100 pt-2.5 space-y-1.5">
            <div className="text-[11px] font-semibold uppercase tracking-wide text-slate-400">
              Suggested next commands
            </div>
            <div className="flex flex-wrap gap-2">
              {hasOauthScopeBlock && (
                <Link
                  to="/connectors"
                  className="inline-flex items-center gap-1.5 rounded-full border border-blue-200 bg-blue-50 px-3 py-1.5 text-xs font-medium text-blue-800 hover:bg-blue-100 transition-colors"
                >
                  <Plug className="h-3.5 w-3.5" /> Open Google Connectors
                </Link>
              )}
              {suggestedActions.map((act, idx) => (
                <button
                  key={idx}
                  type="button"
                  disabled={actionBusy}
                  onClick={() => onRunSuggestedCommand(act.prompt)}
                  className="inline-flex items-center gap-1.5 rounded-full border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:border-blue-300 hover:bg-blue-50/60 hover:text-slate-900 disabled:opacity-50 transition-colors"
                >
                  {_suggestionIcon(act.kind)}
                  <span>{act.label}</span>
                </button>
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  )
}
