import React, { useCallback, useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { ArrowRight, ListChecks, Plus } from 'lucide-react'
import { api } from '@/lib/api'
import { useAuth } from '@/contexts/AuthContext'
import type { TaskSummary } from '@/types'
import { Button, Card, EmptyState, StatusPill } from '@/components/ui/primitives'
import { formatDateTime } from '@/lib/utils'

const FILTERS = ['ALL', 'RUNNING', 'WAITING_APPROVAL', 'CONTAINED', 'COMPLETED', 'PARTIALLY_COMPLETED']

export function TasksListPage() {
  const { lastWorkspaceEvent } = useAuth()
  const navigate = useNavigate()
  const [tasks, setTasks] = useState<TaskSummary[]>([])
  const [filter, setFilter] = useState('ALL')
  const [loading, setLoading] = useState(true)

  const load = useCallback(async () => {
    try {
      const data = await api.listTasks(filter === 'ALL' ? undefined : filter)
      setTasks(data)
    } finally {
      setLoading(false)
    }
  }, [filter])

  useEffect(() => {
    void load()
  }, [load, lastWorkspaceEvent?.event_id])

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <h1 className="text-xl font-bold tracking-tight text-slate-900">Tasks</h1>
          <p className="text-sm text-slate-500">
            Select any task to inspect its plan, ordered execution timeline, policy decisions, and incident graph.
          </p>
        </div>
        <Button onClick={() => navigate('/workspace')}>
          <Plus className="h-4 w-4" /> New Agent Task
        </Button>
      </div>

      <div className="flex flex-wrap gap-2">
        {FILTERS.map((f) => (
          <button
            key={f}
            type="button"
            onClick={() => setFilter(f)}
            className={`rounded-full px-3 py-1 text-xs font-medium transition-colors ${
              filter === f
                ? 'bg-[#2563EB] text-white'
                : 'border border-slate-200 bg-white text-slate-600 hover:bg-slate-50'
            }`}
          >
            {f.replace(/_/g, ' ')}
          </button>
        ))}
      </div>

      {loading ? (
        <div className="h-40 animate-pulse rounded-xl bg-white border border-slate-200" />
      ) : tasks.length === 0 ? (
        <EmptyState
          icon={<ListChecks className="h-6 w-6" />}
          title="No tasks match this filter"
          description="Create a new task in the Agent Workspace or switch status filter."
          action={<Button onClick={() => navigate('/workspace')}>Go to Agent Workspace</Button>}
        />
      ) : (
        <Card className="overflow-hidden">
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="border-b border-slate-200 bg-slate-50 text-xs font-semibold uppercase tracking-wide text-slate-500">
                <tr>
                  <th className="px-5 py-3">Task</th>
                  <th className="px-4 py-3">Scenario</th>
                  <th className="px-4 py-3">Priority</th>
                  <th className="px-4 py-3">Steps</th>
                  <th className="px-4 py-3">Status</th>
                  <th className="px-4 py-3">Created</th>
                  <th className="px-5 py-3 text-right">Trace</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {tasks.map((t) => (
                  <tr key={t.id} className="hover:bg-slate-50 transition-colors">
                    <td className="px-5 py-3.5">
                      <div className="font-medium text-slate-900">{t.title}</div>
                      <div className="text-xs text-slate-500 line-clamp-1">{t.description}</div>
                    </td>
                    <td className="px-4 py-3.5 text-xs text-slate-600">{t.scenario_type.replace(/_/g, ' ')}</td>
                    <td className="px-4 py-3.5 text-xs font-semibold uppercase text-slate-700">{t.priority}</td>
                    <td className="px-4 py-3.5 text-xs text-slate-600">
                      {t.completed_steps}/{t.step_count}
                      {t.blocked_steps > 0 && (
                        <span className="ml-1.5 font-semibold text-[#DC2626]">({t.blocked_steps} blocked)</span>
                      )}
                    </td>
                    <td className="px-4 py-3.5">
                      <div className="flex items-center gap-1.5">
                        <StatusPill status={t.status} />
                        {t.is_contained && (
                          <span className="rounded bg-red-100 px-1.5 py-0.5 text-[10px] font-semibold text-red-700">
                            CONTAINED
                          </span>
                        )}
                      </div>
                    </td>
                    <td className="px-4 py-3.5 text-xs text-slate-500">{formatDateTime(t.created_at)}</td>
                    <td className="px-5 py-3.5 text-right">
                      <Link
                        to={`/tasks/${t.id}`}
                        className="inline-flex items-center gap-1 text-xs font-semibold text-[#2563EB] hover:underline"
                      >
                        Details <ArrowRight className="h-3.5 w-3.5" />
                      </Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}
    </div>
  )
}
