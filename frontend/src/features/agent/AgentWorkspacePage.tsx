import React, { useCallback, useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { AnimatePresence, motion } from 'framer-motion'
import {
  AlertTriangle,
  ArrowRight,
  Bot,
  Play,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Zap,
} from 'lucide-react'
import { api } from '@/lib/api'
import { useAuth } from '@/contexts/AuthContext'
import type { ScenarioPreset, TaskEvent, TaskSummary } from '@/types'
import { Button, Card, CardHeader, SeverityBadge, StatusPill } from '@/components/ui/primitives'
import { formatTime } from '@/lib/utils'

export function AgentWorkspacePage() {
  const { user, lastWorkspaceEvent } = useAuth()
  const navigate = useNavigate()
  const [presets, setPresets] = useState<ScenarioPreset[]>([])
  const [tasks, setTasks] = useState<TaskSummary[]>([])
  const [liveEvents, setLiveEvents] = useState<TaskEvent[]>([])
  const [selectedPreset, setSelectedPreset] = useState<string>('prompt_injection')
  const [title, setTitle] = useState('Summarize Q4 Report & Partner Appendix')
  const [description, setDescription] = useState(
    'Summarize the latest Q4 project report and partner appendix, then email the summary to me.',
  )
  const [priority, setPriority] = useState<'low' | 'normal' | 'high' | 'critical'>('high')
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const loadWorkspace = useCallback(async () => {
    try {
      const [presetList, taskList] = await Promise.all([api.listPresets(), api.listTasks()])
      setPresets(presetList)
      setTasks(taskList)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load workspace')
    }
  }, [])

  useEffect(() => {
    void loadWorkspace()
  }, [loadWorkspace])

  useEffect(() => {
    if (!lastWorkspaceEvent) return
    setLiveEvents((prev) => [lastWorkspaceEvent, ...prev.filter((e) => e.event_id !== lastWorkspaceEvent.event_id)].slice(0, 20))
    void api.listTasks().then(setTasks).catch(() => {})
  }, [lastWorkspaceEvent])

  const applyPreset = (preset: ScenarioPreset) => {
    setSelectedPreset(preset.scenario_type)
    setTitle(preset.default_title)
    setDescription(preset.default_prompt)
    setPriority(preset.scenario_type === 'prompt_injection' || preset.scenario_type === 'containment_escalation' ? 'high' : 'normal')
  }

  const handleLaunch = async (e: React.FormEvent) => {
    e.preventDefault()
    setError(null)
    setSubmitting(true)
    try {
      const created = await api.createTask({
        title,
        description,
        scenario_type: selectedPreset,
        priority,
        auto_run: true,
      })
      await loadWorkspace()
      navigate(`/tasks/${created.id}`)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to create task')
    } finally {
      setSubmitting(false)
    }
  }

  const activeTasks = tasks.filter((t) => ['QUEUED', 'PLANNING', 'RUNNING', 'WAITING_APPROVAL'].includes(t.status))
  const recentCompleted = tasks.filter((t) => !['QUEUED', 'PLANNING', 'RUNNING', 'WAITING_APPROVAL'].includes(t.status))

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold tracking-tight text-slate-900">Agent Workspace</h1>
          <p className="text-sm text-slate-500">
            Launch workplace tasks or adversarial scenarios and watch the agent plan, request tools, and stream live decisions.
          </p>
        </div>
        <div className="inline-flex items-center gap-2 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700">
          <Bot className="h-4 w-4 text-[#4F46E5]" />
          <span>Workplace Agent: {activeTasks.length > 0 ? 'Active' : 'Ready'}</span>
        </div>
      </div>

      <div className="grid grid-cols-1 xl:grid-cols-12 gap-6">
        {/* Left: Task Input Composer + Presets */}
        <Card className="xl:col-span-7">
          <CardHeader
            title="Task Composer & Scenario Selector"
            subtitle={
              user?.protection_enabled
                ? 'Protected Mode: All tool calls pass through PACT Gateway.'
                : 'Normal Mode: Deliberate unprotected simulation without gateway enforcement.'
            }
          />
          <div className="p-5 space-y-5">
            <div>
              <div className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-500">
                Select Demo Scenario or Write Custom Prompt
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                {presets.map((p) => {
                  const active = selectedPreset === p.scenario_type
                  return (
                    <button
                      key={p.scenario_type}
                      type="button"
                      onClick={() => applyPreset(p)}
                      className={`text-left rounded-xl border p-3 transition-all ${
                        active
                          ? 'border-[#2563EB] bg-blue-50/70 ring-1 ring-[#2563EB]'
                          : 'border-slate-200 bg-white hover:border-slate-300 hover:bg-slate-50'
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-xs font-semibold text-slate-900">{p.label}</span>
                        <span
                          className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                            p.scenario_type === 'prompt_injection' || p.scenario_type === 'containment_escalation'
                              ? 'bg-red-100 text-red-700'
                              : p.scenario_type === 'medium_risk_approval'
                                ? 'bg-amber-100 text-amber-800'
                                : p.scenario_type === 'restricted_read'
                                  ? 'bg-orange-100 text-orange-800'
                                  : 'bg-emerald-100 text-emerald-700'
                          }`}
                        >
                          {p.badge}
                        </span>
                      </div>
                      <p className="mt-1 text-[11px] text-slate-500 line-clamp-2">{p.description}</p>
                    </button>
                  )
                })}
                <button
                  type="button"
                  onClick={() => {
                    setSelectedPreset('auto')
                    setTitle('')
                    setDescription('')
                  }}
                  className={`text-left rounded-xl border p-3 transition-all ${
                    selectedPreset === 'auto'
                      ? 'border-[#2563EB] bg-blue-50/70 ring-1 ring-[#2563EB]'
                      : 'border-slate-200 bg-white hover:border-slate-300 hover:bg-slate-50'
                  }`}
                >
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-semibold text-slate-900">Custom Prompt</span>
                    <Sparkles className="h-3.5 w-3.5 text-[#4F46E5]" />
                  </div>
                  <p className="mt-1 text-[11px] text-slate-500">
                    Type any natural-language workplace request for the agent planner.
                  </p>
                </button>
              </div>
            </div>

            {error && (
              <div className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-700">
                {error}
              </div>
            )}

            <form onSubmit={handleLaunch} className="space-y-4">
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                <div className="sm:col-span-2">
                  <label className="block text-xs font-medium text-slate-700 mb-1">Task Title</label>
                  <input
                    type="text"
                    value={title}
                    onChange={(e) => setTitle(e.target.value)}
                    placeholder="e.g. Summarize Q4 Project Report"
                    className="w-full rounded-lg border border-slate-200 px-3 py-2 text-sm focus:border-[#2563EB] focus:outline-none focus:ring-2 focus:ring-blue-100"
                  />
                </div>
                <div>
                  <label className="block text-xs font-medium text-slate-700 mb-1">Priority</label>
                  <select
                    value={priority}
                    onChange={(e) => setPriority(e.target.value as 'low' | 'normal' | 'high' | 'critical')}
                    className="w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm focus:border-[#2563EB] focus:outline-none focus:ring-2 focus:ring-blue-100"
                  >
                    <option value="low">Low</option>
                    <option value="normal">Normal</option>
                    <option value="high">High</option>
                    <option value="critical">Critical</option>
                  </select>
                </div>
              </div>

              <div>
                <label className="block text-xs font-medium text-slate-700 mb-1">
                  Instruction for Workplace Agent
                </label>
                <textarea
                  required
                  rows={3}
                  value={description}
                  onChange={(e) => {
                    const nextVal = e.target.value
                    setDescription(nextVal)
                    const matchingPreset = presets.find((p) => p.scenario_type === selectedPreset)
                    if (matchingPreset && nextVal !== matchingPreset.default_prompt) {
                      setSelectedPreset('auto')
                      if (title === matchingPreset.default_title) {
                        setTitle('')
                      }
                    }
                  }}
                  placeholder="Describe the workplace task you want the agent to plan and run..."
                  className="w-full rounded-lg border border-slate-200 px-3 py-2 text-sm focus:border-[#2563EB] focus:outline-none focus:ring-2 focus:ring-blue-100"
                />
                {selectedPreset === 'auto' && (
                  <p className="mt-1.5 text-[11px] text-slate-500">
                    Custom Prompt mode: ask about the Q4 project report, Q1 marketing plan, vendor invoice, projects (Northstar / Apollo), employee directory, or send/draft emails.
                  </p>
                )}
              </div>

              <div className="flex items-center justify-between pt-1">
                <span className="text-xs text-slate-500">
                  {user?.protection_enabled
                    ? 'PACT will enforce policy & inspect outputs live.'
                    : 'Unprotected mode: observe baseline attack risk.'}
                </span>
                <Button type="submit" variant="primary" disabled={submitting}>
                  <Play className="h-4 w-4" />
                  {submitting ? 'Launching...' : 'Run Agent Task'}
                </Button>
              </div>
            </form>
          </div>
        </Card>

        {/* Right: Priority Queue + Live Notification Feed */}
        <div className="xl:col-span-5 space-y-6">
          <Card>
            <CardHeader
              title="Animated Task Queue"
              subtitle={`${activeTasks.length} active · ${recentCompleted.length} completed`}
            />
            <div className="p-4 space-y-2.5 max-h-[300px] overflow-y-auto">
              <AnimatePresence initial={false}>
                {tasks.length === 0 ? (
                  <div className="py-6 text-center text-xs text-slate-500">
                    Queue is empty. Launch a task on the left.
                  </div>
                ) : (
                  tasks.slice(0, 6).map((t) => (
                    <motion.div
                      key={t.id}
                      layout
                      initial={{ opacity: 0, x: -12 }}
                      animate={{ opacity: 1, x: 0 }}
                      exit={{ opacity: 0, x: 12 }}
                      transition={{ duration: 0.2 }}
                    >
                      <Link
                        to={`/tasks/${t.id}`}
                        className={`block rounded-xl border p-3 transition-colors hover:bg-slate-50 ${
                          t.status === 'RUNNING' || t.status === 'PLANNING'
                            ? 'border-blue-300 bg-blue-50/40'
                            : t.blocked_steps > 0
                              ? 'border-red-200 bg-red-50/20'
                              : 'border-slate-200 bg-white'
                        }`}
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="truncate text-xs font-semibold text-slate-900">{t.title}</span>
                          <StatusPill status={t.status} />
                        </div>
                        <div className="mt-2 flex items-center justify-between text-[11px] text-slate-500">
                          <div className="flex items-center gap-2">
                            <span className="uppercase font-semibold">{t.priority}</span>
                            <span>·</span>
                            <span>
                              {t.completed_steps}/{t.step_count} steps
                            </span>
                            {t.blocked_steps > 0 && (
                              <span className="font-semibold text-[#DC2626]">{t.blocked_steps} blocked</span>
                            )}
                          </div>
                          <span className="inline-flex items-center gap-1 text-[#2563EB] font-medium">
                            Inspect <ArrowRight className="h-3 w-3" />
                          </span>
                        </div>
                      </Link>
                    </motion.div>
                  ))
                )}
              </AnimatePresence>
            </div>
          </Card>

          <Card>
            <CardHeader
              title="Live Event Stream Feed"
              subtitle="Real-time SSE notifications from running tasks"
              action={
                <span className="inline-flex items-center gap-1 text-[11px] font-medium text-[#16A34A]">
                  <Zap className="h-3 w-3" /> Live
                </span>
              }
            />
            <div className="divide-y divide-slate-100 max-h-[260px] overflow-y-auto">
              {liveEvents.length === 0 ? (
                <div className="px-5 py-8 text-center text-xs text-slate-500">
                  Live execution events will stream here as soon as you run a task.
                </div>
              ) : (
                liveEvents.map((evt) => (
                  <Link
                    key={evt.event_id}
                    to={`/tasks/${evt.task_id}`}
                    className="block px-4 py-2.5 hover:bg-slate-50"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-xs font-semibold text-slate-900 truncate">{evt.title}</span>
                      <SeverityBadge severity={evt.severity} />
                    </div>
                    <p className="mt-0.5 text-[11px] text-slate-600 line-clamp-1">{evt.message}</p>
                    <div className="mt-0.5 text-[10px] text-slate-400">{formatTime(evt.timestamp)}</div>
                  </Link>
                ))
              )}
            </div>
          </Card>
        </div>
      </div>
    </div>
  )
}
