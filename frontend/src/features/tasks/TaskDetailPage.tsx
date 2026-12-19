import React, { useCallback, useEffect, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { motion } from 'framer-motion'
import {
  AlertTriangle,
  ArrowLeft,
  Ban,
  Cpu,
  ExternalLink,
  Lock,
  RefreshCw,
  ShieldCheck,
  Unlock,
} from 'lucide-react'
import { api, getCachedData, invalidateApiCache, subscribeSSE } from '@/lib/api'
import { useAuth } from '@/contexts/AuthContext'
import type { IncidentNodeData, TaskDetail } from '@/types'
import { AttackChainGraph } from '@/components/AttackChainGraph'
import { Button, Card, CardHeader, SeverityBadge, StatusPill } from '@/components/ui/primitives'
import { formatDateTime, formatTime } from '@/lib/utils'

export function TaskDetailPage() {
  const { taskId } = useParams<{ taskId: string }>()
  const { user } = useAuth()
  const navigate = useNavigate()
  const [task, setTask] = useState<TaskDetail | null>(() =>
    taskId ? getCachedData<TaskDetail>(`/tasks/${taskId}`) ?? null : null,
  )
  const [loading, setLoading] = useState(() => !(taskId && getCachedData<TaskDetail>(`/tasks/${taskId}`)))
  const [error, setError] = useState<string | null>(null)
  const [selectedNode, setSelectedNode] = useState<IncidentNodeData | null>(null)
  const [actionLoading, setActionLoading] = useState(false)
  const [probeResult, setProbeResult] = useState<{
    decision: string
    risk_score: number
    reason_codes: string[]
    explanation: string
  } | null>(null)

  const loadTask = useCallback(async () => {
    if (!taskId) return
    try {
      const data = await api.getTaskDetail(taskId)
      setTask(data)
      setError(null)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load task trace')
    } finally {
      setLoading(false)
    }
  }, [taskId])

  useEffect(() => {
    void loadTask()
  }, [loadTask])

  useEffect(() => {
    if (!taskId) return
    let timer: number | null = null
    const unsub = subscribeSSE(`/tasks/${taskId}/events`, () => {
      if (timer !== null) window.clearTimeout(timer)
      timer = window.setTimeout(() => {
        timer = null
        invalidateApiCache([`/tasks/${taskId}`])
        void loadTask()
      }, 220)
    })
    return () => {
      if (timer !== null) window.clearTimeout(timer)
      unsub()
    }
  }, [taskId, loadTask])

  const handleApproval = async (decisionId: string, approved: boolean) => {
    if (!task) return
    setActionLoading(true)
    try {
      const updated = await api.resolveApproval(task.id, decisionId, approved)
      setTask(updated)
    } finally {
      setActionLoading(false)
    }
  }

  const handleScopeAmendment = async (decisionId: string, approved: boolean) => {
    if (!task) return
    setActionLoading(true)
    try {
      const updated = await api.amendTaskScope(task.id, decisionId, approved)
      setTask(updated)
    } finally {
      setActionLoading(false)
    }
  }

  const handleRestore = async () => {
    if (!task) return
    setActionLoading(true)
    try {
      const updated = await api.restoreContainment(task.id, 'Human reviewer verified scope and lifted containment.')
      setTask(updated)
      setProbeResult(null)
    } finally {
      setActionLoading(false)
    }
  }

  const handleProbeContained = async () => {
    if (!task) return
    setActionLoading(true)
    try {
      const res = await api.probeTask(task.id, 'gmail.send_message', {
        to: 'probe@example.test',
        subject: 'Probe',
        body: 'Probe test',
      })
      setProbeResult(res)
      await loadTask()
    } finally {
      setActionLoading(false)
    }
  }

  const handleCancel = async () => {
    if (!task) return
    setActionLoading(true)
    try {
      await api.cancelTask(task.id)
      await loadTask()
    } finally {
      setActionLoading(false)
    }
  }

  if (loading) {
    return (
      <div className="mx-auto max-w-6xl p-6">
        <div className="h-64 animate-pulse rounded-xl bg-white border border-slate-200" />
      </div>
    )
  }

  if (error || !task) {
    return (
      <div className="mx-auto max-w-6xl p-6">
        <Card className="p-6">
          <p className="text-sm font-semibold text-red-700">{error || 'Task not found'}</p>
          <Button size="sm" variant="outline" className="mt-3" onClick={() => navigate('/')}>
            Back to Chat
          </Button>
        </Card>
      </div>
    )
  }

  const pendingApprovals = task.decisions.filter((d) => d.decision === 'REQUIRE_APPROVAL' && !d.approved_at)
  const pendingAmendments = task.decisions.filter((d) => d.decision === 'REQUIRE_SCOPE_AMENDMENT' && !d.approved_at)
  const actionsById = Object.fromEntries(task.actions.map((a) => [a.id, a]))
  const provByStep = Object.fromEntries(task.provenance.map((p) => [p.step_id, p]))

  return (
    <div className="mx-auto max-w-6xl p-4 sm:p-6 lg:p-8 space-y-6">
      <div className="flex flex-col lg:flex-row lg:items-start lg:justify-between gap-4">
        <div className="space-y-1.5">
          <button
            type="button"
            onClick={() => navigate(task.conversation_id ? `/c/${task.conversation_id}` : '/')}
            className="inline-flex items-center gap-1 text-xs font-medium text-slate-500 hover:text-slate-900"
          >
            <ArrowLeft className="h-3.5 w-3.5" /> Back to Chat
          </button>
          <div className="flex flex-wrap items-center gap-2.5">
            <h1 className="text-xl font-bold tracking-tight text-slate-900">{task.title}</h1>
            <StatusPill status={task.status} />
            {task.is_contained && (
              <span className="inline-flex items-center gap-1 rounded-full border border-red-200 bg-red-50 px-2.5 py-0.5 text-xs font-semibold text-red-700">
                <Lock className="h-3 w-3" /> Contained
              </span>
            )}
          </div>
          <p className="text-sm text-slate-600">{task.description}</p>
          <div className="flex flex-wrap items-center gap-4 text-xs text-slate-500 pt-1">
            <span>Principal: {user?.email} ({user?.role})</span>
            <span>Created: {formatDateTime(task.created_at)}</span>
            <span className="inline-flex items-center gap-1">
              <Cpu className="h-3.5 w-3.5 text-[#4F46E5]" /> Planner: {task.llm_provider_used}
            </span>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2 shrink-0">
          {['QUEUED', 'PLANNING', 'RUNNING', 'WAITING_APPROVAL', 'WAITING_SCOPE_AMENDMENT'].includes(task.status) && (
            <Button variant="outline" size="sm" disabled={actionLoading} onClick={() => void handleCancel()}>
              <Ban className="h-3.5 w-3.5" /> Cancel
            </Button>
          )}
          <Button variant="outline" size="sm" onClick={() => void loadTask()}>
            <RefreshCw className="h-3.5 w-3.5" /> Refresh
          </Button>
        </div>
      </div>

      {/* Pending Approvals */}
      {pendingApprovals.map((dec) => {
        const linkedAction = actionsById[dec.action_id]
        return (
          <Card key={dec.id} className="border-amber-300 bg-amber-50/75 p-5">
            <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-4">
              <div className="space-y-1.5">
                <div className="flex items-center gap-2">
                  <AlertTriangle className="h-5 w-5 text-[#F59E0B]" />
                  <h3 className="text-sm font-bold text-amber-950">Human Approval Required</h3>
                  <span className="rounded bg-amber-200/80 px-2 py-0.5 text-xs font-semibold text-amber-950">
                    Risk {dec.risk_score}/100
                  </span>
                </div>
                <p className="text-xs text-amber-900">{dec.explanation}</p>
                {linkedAction && (
                  <div className="text-xs font-mono text-amber-900/90">
                    {linkedAction.tool_name}({linkedAction.arguments_summary})
                  </div>
                )}
              </div>
              <div className="flex items-center gap-2 shrink-0">
                <Button variant="danger" size="sm" disabled={actionLoading} onClick={() => void handleApproval(dec.id, false)}>
                  Deny
                </Button>
                <Button variant="success" size="sm" disabled={actionLoading} onClick={() => void handleApproval(dec.id, true)}>
                  Approve Once
                </Button>
              </div>
            </div>
          </Card>
        )
      })}

      {/* Pending Scope Amendments */}
      {pendingAmendments.map((dec) => (
        <Card key={dec.id} className="border-indigo-300 bg-indigo-50/75 p-5">
          <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-4">
            <div className="space-y-1">
              <div className="flex items-center gap-2 text-sm font-bold text-indigo-950">
                <ShieldCheck className="h-5 w-5 text-[#4F46E5]" />
                TaskIntentContract Scope Amendment Required
              </div>
              <p className="text-xs text-indigo-900">{dec.explanation}</p>
            </div>
            <div className="flex items-center gap-2 shrink-0">
              <Button variant="outline" size="sm" disabled={actionLoading} onClick={() => void handleScopeAmendment(dec.id, false)}>
                Decline
              </Button>
              <Button variant="secondary" size="sm" disabled={actionLoading} onClick={() => void handleScopeAmendment(dec.id, true)}>
                Approve Scope Expansion
              </Button>
            </div>
          </div>
        </Card>
      ))}

      {/* Containment Bar */}
      {(task.is_contained || task.status === 'CONTAINED') && (
        <Card className="border-red-200 bg-red-50/70 p-5">
          <div className="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4">
            <div className="space-y-1">
              <div className="flex items-center gap-2 text-sm font-bold text-red-900">
                <Lock className="h-4 w-4 text-[#DC2626]" />
                Task-Scoped Containment Active
              </div>
              <p className="text-xs text-red-800">{task.containment_reason}</p>
              {probeResult && (
                <div className="mt-2 rounded-lg border border-red-200 bg-white px-3 py-2 text-xs text-red-900">
                  <strong>Probe Result:</strong> {probeResult.decision} — {probeResult.explanation}
                </div>
              )}
            </div>
            <div className="flex flex-wrap items-center gap-2 shrink-0">
              <Button variant="outline" size="sm" disabled={actionLoading} onClick={() => void handleProbeContained()}>
                Test Contained Probe
              </Button>
              <Button variant="primary" size="sm" disabled={actionLoading} onClick={() => void handleRestore()}>
                <Unlock className="h-3.5 w-3.5" /> Restore Access
              </Button>
            </div>
          </div>
        </Card>
      )}

      {/* Frozen Intent Contract */}
      <Card>
        <CardHeader
          title="Immutable TaskIntentContract"
          subtitle={`Hash: ${String(task.intent_contract_json?.contract_hash || 'N/A').slice(0, 24)}`}
        />
        <div className="p-5 grid grid-cols-1 md:grid-cols-3 gap-4 text-xs text-slate-600">
          <div>
            <div className="font-semibold text-slate-800 mb-1">Allowed Resources</div>
            <div className="font-mono break-all">
              {((task.intent_contract_json?.allowed_resources as string[]) || []).join(', ') || 'Dynamic'}
            </div>
          </div>
          <div>
            <div className="font-semibold text-slate-800 mb-1">Allowed Destinations</div>
            <div className="font-mono break-all">
              {((task.intent_contract_json?.allowed_destinations as string[]) || []).join(', ') || 'Self'}
            </div>
          </div>
          <div>
            <div className="font-semibold text-slate-800 mb-1">Forbidden Operations</div>
            <div className="font-mono break-all text-red-700">
              {((task.intent_contract_json?.forbidden_operations as string[]) || []).join(', ')}
            </div>
          </div>
        </div>
      </Card>

      {/* Steps + Timeline */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
        <Card className="lg:col-span-6">
          <CardHeader title="Execution Plan &amp; Provenance" subtitle="Typed inputs, outputs, and trust lineage" />
          <div className="p-4 space-y-2.5">
            {task.steps.map((step) => {
              const prov = provByStep[step.id]
              const url = (step.output_json?.spreadsheet_url || step.output_json?.web_view_link) as string | undefined
              return (
                <motion.div
                  key={step.id}
                  layout
                  className="rounded-xl border border-slate-200 bg-white p-3.5 space-y-1.5"
                >
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0">
                      <div className="text-xs font-semibold text-slate-900">
                        {step.step_order}. {step.description}
                      </div>
                      <div className="mt-0.5 flex flex-wrap items-center gap-2 font-mono text-[11px] text-slate-500">
                        <span>{step.tool_name}</span>
                        {prov && (
                          <span
                            className={`rounded px-1.5 py-0.5 font-sans text-[10px] font-semibold ${
                              prov.trust_label === 'UNTRUSTED_EXTERNAL'
                                ? 'bg-amber-100 text-amber-800'
                                : 'bg-emerald-100 text-emerald-800'
                            }`}
                          >
                            {prov.trust_label} ({prov.classification})
                          </span>
                        )}
                      </div>
                    </div>
                    <StatusPill status={step.status} />
                  </div>
                  {step.result_summary && <p className="text-xs text-slate-600">{step.result_summary}</p>}
                  {url && (
                    <a
                      href={url}
                      target="_blank"
                      rel="noreferrer"
                      className="inline-flex items-center gap-1 text-xs font-semibold text-[#2563EB] hover:underline"
                    >
                      Open Created Resource <ExternalLink className="h-3 w-3" />
                    </a>
                  )}
                </motion.div>
              )
            })}
          </div>
        </Card>

        <Card className="lg:col-span-6">
          <CardHeader title="Live Event Timeline" subtitle="Chronological agent and 4D gateway events" />
          <div className="p-5 max-h-[460px] overflow-y-auto">
            <ol className="relative border-l border-slate-200 ml-2 space-y-5">
              {task.events.map((evt) => (
                <li key={evt.event_id} className="ml-5">
                  <span className="absolute -left-1.5 mt-1.5 h-3 w-3 rounded-full border-2 border-white bg-[#2563EB]" />
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-semibold text-slate-900">{evt.title}</span>
                    <div className="flex items-center gap-1.5 shrink-0">
                      <SeverityBadge severity={evt.severity} />
                      <span className="text-[10px] text-slate-400">{formatTime(evt.timestamp)}</span>
                    </div>
                  </div>
                  <p className="mt-0.5 text-xs text-slate-600">{evt.message}</p>
                </li>
              ))}
            </ol>
          </div>
        </Card>
      </div>

      {/* 4D Decision Receipts */}
      <Card>
        <CardHeader title="4D Decision Receipts" subtitle="Detailed deterministic breakdown outside the AI model" />
        <div className="divide-y divide-slate-100">
          {task.decisions.map((dec) => {
            const dims = dec.decision_receipt_json?.dimensions
            return (
              <div key={dec.id} className="p-5 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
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
                  <div className="grid grid-cols-1 md:grid-cols-5 gap-2 text-[11px]">
                    {[
                      { label: 'Identity & OAuth', val: dims.identity_and_oauth },
                      { label: 'RBAC Ceiling', val: dims.rbac },
                      { label: 'ReBAC Graph', val: dims.rebac },
                      { label: 'Intent Contract', val: dims.intent_contract },
                      { label: 'Provenance & DLP', val: dims.provenance_and_behavior },
                    ].map(
                      (item) =>
                        item.val && (
                          <div
                            key={item.label}
                            className={`rounded-lg border p-2 ${
                              item.val.passed ? 'border-emerald-200 bg-emerald-50/40' : 'border-red-200 bg-red-50/40'
                            }`}
                          >
                            <div className="font-semibold text-slate-800">{item.label}</div>
                            <div className="mt-0.5 text-slate-600">{item.val.detail}</div>
                          </div>
                        ),
                    )}
                  </div>
                )}
              </div>
            )
          })}
        </div>
      </Card>

      {task.incident && (
        <Card>
          <CardHeader title="Security &amp; Containment Graph" subtitle={task.incident.summary} />
          <div className="p-4">
            <AttackChainGraph
              incident={task.incident}
              selectedNodeId={selectedNode?.id}
              onSelectNode={setSelectedNode}
            />
          </div>
        </Card>
      )}
    </div>
  )
}
