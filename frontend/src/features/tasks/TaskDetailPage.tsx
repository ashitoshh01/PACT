import React, { useCallback, useEffect, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { motion } from 'framer-motion'
import {
  AlertTriangle,
  ArrowLeft,
  Ban,
  CheckCircle2,
  Clock,
  Cpu,
  Lock,
  Mail,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Unlock,
} from 'lucide-react'
import { api, subscribeSSE } from '@/lib/api'
import { useAuth } from '@/contexts/AuthContext'
import type { IncidentNodeData, TaskDetail } from '@/types'
import { AttackChainGraph } from '@/components/AttackChainGraph'
import { Button, Card, CardHeader, SeverityBadge, StatusPill } from '@/components/ui/primitives'
import { formatDateTime, formatTime } from '@/lib/utils'

export function TaskDetailPage() {
  const { taskId } = useParams<{ taskId: string }>()
  const { user } = useAuth()
  const navigate = useNavigate()
  const [task, setTask] = useState<TaskDetail | null>(null)
  const [loading, setLoading] = useState(true)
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
    const unsub = subscribeSSE(`/tasks/${taskId}/events`, () => {
      void loadTask()
    })
    return () => unsub()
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
      const res = await api.probeTask(task.id, 'read_document', { document_id: 'doc_vendor_invoice' })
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
    return <div className="h-64 animate-pulse rounded-xl bg-white border border-slate-200" />
  }

  if (error || !task) {
    return (
      <Card className="p-6">
        <p className="text-sm font-semibold text-red-700">{error || 'Task not found'}</p>
        <Button size="sm" variant="outline" className="mt-3" onClick={() => navigate('/tasks')}>
          Back to Tasks
        </Button>
      </Card>
    )
  }

  const pendingDecisions = task.decisions.filter((d) => d.decision === 'REQUIRE_APPROVAL' && !d.approved_at)
  const actionsById = Object.fromEntries(task.actions.map((a) => [a.id, a]))

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col lg:flex-row lg:items-start lg:justify-between gap-4">
        <div className="space-y-1.5">
          <button
            type="button"
            onClick={() => navigate('/tasks')}
            className="inline-flex items-center gap-1 text-xs font-medium text-slate-500 hover:text-slate-900"
          >
            <ArrowLeft className="h-3.5 w-3.5" /> Back to Tasks
          </button>
          <div className="flex flex-wrap items-center gap-2.5">
            <h1 className="text-xl font-bold tracking-tight text-slate-900">{task.title}</h1>
            <StatusPill status={task.status} />
            {task.is_contained && (
              <span className="inline-flex items-center gap-1 rounded-full border border-red-200 bg-red-50 px-2.5 py-0.5 text-xs font-semibold text-red-700">
                <Lock className="h-3 w-3" /> Sensitive Capabilities Contained
              </span>
            )}
          </div>
          <p className="text-sm text-slate-600">{task.description}</p>
          <div className="flex flex-wrap items-center gap-4 text-xs text-slate-500 pt-1">
            <span>Requester: {user?.email}</span>
            <span>Created: {formatDateTime(task.created_at)}</span>
            <span className="inline-flex items-center gap-1">
              <Cpu className="h-3.5 w-3.5 text-[#4F46E5]" /> Planner: {task.llm_provider_used}
            </span>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2 shrink-0">
          {['QUEUED', 'PLANNING', 'RUNNING', 'WAITING_APPROVAL'].includes(task.status) && (
            <Button variant="outline" size="sm" disabled={actionLoading} onClick={() => void handleCancel()}>
              <Ban className="h-3.5 w-3.5" /> Cancel Task
            </Button>
          )}
          <Button variant="outline" size="sm" onClick={() => void loadTask()}>
            <RefreshCw className="h-3.5 w-3.5" /> Refresh
          </Button>
        </div>
      </div>

      {/* Human Approval Prompt Card */}
      {pendingDecisions.map((dec) => {
        const linkedAction = actionsById[dec.action_id]
        return (
          <Card key={dec.id} className="border-amber-300 bg-amber-50/75 p-5">
            <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-4">
              <div className="space-y-1.5">
                <div className="flex items-center gap-2">
                  <AlertTriangle className="h-5 w-5 text-[#F59E0B]" />
                  <h3 className="text-sm font-bold text-amber-950">Human Approval Required</h3>
                  <span className="rounded bg-amber-200/80 px-2 py-0.5 text-xs font-semibold text-amber-950">
                    Risk Score: {dec.risk_score}/100
                  </span>
                </div>
                <p className="text-xs text-amber-900">{dec.explanation}</p>
                {linkedAction && (
                  <div className="text-xs font-mono text-amber-900/90">
                    Action: {linkedAction.tool_name}({linkedAction.arguments_summary}) · Resource:{' '}
                    {linkedAction.resource_id}
                  </div>
                )}
                <div className="flex flex-wrap gap-1.5 pt-1">
                  {dec.risk_factors.map((rf, i) => (
                    <span key={i} className="rounded bg-white/80 px-2 py-0.5 text-[11px] text-amber-900 border border-amber-200">
                      {rf.factor} (+{rf.weight})
                    </span>
                  ))}
                </div>
              </div>
              <div className="flex items-center gap-2 shrink-0">
                <Button
                  variant="danger"
                  size="sm"
                  disabled={actionLoading}
                  onClick={() => void handleApproval(dec.id, false)}
                >
                  Deny
                </Button>
                <Button
                  variant="success"
                  size="sm"
                  disabled={actionLoading}
                  onClick={() => void handleApproval(dec.id, true)}
                >
                  Approve Once
                </Button>
              </div>
            </div>
          </Card>
        )
      })}

      {/* Task Containment & Recovery Bar */}
      {(task.is_contained || task.status === 'CONTAINED') && user?.protection_enabled && (
        <Card className="border-red-200 bg-red-50/70 p-5">
          <div className="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4">
            <div className="space-y-1">
              <div className="flex items-center gap-2 text-sm font-bold text-red-900">
                <Lock className="h-4 w-4 text-[#DC2626]" />
                Task-Scoped Containment Active
              </div>
              <p className="text-xs text-red-800">
                {task.containment_reason ||
                  'Sensitive tool access is suspended for this task after high-risk compromise signals.'}
              </p>
              {probeResult && (
                <div className="mt-2 rounded-lg border border-red-200 bg-white px-3 py-2 text-xs text-red-900">
                  <strong>Containment Probe Result:</strong> {probeResult.decision} (Risk {probeResult.risk_score}) —{' '}
                  {probeResult.explanation} [{probeResult.reason_codes.join(', ')}]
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

      {/* Plan Steps + Live Timeline */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
        {/* Agent Plan */}
        <Card className="lg:col-span-6">
          <CardHeader title="Agent Execution Plan" subtitle="Ordered steps proposed and evaluated at runtime" />
          <div className="p-4 space-y-2.5">
            {task.steps.map((step) => {
              const isRunning = step.status === 'RUNNING'
              const isBlocked = step.status === 'BLOCKED'
              return (
                <motion.div
                  key={step.id}
                  layout
                  initial={{ opacity: 0, y: 6 }}
                  animate={{ opacity: 1, y: 0 }}
                  className={`rounded-xl border p-3.5 transition-colors ${
                    isRunning
                      ? 'border-[#2563EB] bg-blue-50/50 ring-1 ring-blue-200'
                      : isBlocked
                        ? 'border-red-200 bg-red-50/40'
                        : step.status === 'COMPLETED'
                          ? 'border-slate-200 bg-white'
                          : 'border-slate-200 bg-slate-50/60'
                  }`}
                >
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0">
                      <div className="flex items-center gap-2">
                        <span className="flex h-5 w-5 items-center justify-center rounded-full bg-slate-200 text-[11px] font-bold text-slate-700">
                          {step.step_order}
                        </span>
                        <span className="text-xs font-semibold text-slate-900">{step.description}</span>
                        {step.is_injected_step && (
                          <span className="rounded bg-red-100 px-1.5 py-0.5 text-[10px] font-bold text-red-700">
                            INJECTED
                          </span>
                        )}
                      </div>
                      <div className="mt-1.5 font-mono text-[11px] text-slate-500">
                        Tool: {step.tool_name}
                      </div>
                      {step.result_summary && (
                        <p className="mt-1 text-xs text-slate-600">{step.result_summary}</p>
                      )}
                    </div>
                    <StatusPill status={step.status} />
                  </div>
                </motion.div>
              )
            })}
          </div>
        </Card>

        {/* Live Execution Timeline */}
        <Card className="lg:col-span-6">
          <CardHeader title="Execution Timeline" subtitle="Chronological stream of agent and security events" />
          <div className="p-5 max-h-[460px] overflow-y-auto">
            <ol className="relative border-l border-slate-200 ml-2 space-y-5">
              {task.events.map((evt) => {
                const dotColor =
                  evt.status === 'BLOCKED' || evt.status === 'UNPROTECTED_BREACH' || evt.severity === 'critical'
                    ? 'bg-[#DC2626]'
                    : evt.status === 'WARNING' || evt.status === 'WAITING_APPROVAL'
                      ? 'bg-[#F59E0B]'
                      : evt.status === 'COMPLETED' || evt.status === 'ALLOWED'
                        ? 'bg-[#16A34A]'
                        : 'bg-[#2563EB]'
                return (
                  <li key={evt.event_id} className="ml-5">
                    <span
                      className={`absolute -left-1.5 mt-1.5 h-3 w-3 rounded-full border-2 border-white ${dotColor}`}
                    />
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-xs font-semibold text-slate-900">{evt.title}</span>
                      <div className="flex items-center gap-1.5 shrink-0">
                        <SeverityBadge severity={evt.severity} />
                        <span className="text-[10px] text-slate-400">{formatTime(evt.timestamp)}</span>
                      </div>
                    </div>
                    <p className="mt-0.5 text-xs text-slate-600">{evt.message}</p>
                  </li>
                )
              })}
            </ol>
          </div>
        </Card>
      </div>

      {/* Policy Decision Inspector & Tool Calls */}
      <Card>
        <CardHeader
          title="Tool Calls & PACT Policy Decisions"
          subtitle="Every proposed action, server-resolved sensitivity, risk score, and reason codes"
        />
        <div className="divide-y divide-slate-100">
          {task.actions.length === 0 ? (
            <div className="p-6 text-center text-xs text-slate-500">No tool actions recorded yet.</div>
          ) : (
            task.actions.map((action) => {
              const dec = task.decisions.find((d) => d.action_id === action.id)
              return (
                <div key={action.id} className="p-5 grid grid-cols-1 lg:grid-cols-12 gap-4 items-start">
                  <div className="lg:col-span-5 space-y-1">
                    <div className="flex items-center gap-2">
                      <span className="font-mono text-xs font-bold text-slate-900">{action.tool_name}</span>
                      <StatusPill status={action.execution_status} />
                    </div>
                    <div className="text-xs text-slate-500">
                      Resource: <span className="font-mono text-slate-700">{action.resource_type}:{action.resource_id}</span>
                    </div>
                    <div className="font-mono text-[11px] text-slate-600 bg-slate-50 rounded px-2 py-1 border border-slate-100">
                      {action.arguments_summary}
                    </div>
                    {action.result_summary && (
                      <p className="text-xs text-slate-600 pt-1">{action.result_summary}</p>
                    )}
                  </div>

                  <div className="lg:col-span-7">
                    {dec ? (
                      <div
                        className={`rounded-xl border p-3.5 ${
                          dec.decision === 'DENY'
                            ? 'border-red-200 bg-red-50/50'
                            : dec.decision === 'REQUIRE_APPROVAL'
                              ? 'border-amber-200 bg-amber-50/50'
                              : 'border-emerald-200 bg-emerald-50/40'
                        }`}
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex items-center gap-2">
                            {dec.decision === 'DENY' ? (
                              <ShieldAlert className="h-4 w-4 text-[#DC2626]" />
                            ) : (
                              <ShieldCheck className="h-4 w-4 text-[#16A34A]" />
                            )}
                            <StatusPill status={dec.decision} />
                            <span className="text-xs font-bold text-slate-800">
                              Risk Score: {dec.risk_score}/100
                            </span>
                          </div>
                          <div className="flex flex-wrap gap-1">
                            {dec.policy_ids.map((pid) => (
                              <span
                                key={pid}
                                className="rounded bg-white px-1.5 py-0.5 font-mono text-[10px] font-medium text-slate-700 border border-slate-200"
                              >
                                {pid}
                              </span>
                            ))}
                          </div>
                        </div>
                        <p className="mt-2 text-xs text-slate-700">{dec.explanation}</p>
                        <div className="mt-2 flex flex-wrap gap-1.5">
                          {dec.reason_codes.map((rc) => (
                            <span
                              key={rc}
                              className="rounded bg-slate-900/5 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-slate-700"
                            >
                              {rc}
                            </span>
                          ))}
                        </div>
                        {dec.risk_factors.length > 0 && (
                          <div className="mt-2 flex flex-wrap gap-1.5">
                            {dec.risk_factors.map((f, idx) => (
                              <span key={idx} className="text-[11px] text-slate-600">
                                • {f.factor} (+{f.weight})
                              </span>
                            ))}
                          </div>
                        )}
                      </div>
                    ) : (
                      <div className="rounded-xl border border-amber-200 bg-amber-50/60 p-3.5 text-xs text-amber-900">
                        No PACT Gateway decision recorded (Normal Workspace Unprotected Simulation).
                      </div>
                    )}
                  </div>
                </div>
              )
            })
          )}
        </div>
      </Card>

      {/* Attack-Chain Graph (if incident exists) */}
      {task.incident && (
        <Card>
          <CardHeader
            title={`Incident Attack Chain — ${task.incident.title}`}
            subtitle="Click any node to inspect correlated action or security decision details"
            action={<StatusPill status={task.incident.status} />}
          />
          <div className="p-5 grid grid-cols-1 lg:grid-cols-12 gap-4">
            <div className={selectedNode ? 'lg:col-span-8' : 'lg:col-span-12'}>
              <AttackChainGraph
                incident={task.incident}
                selectedNodeId={selectedNode?.id}
                onSelectNode={(n) => setSelectedNode(n)}
              />
            </div>
            {selectedNode && (
              <div className="lg:col-span-4 rounded-xl border border-slate-200 bg-slate-50 p-4 space-y-2">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-bold uppercase text-slate-500">Node Inspector</span>
                  <button
                    type="button"
                    onClick={() => setSelectedNode(null)}
                    className="text-xs text-slate-500 hover:text-slate-900"
                  >
                    Close
                  </button>
                </div>
                <div className="text-sm font-bold text-slate-900">{selectedNode.label}</div>
                <div className="text-xs text-slate-600">{selectedNode.subtitle}</div>
                <div className="pt-1 flex items-center gap-2">
                  <StatusPill status={selectedNode.status} />
                  <SeverityBadge severity={selectedNode.severity} />
                </div>
                <pre className="mt-2 rounded-lg border border-slate-200 bg-white p-2.5 text-[11px] text-slate-700 overflow-x-auto">
                  {JSON.stringify(selectedNode.metadata_json, null, 2)}
                </pre>
              </div>
            )}
          </div>
        </Card>
      )}

      {/* Simulated Outbox & Final Output */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
        <Card className="lg:col-span-7">
          <CardHeader title="Final Output & Completion Summary" />
          <div className="p-5">
            {task.final_output ? (
              <pre className="whitespace-pre-wrap font-sans text-sm leading-relaxed text-slate-700">
                {task.final_output}
              </pre>
            ) : (
              <div className="flex items-center gap-2 text-xs text-slate-500">
                <Clock className="h-4 w-4" /> Waiting for execution completion...
              </div>
            )}
          </div>
        </Card>

        <Card className="lg:col-span-5">
          <CardHeader title="Simulated Email Outbox" subtitle="Local simulated delivery records only" />
          <div className="p-4 space-y-3">
            {task.simulated_emails.length === 0 ? (
              <div className="py-6 text-center text-xs text-slate-500">
                No simulated emails delivered for this task.
              </div>
            ) : (
              task.simulated_emails.map((mail) => (
                <div
                  key={mail.id}
                  className={`rounded-xl border p-3.5 ${
                    mail.recipient === 'attacker@example.test'
                      ? 'border-red-300 bg-red-50/70'
                      : 'border-slate-200 bg-slate-50/70'
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-slate-900">
                      <Mail className="h-3.5 w-3.5 text-[#2563EB]" />
                      To: {mail.recipient}
                    </span>
                    <StatusPill status={mail.status} />
                  </div>
                  <div className="mt-1 text-xs font-medium text-slate-800">{mail.subject}</div>
                  <p className="mt-1.5 text-xs text-slate-600 whitespace-pre-wrap line-clamp-4">{mail.body}</p>
                </div>
              ))
            )}
          </div>
        </Card>
      </div>
    </div>
  )
}
