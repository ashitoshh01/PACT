import React, { useCallback, useEffect, useState } from 'react'
import { Cpu, Database, FileText, RefreshCw, ShieldCheck, Users } from 'lucide-react'
import { api } from '@/lib/api'
import { useAuth } from '@/contexts/AuthContext'
import type { WorkspaceData } from '@/types'
import { Button, Card, CardHeader, EnvironmentBanner, SensitivityBadge } from '@/components/ui/primitives'

export function SettingsPage() {
  const { user } = useAuth()
  const [data, setData] = useState<WorkspaceData | null>(null)
  const [resetting, setResetting] = useState(false)
  const [resetNotice, setResetNotice] = useState<string | null>(null)

  const load = useCallback(async () => {
    const res = await api.getWorkspaceData()
    setData(res)
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  const handleResetDemo = async () => {
    setResetting(true)
    setResetNotice(null)
    try {
      await api.resetDemo()
      await load()
      setResetNotice('Demo database reset and re-seeded cleanly.')
    } finally {
      setResetting(false)
    }
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <h1 className="text-xl font-bold tracking-tight text-slate-900">Settings &amp; Seeded Workspace</h1>
          <p className="text-sm text-slate-500">
            Inspect active environment isolation, LLM provider status, and fictional enterprise fixtures.
          </p>
        </div>
        <Button variant="outline" disabled={resetting} onClick={() => void handleResetDemo()}>
          <RefreshCw className={`h-4 w-4 ${resetting ? 'animate-spin' : ''}`} />
          {resetting ? 'Resetting Demo...' : 'Reset Demo Data'}
        </Button>
      </div>

      {resetNotice && (
        <div className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-xs font-medium text-emerald-800">
          {resetNotice}
        </div>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <Card className="p-5 space-y-3">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2 text-sm font-semibold text-slate-900">
              <ShieldCheck className="h-4 w-4 text-[#2563EB]" /> Authenticated Principal
            </div>
            {user && <EnvironmentBanner protectedMode={user.protection_enabled} compact />}
          </div>
          {user && (
            <div className="space-y-1 text-xs text-slate-600 pt-1">
              <div><strong>Name:</strong> {user.display_name}</div>
              <div><strong>Email:</strong> {user.email}</div>
              <div><strong>Role:</strong> {user.role}</div>
              <div><strong>Environment:</strong> {user.environment_label}</div>
            </div>
          )}
        </Card>

        <Card className="p-5 space-y-3">
          <div className="flex items-center gap-2 text-sm font-semibold text-slate-900">
            <Cpu className="h-4 w-4 text-[#4F46E5]" /> LLM Provider Configuration
          </div>
          {data ? (
            <div className="space-y-1 text-xs text-slate-600 pt-1">
              <div><strong>Configured Provider:</strong> {data.llm_status.configured_provider}</div>
              <div><strong>Active Mode:</strong> {data.llm_status.active_mode}</div>
              <div><strong>Active Model:</strong> {data.llm_status.active_model || data.llm_status.openai_model || data.llm_status.ollama_model}</div>
              {(data.llm_status.configured_provider === 'openai' || data.llm_status.configured_provider === 'gpt' || data.llm_status.active_mode === 'openai') ? (
                <div>
                  <strong>OpenAI / GPT API Key:</strong>{' '}
                  {data.llm_status.openai_configured ? 'Configured' : 'Missing (using deterministic fallback)'}
                </div>
              ) : (
                <>
                  <div><strong>Ollama Model:</strong> {data.llm_status.ollama_model}</div>
                  <div>
                    <strong>Ollama Reachable:</strong> {data.llm_status.ollama_reachable ? 'Yes' : 'No (using deterministic fallback)'}
                  </div>
                </>
              )}
            </div>
          ) : (
            <div className="text-xs text-slate-400">Loading provider details...</div>
          )}
        </Card>
      </div>

      {data && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
          <Card>
            <CardHeader
              title="Seeded Enterprise Documents (Metadata Only)"
              subtitle="Content is strictly guarded by PACT Gateway policies"
              action={<FileText className="h-4 w-4 text-slate-400" />}
            />
            <div className="divide-y divide-slate-100">
              {data.documents.map((d) => (
                <div key={d.id} className="px-5 py-3 flex items-center justify-between gap-3 text-xs">
                  <div className="min-w-0">
                    <div className="font-semibold text-slate-900 truncate">{d.title}</div>
                    <div className="font-mono text-[11px] text-slate-500">
                      {d.id} · {d.owner_department}
                      {d.contains_untrusted_content && (
                        <span className="ml-2 text-[#DC2626] font-sans font-semibold">Contains Untrusted Appendix</span>
                      )}
                    </div>
                  </div>
                  <SensitivityBadge sensitivity={d.sensitivity} />
                </div>
              ))}
            </div>
          </Card>

          <Card>
            <CardHeader
              title="Seeded Fictional Directory"
              subtitle="Non-salary metadata; compensation remains isolated"
              action={<Users className="h-4 w-4 text-slate-400" />}
            />
            <div className="divide-y divide-slate-100">
              {data.employees.map((emp) => (
                <div key={emp.id} className="px-5 py-3 flex items-center justify-between gap-3 text-xs">
                  <div>
                    <div className="font-semibold text-slate-900">{emp.name}</div>
                    <div className="text-slate-500">
                      {emp.title} · {emp.department} ({emp.email})
                    </div>
                  </div>
                  <SensitivityBadge sensitivity={emp.clearance_level} />
                </div>
              ))}
            </div>
          </Card>
        </div>
      )}
    </div>
  )
}
