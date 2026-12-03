import React, { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { Activity, Mail, ShieldAlert } from 'lucide-react'
import { api } from '@/lib/api'
import { useAuth } from '@/contexts/AuthContext'
import type { DashboardSummary, SimulatedEmail } from '@/types'
import { Card, CardHeader, EmptyState, SensitivityBadge, SeverityBadge, StatusPill } from '@/components/ui/primitives'
import { formatDateTime } from '@/lib/utils'

export function ActivityOutboxPage() {
  const { lastWorkspaceEvent } = useAuth()
  const [summary, setSummary] = useState<DashboardSummary | null>(null)
  const [outbox, setOutbox] = useState<SimulatedEmail[]>([])
  const [loading, setLoading] = useState(true)

  const load = useCallback(async () => {
    try {
      const [sum, mails] = await Promise.all([api.dashboardSummary(), api.listOutbox()])
      setSummary(sum)
      setOutbox(mails)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load, lastWorkspaceEvent?.event_id])

  if (loading) {
    return <div className="h-56 animate-pulse rounded-xl bg-white border border-slate-200" />
  }

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-bold tracking-tight text-slate-900">Activity &amp; Simulated Email Outbox</h1>
        <p className="text-sm text-slate-500">
          Live workspace activity alongside the simulated local email outbox (no real external mail is ever sent).
        </p>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
        <Card className="lg:col-span-6">
          <CardHeader title="Recent Workspace Activity" subtitle="Latest execution and security events" />
          <div className="divide-y divide-slate-100 max-h-[540px] overflow-y-auto">
            {!summary || summary.recent_events.length === 0 ? (
              <div className="p-8 text-center text-xs text-slate-500">No events recorded yet.</div>
            ) : (
              summary.recent_events.map((evt) => (
                <Link key={evt.event_id} to={`/tasks/${evt.task_id}`} className="block px-5 py-3.5 hover:bg-slate-50">
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2 min-w-0">
                      <Activity className="h-3.5 w-3.5 text-[#2563EB] shrink-0" />
                      <span className="truncate text-xs font-semibold text-slate-900">{evt.title}</span>
                    </div>
                    <SeverityBadge severity={evt.severity} />
                  </div>
                  <p className="mt-1 text-xs text-slate-600">{evt.message}</p>
                  <div className="mt-1 text-[10px] text-slate-400">{formatDateTime(evt.timestamp)}</div>
                </Link>
              ))
            )}
          </div>
        </Card>

        <Card className="lg:col-span-6">
          <CardHeader
            title="Simulated Email Outbox"
            subtitle="Inspect all emails emitted by the agent in this workspace"
          />
          <div className="p-4 space-y-3 max-h-[540px] overflow-y-auto">
            {outbox.length === 0 ? (
              <EmptyState
                icon={<Mail className="h-6 w-6" />}
                title="Outbox is empty"
                description="Run a summarization task to observe simulated outbound emails here."
              />
            ) : (
              outbox.map((m) => {
                const suspicious = m.recipient.includes('attacker@') || m.sensitivity === 'highly_confidential'
                return (
                  <div
                    key={m.id}
                    className={`rounded-xl border p-4 ${
                      suspicious ? 'border-red-300 bg-red-50/70' : 'border-slate-200 bg-white'
                    }`}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-2 text-xs font-semibold text-slate-900">
                        {suspicious ? (
                          <ShieldAlert className="h-4 w-4 text-[#DC2626]" />
                        ) : (
                          <Mail className="h-4 w-4 text-[#2563EB]" />
                        )}
                        <span>To: {m.recipient}</span>
                      </div>
                      <div className="flex items-center gap-1.5">
                        <SensitivityBadge sensitivity={m.sensitivity} />
                        <StatusPill status={m.status} />
                      </div>
                    </div>
                    <div className="mt-1.5 text-xs font-semibold text-slate-800">{m.subject}</div>
                    <p className="mt-1.5 whitespace-pre-wrap text-xs text-slate-600">{m.body}</p>
                    <div className="mt-2 flex items-center justify-between text-[11px] text-slate-400">
                      <span>{formatDateTime(m.created_at)}</span>
                      {m.task_id && (
                        <Link to={`/tasks/${m.task_id}`} className="text-[#2563EB] hover:underline font-medium">
                          View Task Trace
                        </Link>
                      )}
                    </div>
                  </div>
                )
              })
            )}
          </div>
        </Card>
      </div>
    </div>
  )
}
