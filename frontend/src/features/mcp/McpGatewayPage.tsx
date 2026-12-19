import React, { useCallback, useEffect, useState } from 'react'
import { Bot, Copy, KeyRound, Plus, Server, ShieldAlert, ShieldCheck, Trash2 } from 'lucide-react'
import { api, getCachedData } from '@/lib/api'
import { Button, Card, CardHeader, StatusPill } from '@/components/ui/primitives'

type AgentRow = Awaited<ReturnType<typeof api.listAgentClients>>['agents'][number]
type UpstreamRow = Awaited<ReturnType<typeof api.listUpstreamServers>>['servers'][number]

export function McpGatewayPage() {
  const [agents, setAgents] = useState<AgentRow[]>(() => getCachedData<{ agents: AgentRow[] }>('/agents')?.agents ?? [])
  const [servers, setServers] = useState<UpstreamRow[]>(
    () => getCachedData<{ servers: UpstreamRow[] }>('/agents/upstream-servers')?.servers ?? [],
  )
  const [newKey, setNewKey] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  // Agent form
  const [agentName, setAgentName] = useState('')
  const [clientType, setClientType] = useState<'claude_desktop' | 'cursor' | 'custom'>('cursor')
  const [roleCeiling, setRoleCeiling] = useState('analyst')
  const [providersText, setProvidersText] = useState('google,slack,github')

  // Upstream MCP form
  const [srvSlug, setSrvSlug] = useState('')
  const [srvName, setSrvName] = useState('')
  const [srvUrl, setSrvUrl] = useState('')
  const [srvCred, setSrvCred] = useState('')

  const load = useCallback(async () => {
    try {
      const [a, s] = await Promise.all([api.listAgentClients(), api.listUpstreamServers()])
      setAgents(a.agents)
      setServers(s.servers)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load MCP gateway data')
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  const handleCreateAgent = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!agentName.trim()) return
    setBusy(true)
    setError(null)
    setNewKey(null)
    try {
      const res = await api.createAgentClient({
        name: agentName.trim(),
        client_type: clientType,
        role_ceiling: roleCeiling,
        allowed_providers: providersText
          .split(',')
          .map((p) => p.trim())
          .filter(Boolean),
      })
      setNewKey(res.api_key)
      setAgentName('')
      await load()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to create agent key')
    } finally {
      setBusy(false)
    }
  }

  const handleRevokeAgent = async (id: string) => {
    setBusy(true)
    setError(null)
    try {
      await api.revokeAgentClient(id)
      await load()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Revoke failed')
    } finally {
      setBusy(false)
    }
  }

  const handleCreateServer = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!srvSlug.trim() || !srvName.trim() || !srvUrl.trim()) return
    setBusy(true)
    setError(null)
    try {
      await api.createUpstreamServer({
        slug: srvSlug.trim(),
        display_name: srvName.trim(),
        endpoint_url: srvUrl.trim(),
        service_credential: srvCred.trim() || undefined,
      })
      setSrvSlug('')
      setSrvName('')
      setSrvUrl('')
      setSrvCred('')
      await load()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to register upstream server')
    } finally {
      setBusy(false)
    }
  }

  const handleRevokeServer = async (id: string) => {
    setBusy(true)
    setError(null)
    try {
      await api.revokeUpstreamServer(id)
      await load()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to disable server')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="mx-auto max-w-6xl space-y-6 p-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-xl font-bold text-slate-900">MCP Security Gateway</h1>
          <p className="text-sm text-slate-500">
            Issue delegated agent credentials for external AI clients and govern upstream MCP servers through PactGateway.
          </p>
        </div>
        <div className="inline-flex items-center gap-2 rounded-full border border-emerald-200 bg-emerald-50 px-3 py-1 text-xs font-medium text-emerald-700">
          <ShieldCheck className="h-3.5 w-3.5" />
          Streamable HTTP: <code className="font-mono">/mcp/v1</code>
        </div>
      </div>

      {error && (
        <div className="flex items-center gap-2 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">
          <ShieldAlert className="h-4 w-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {newKey && (
        <div className="rounded-lg border border-amber-300 bg-amber-50 p-4 space-y-2">
          <div className="text-xs font-semibold text-amber-900">
            Agent API Key Created (copy now — it will not be shown again):
          </div>
          <div className="flex items-center justify-between gap-2 rounded bg-white px-3 py-2 border border-amber-200 font-mono text-xs text-slate-900">
            <span className="truncate">{newKey}</span>
            <button
              type="button"
              onClick={() => void navigator.clipboard.writeText(newKey)}
              className="inline-flex items-center gap-1 text-amber-800 hover:text-amber-950"
            >
              <Copy className="h-3.5 w-3.5" /> Copy
            </button>
          </div>
        </div>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <Card>
          <CardHeader title="Delegated External Agents" subtitle="Bound to your user identity & role ceiling" />
          <div className="p-5 space-y-4">
            <form onSubmit={(e) => void handleCreateAgent(e)} className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <input
                className="rounded-md border border-slate-300 px-3 py-1.5 text-sm"
                placeholder="Agent name (e.g. Cursor Local)"
                value={agentName}
                onChange={(e) => setAgentName(e.target.value)}
                required
              />
              <select
                className="rounded-md border border-slate-300 px-3 py-1.5 text-sm"
                value={clientType}
                onChange={(e) => setClientType(e.target.value as 'claude_desktop' | 'cursor' | 'custom')}
              >
                <option value="cursor">Cursor</option>
                <option value="claude_desktop">Claude Desktop</option>
                <option value="custom">Custom MCP Client</option>
              </select>
              <select
                className="rounded-md border border-slate-300 px-3 py-1.5 text-sm"
                value={roleCeiling}
                onChange={(e) => setRoleCeiling(e.target.value)}
              >
                <option value="intern">Ceiling: Intern</option>
                <option value="analyst">Ceiling: Analyst</option>
                <option value="developer">Ceiling: Developer</option>
                <option value="manager">Ceiling: Manager</option>
              </select>
              <input
                className="rounded-md border border-slate-300 px-3 py-1.5 text-sm"
                placeholder="Providers (google,slack,github)"
                value={providersText}
                onChange={(e) => setProvidersText(e.target.value)}
              />
              <div className="sm:col-span-2">
                <Button type="submit" variant="primary" disabled={busy}>
                  <Plus className="h-4 w-4" /> Issue Delegated Agent Key
                </Button>
              </div>
            </form>

            <div className="divide-y divide-slate-100 border-t border-slate-100 pt-2">
              {agents.length === 0 ? (
                <p className="py-4 text-xs text-slate-500">No external agents registered yet.</p>
              ) : (
                agents.map((a) => (
                  <div key={a.id} className="py-3 flex items-center justify-between gap-3">
                    <div className="min-w-0">
                      <div className="flex items-center gap-2">
                        <Bot className="h-4 w-4 text-slate-500" />
                        <span className="text-sm font-semibold text-slate-900 truncate">{a.name}</span>
                        <StatusPill status={a.is_active ? 'ALLOW' : 'DENY'} />
                      </div>
                      <div className="text-xs text-slate-500 font-mono mt-0.5">
                        {a.key_prefix}… · ceiling={a.role_ceiling} · providers={a.allowed_providers.join(',')}
                      </div>
                    </div>
                    {a.is_active && (
                      <Button variant="secondary" disabled={busy} onClick={() => void handleRevokeAgent(a.id)}>
                        <Trash2 className="h-3.5 w-3.5" /> Revoke
                      </Button>
                    )}
                  </div>
                ))
              )}
            </div>
          </div>
        </Card>

        <Card>
          <CardHeader title="Upstream MCP Servers" subtitle="Proxied with isolated credentials & SSRF protection" />
          <div className="p-5 space-y-4">
            <form onSubmit={(e) => void handleCreateServer(e)} className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <input
                className="rounded-md border border-slate-300 px-3 py-1.5 text-sm"
                placeholder="Slug (e.g. github-mcp)"
                value={srvSlug}
                onChange={(e) => setSrvSlug(e.target.value)}
                required
              />
              <input
                className="rounded-md border border-slate-300 px-3 py-1.5 text-sm"
                placeholder="Display Name"
                value={srvName}
                onChange={(e) => setSrvName(e.target.value)}
                required
              />
              <input
                className="sm:col-span-2 rounded-md border border-slate-300 px-3 py-1.5 text-sm"
                placeholder="https://mcp.example.com/v1"
                value={srvUrl}
                onChange={(e) => setSrvUrl(e.target.value)}
                required
              />
              <input
                type="password"
                className="sm:col-span-2 rounded-md border border-slate-300 px-3 py-1.5 text-sm"
                placeholder="Optional upstream bearer credential (stored encrypted)"
                value={srvCred}
                onChange={(e) => setSrvCred(e.target.value)}
              />
              <div className="sm:col-span-2">
                <Button type="submit" variant="primary" disabled={busy}>
                  <KeyRound className="h-4 w-4" /> Register Upstream Server
                </Button>
              </div>
            </form>

            <div className="divide-y divide-slate-100 border-t border-slate-100 pt-2">
              {servers.length === 0 ? (
                <p className="py-4 text-xs text-slate-500">No upstream MCP servers registered.</p>
              ) : (
                servers.map((s) => (
                  <div key={s.id} className="py-3 flex items-center justify-between gap-3">
                    <div className="min-w-0">
                      <div className="flex items-center gap-2">
                        <Server className="h-4 w-4 text-slate-500" />
                        <span className="text-sm font-semibold text-slate-900 truncate">{s.display_name}</span>
                        <StatusPill status={s.is_active ? 'ALLOW' : 'DENY'} />
                      </div>
                      <div className="text-xs text-slate-500 font-mono truncate mt-0.5">
                        {s.slug} · {s.endpoint_url} · {s.default_integrity}
                      </div>
                    </div>
                    {s.is_active && (
                      <Button variant="secondary" disabled={busy} onClick={() => void handleRevokeServer(s.id)}>
                        Disable
                      </Button>
                    )}
                  </div>
                ))
              )}
            </div>
          </div>
        </Card>
      </div>
    </div>
  )
}
