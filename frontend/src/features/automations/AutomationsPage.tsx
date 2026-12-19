import React, { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { Clock, Play, Plus, Power, Trash2 } from 'lucide-react'
import { api, getCachedData } from '@/lib/api'
import { Button, Card, CardHeader, EmptyState, StatusPill } from '@/components/ui/primitives'
import { formatDateTime } from '@/lib/utils'
import type { AutomationItem } from '@/types'

export function AutomationsPage() {
  const [items, setItems] = useState<AutomationItem[]>(() => getCachedData<AutomationItem[]>('/automations') ?? [])
  const [loading, setLoading] = useState(() => !getCachedData<AutomationItem[]>('/automations'))
  const [creating, setCreating] = useState(false)
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [promptTemplate, setPromptTemplate] = useState('')
  const [triggerType, setTriggerType] = useState<'manual' | 'cron'>('manual')
  const [cronExpression, setCronExpression] = useState('0 9 * * 1-5')
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  const load = useCallback(async () => {
    try {
      const list = await api.listAutomations()
      setItems(list)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load automations')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault()
    setError(null)
    setNotice(null)
    try {
      await api.createAutomation({
        name: name.trim(),
        description: description.trim(),
        prompt_template: promptTemplate.trim(),
        trigger_type: triggerType,
        cron_expression: triggerType === 'cron' ? cronExpression.trim() : null,
        enabled: true,
      })
      setCreating(false)
      setName('')
      setDescription('')
      setPromptTemplate('')
      setNotice('Automation saved.')
      await load()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to create automation')
    }
  }

  const handleRunNow = async (auto: AutomationItem) => {
    setError(null)
    try {
      const res = await api.runAutomationNow(auto.id)
      setNotice(`Launched automation '${auto.name}' (Task ${res.task_id}).`)
      await load()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to launch automation')
    }
  }

  const handleToggle = async (auto: AutomationItem) => {
    const nextEnabled = !auto.enabled
    setItems((prev) => prev.map((it) => (it.id === auto.id ? { ...it, enabled: nextEnabled } : it)))
    try {
      await api.updateAutomation(auto.id, { enabled: nextEnabled })
    } finally {
      await load()
    }
  }

  const handleDelete = async (id: string) => {
    setItems((prev) => prev.filter((it) => it.id !== id))
    try {
      await api.deleteAutomation(id)
    } finally {
      await load()
    }
  }

  if (loading) {
    return <div className="mx-auto max-w-5xl p-6"><div className="h-56 animate-pulse rounded-xl bg-white border border-slate-200" /></div>
  }

  return (
    <div className="mx-auto max-w-5xl p-4 sm:p-6 lg:p-8 space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h1 className="text-xl font-bold tracking-tight text-slate-900">Automations Studio</h1>
          <p className="text-sm text-slate-500">
            Reusable manual and cron-scheduled workflows executed strictly through your frozen TaskIntentContract and PactGateway.
          </p>
        </div>
        <Button onClick={() => setCreating((p) => !p)}>
          <Plus className="h-4 w-4" /> New Automation
        </Button>
      </div>

      {notice && (
        <div className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-xs font-medium text-emerald-800">
          {notice}
        </div>
      )}
      {error && (
        <div className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-xs font-medium text-red-700">
          {error}
        </div>
      )}

      {creating && (
        <Card className="p-5">
          <form onSubmit={handleCreate} className="space-y-4">
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
              <div>
                <label className="block text-xs font-medium text-slate-700 mb-1">Automation Name</label>
                <input
                  required
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="Daily Inbox Digest"
                  className="w-full rounded-lg border border-slate-200 px-3 py-2 text-xs"
                />
              </div>
              <div className="grid grid-cols-2 gap-2">
                <div>
                  <label className="block text-xs font-medium text-slate-700 mb-1">Trigger</label>
                  <select
                    value={triggerType}
                    onChange={(e) => setTriggerType(e.target.value as 'manual' | 'cron')}
                    className="w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs"
                  >
                    <option value="manual">Manual</option>
                    <option value="cron">Cron Schedule</option>
                  </select>
                </div>
                {triggerType === 'cron' && (
                  <div>
                    <label className="block text-xs font-medium text-slate-700 mb-1">Cron (UTC)</label>
                    <input
                      value={cronExpression}
                      onChange={(e) => setCronExpression(e.target.value)}
                      placeholder="0 9 * * 1-5"
                      className="w-full rounded-lg border border-slate-200 px-3 py-2 font-mono text-xs"
                    />
                  </div>
                )}
              </div>
            </div>

            <div>
              <label className="block text-xs font-medium text-slate-700 mb-1">Description</label>
              <input
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                placeholder="Optional summary of what this automation does"
                className="w-full rounded-lg border border-slate-200 px-3 py-2 text-xs"
              />
            </div>

            <div>
              <label className="block text-xs font-medium text-slate-700 mb-1">Agent Instruction / Workflow Prompt</label>
              <textarea
                required
                rows={3}
                value={promptTemplate}
                onChange={(e) => setPromptTemplate(e.target.value)}
                placeholder="Write the exact instruction the PACT agent should run..."
                className="w-full rounded-lg border border-slate-200 px-3 py-2 text-xs"
              />
            </div>

            <div className="flex justify-end gap-2">
              <Button type="button" variant="outline" size="sm" onClick={() => setCreating(false)}>
                Cancel
              </Button>
              <Button type="submit" size="sm">Save Automation</Button>
            </div>
          </form>
        </Card>
      )}

      {items.length === 0 ? (
        <EmptyState
          icon={<Clock className="h-6 w-6" />}
          title="No automations configured yet"
          description="Create your first manual or cron-scheduled PACT workflow using the button above."
        />
      ) : (
        <div className="space-y-4">
          {items.map((auto) => (
            <Card key={auto.id} className="p-5 space-y-3">
              <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                <div>
                  <div className="flex flex-wrap items-center gap-2">
                    <h3 className="text-sm font-bold text-slate-900">{auto.name}</h3>
                    <span className="rounded bg-slate-100 px-2 py-0.5 font-mono text-[10px] font-semibold text-slate-700">
                      {auto.trigger_type === 'cron' ? `CRON: ${auto.cron_expression}` : 'MANUAL'}
                    </span>
                    <StatusPill status={auto.enabled ? 'ALLOW' : 'SKIPPED'} />
                  </div>
                  {auto.description && <p className="mt-1 text-xs text-slate-600">{auto.description}</p>}
                </div>

                <div className="flex items-center gap-2 shrink-0">
                  <Button size="sm" onClick={() => void handleRunNow(auto)}>
                    <Play className="h-3.5 w-3.5" /> Run Now
                  </Button>
                  <Button size="sm" variant="outline" onClick={() => void handleToggle(auto)}>
                    <Power className="h-3.5 w-3.5" /> {auto.enabled ? 'Disable' : 'Enable'}
                  </Button>
                  <Button size="sm" variant="ghost" onClick={() => void handleDelete(auto.id)}>
                    <Trash2 className="h-3.5 w-3.5 text-red-600" />
                  </Button>
                </div>
              </div>

              <div className="rounded-lg bg-slate-50 border border-slate-100 p-3 text-xs text-slate-700">
                {auto.prompt_template}
              </div>

              {auto.recent_runs.length > 0 && (
                <div className="flex flex-wrap items-center gap-3 pt-1 text-[11px] text-slate-500">
                  <span className="font-semibold text-slate-700">Recent Runs:</span>
                  {auto.recent_runs.slice(0, 4).map((r) => (
                    <Link
                      key={r.id}
                      to={`/tasks/${r.task_id}`}
                      className="inline-flex items-center gap-1 rounded border border-slate-200 bg-white px-2 py-0.5 hover:border-blue-300"
                    >
                      <span>{formatDateTime(r.created_at)}</span>
                      <span className="font-semibold text-[#2563EB]">Inspect →</span>
                    </Link>
                  ))}
                </div>
              )}
            </Card>
          ))}
        </div>
      )}
    </div>
  )
}
