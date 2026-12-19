import React, { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { Download, ScrollText, Search } from 'lucide-react'
import { api, getCachedData } from '@/lib/api'
import type { AuditLog } from '@/types'
import { Button, Card, CardHeader, EmptyState, StatusPill } from '@/components/ui/primitives'
import { formatDateTime } from '@/lib/utils'

export function AuditLogsPage() {
  const [logs, setLogs] = useState<AuditLog[]>(() => getCachedData<AuditLog[]>('/audit') ?? [])
  const [search, setSearch] = useState('')
  const [debouncedSearch, setDebouncedSearch] = useState('')
  const [decisionFilter, setDecisionFilter] = useState('')
  const [eventTypeFilter, setEventTypeFilter] = useState('')
  const [selected, setSelected] = useState<AuditLog | null>(null)
  const [loading, setLoading] = useState(() => !getCachedData<AuditLog[]>('/audit'))

  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedSearch(search), 250)
    return () => window.clearTimeout(timer)
  }, [search])

  const load = useCallback(async () => {
    try {
      const data = await api.listAuditLogs({
        decision: decisionFilter || undefined,
        event_type: eventTypeFilter || undefined,
        search: debouncedSearch || undefined,
      })
      setLogs(data)
    } finally {
      setLoading(false)
    }
  }, [decisionFilter, eventTypeFilter, debouncedSearch])

  useEffect(() => {
    void load()
  }, [load])

  const exportFile = async (format: 'json' | 'csv') => {
    const blob = await api.downloadAuditExport(format)
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `pact-audit-logs.${format}`
    a.click()
    URL.revokeObjectURL(url)
  }

  return (
    <div className="mx-auto max-w-6xl p-4 sm:p-6 lg:p-8 space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <h1 className="text-xl font-bold tracking-tight text-slate-900">Audit Logs</h1>
          <p className="text-sm text-slate-500">
            Durable, append-only security and authorization audit history with context inspection.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Button size="sm" variant="outline" onClick={() => void exportFile('csv')}>
            <Download className="h-3.5 w-3.5" /> Export CSV
          </Button>
          <Button size="sm" variant="outline" onClick={() => void exportFile('json')}>
            <Download className="h-3.5 w-3.5" /> Export JSON
          </Button>
        </div>
      </div>

      {/* Filters */}
      <Card className="p-4">
        <div className="flex flex-col sm:flex-row gap-3">
          <div className="relative flex-1">
            <Search className="absolute left-3 top-2.5 h-4 w-4 text-slate-400" />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search resource, reason code, or summary..."
              className="w-full rounded-lg border border-slate-200 pl-9 pr-3 py-2 text-xs focus:border-[#2563EB] focus:outline-none"
            />
          </div>
          <select
            value={eventTypeFilter}
            onChange={(e) => setEventTypeFilter(e.target.value)}
            className="rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs"
          >
            <option value="">All Event Types</option>
            <option value="KNOWLEDGE_SECURITY_ESCALATION">KB Security Escalations</option>
            <option value="KNOWLEDGE_BASE_CREATED">KB Created</option>
            <option value="CONTAINMENT_TRIGGERED">Containment Triggered</option>
            <option value="ACCESS_SHARE_ACCEPTED">ReBAC Share Accepted</option>
            <option value="ACCESS_SHARE_REVOKED">ReBAC Share Revoked</option>
          </select>
          <select
            value={decisionFilter}
            onChange={(e) => setDecisionFilter(e.target.value)}
            className="rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs"
          >
            <option value="">All Decisions</option>
            <option value="DENY">DENY</option>
            <option value="REQUIRE_APPROVAL">REQUIRE_APPROVAL</option>
            <option value="ALLOW">ALLOW</option>
          </select>
        </div>
      </Card>

      {loading ? (
        <div className="h-56 animate-pulse rounded-xl bg-white border border-slate-200" />
      ) : logs.length === 0 ? (
        <EmptyState
          icon={<ScrollText className="h-6 w-6" />}
          title="No audit events found"
          description="Protected gateway decisions, human approvals, and containment actions appear here."
        />
      ) : (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
          <Card className={selected ? 'lg:col-span-8 overflow-hidden' : 'lg:col-span-12 overflow-hidden'}>
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-slate-200 bg-slate-50 font-semibold uppercase tracking-wide text-slate-500">
                  <tr>
                    <th className="px-4 py-3">Timestamp</th>
                    <th className="px-4 py-3">Event</th>
                    <th className="px-4 py-3">Resource</th>
                    <th className="px-4 py-3">Decision</th>
                    <th className="px-4 py-3">Risk</th>
                    <th className="px-4 py-3">Summary</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {logs.map((row) => (
                    <tr
                      key={row.id}
                      onClick={() => setSelected(row)}
                      className={`cursor-pointer hover:bg-slate-50 ${selected?.id === row.id ? 'bg-blue-50/60' : ''}`}
                    >
                      <td className="px-4 py-3 whitespace-nowrap text-slate-500">{formatDateTime(row.created_at)}</td>
                      <td className="px-4 py-3 font-mono font-semibold text-slate-800">{row.event_type}</td>
                      <td className="px-4 py-3 font-mono text-slate-700">
                        {row.resource_type}:{row.resource_id}
                      </td>
                      <td className="px-4 py-3">
                        <StatusPill status={row.decision} />
                      </td>
                      <td className="px-4 py-3 font-bold text-slate-700">{row.risk_score}</td>
                      <td className="px-4 py-3 text-slate-600 max-w-xs truncate">{row.summary}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>

          {selected && (
            <Card className="lg:col-span-4 h-fit">
              <CardHeader
                title="Audit Context Inspector"
                subtitle={selected.id}
                action={
                  <button
                    type="button"
                    onClick={() => setSelected(null)}
                    className="text-xs text-slate-500 hover:text-slate-900"
                  >
                    Close
                  </button>
                }
              />
              <div className="p-4 space-y-3 text-xs">
                <div>
                  <span className="font-semibold text-slate-700">Actor:</span> {selected.actor}
                </div>
                <div>
                  <span className="font-semibold text-slate-700">Reason Codes:</span>{' '}
                  {selected.reason_codes.join(', ') || 'None'}
                </div>
                <div>
                  <span className="font-semibold text-slate-700">Summary:</span>
                  <p className="mt-1 text-slate-600">{selected.summary}</p>
                </div>
                {selected.task_id && (
                  <Link
                    to={`/tasks/${selected.task_id}`}
                    className="inline-block font-semibold text-[#2563EB] hover:underline"
                  >
                    Open Related Task →
                  </Link>
                )}
                <pre className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-[11px] overflow-x-auto">
                  {JSON.stringify(selected.context_json, null, 2)}
                </pre>
              </div>
            </Card>
          )}
        </div>
      )}
    </div>
  )
}
