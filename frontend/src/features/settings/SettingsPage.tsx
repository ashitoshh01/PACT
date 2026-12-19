import React, { useCallback, useEffect, useState } from 'react'
import { Cpu, RefreshCw, ShieldCheck } from 'lucide-react'
import { api, getCachedData } from '@/lib/api'
import { useAuth } from '@/contexts/AuthContext'
import { Button, Card, RoleBadge } from '@/components/ui/primitives'
import type { WorkspaceData } from '@/types'

export function SettingsPage() {
  const { user, workspaceData: authWorkspaceData, refreshWorkspace } = useAuth()
  const [data, setData] = useState<WorkspaceData | null>(
    () => authWorkspaceData ?? getCachedData<WorkspaceData>('/workspace/data') ?? null,
  )
  const [failoverChain, setFailoverChain] = useState<string[]>([])
  const [testingLlm, setTestingLlm] = useState(false)

  useEffect(() => {
    if (authWorkspaceData) setData(authWorkspaceData)
  }, [authWorkspaceData])

  const load = useCallback(async () => {
    const res = await api.getWorkspaceData()
    setData(res)
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  const handleTestLlm = async () => {
    setTestingLlm(true)
    try {
      const res = await api.testLlmRouter()
      setFailoverChain(res.failover_chain)
      await refreshWorkspace(true)
    } finally {
      setTestingLlm(false)
    }
  }

  return (
    <div className="mx-auto max-w-5xl p-4 sm:p-6 lg:p-8 space-y-6">
      <div>
        <h1 className="text-xl font-bold tracking-tight text-slate-900">Settings &amp; LLM Engine</h1>
        <p className="text-sm text-slate-500">
          Inspect your principal profile, active PACT 4D Gateway status, and Ollama/Gemini/OpenAI failover chain.
        </p>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <Card className="p-5 space-y-3">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2 text-sm font-semibold text-slate-900">
              <ShieldCheck className="h-4 w-4 text-[#2563EB]" /> Authenticated Principal
            </div>
            {user && <RoleBadge role={user.role} />}
          </div>
          {user && (
            <div className="space-y-1.5 text-xs text-slate-600 pt-1">
              <div><strong>Name:</strong> {user.display_name}</div>
              <div><strong>Email:</strong> {user.email}</div>
              <div><strong>Auth Provider:</strong> {user.auth_provider}</div>
              <div><strong>Security Mode:</strong> {user.environment_label}</div>
              <div>
                <strong>Google Workspace:</strong>{' '}
                {data?.google_connected ? `Connected (${data.google_email})` : 'Not connected'}
              </div>
            </div>
          )}
        </Card>

        <Card className="p-5 space-y-3">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2 text-sm font-semibold text-slate-900">
              <Cpu className="h-4 w-4 text-[#4F46E5]" /> Multi-Provider LLM Router
            </div>
            <Button size="sm" variant="outline" disabled={testingLlm} onClick={() => void handleTestLlm()}>
              <RefreshCw className={`h-3.5 w-3.5 ${testingLlm ? 'animate-spin' : ''}`} />
              Check Live Chain
            </Button>
          </div>
          {data ? (
            <div className="space-y-1.5 text-xs text-slate-600 pt-1">
              <div><strong>Primary Configured:</strong> {data.llm_status.configured_provider}</div>
              <div><strong>Fallback Configured:</strong> {data.llm_status.fallback_provider || 'none'}</div>
              <div>
                <strong>Active Mode:</strong> {data.llm_status.active_mode} ({data.llm_status.active_model})
              </div>
              <div>
                <strong>Ollama ({data.llm_status.ollama_model}):</strong>{' '}
                {data.llm_status.ollama_reachable ? 'Reachable' : 'Offline (failover active)'}
              </div>
              <div>
                <strong>Gemini ({data.llm_status.gemini_model}):</strong>{' '}
                {data.llm_status.gemini_configured ? 'API key configured' : 'Not configured'}
              </div>
              <div>
                <strong>OpenAI ({data.llm_status.openai_model}):</strong>{' '}
                {data.llm_status.openai_configured ? 'API key configured' : 'Not configured'}
              </div>
              {failoverChain.length > 0 && (
                <div className="pt-1 font-mono text-[11px] text-indigo-700">
                  Failover Chain: {failoverChain.join(' → ')}
                </div>
              )}
            </div>
          ) : (
            <div className="text-xs text-slate-400">Loading provider details...</div>
          )}
        </Card>
      </div>
    </div>
  )
}
