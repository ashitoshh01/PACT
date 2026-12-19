import React, { useCallback, useEffect, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { CheckCircle2, ExternalLink, KeyRound, Plug, RefreshCw, ShieldCheck, Unplug } from 'lucide-react'
import { api, getCachedData } from '@/lib/api'
import { useAuth } from '@/contexts/AuthContext'
import { Button, Card, CardHeader, StatusPill } from '@/components/ui/primitives'
import { formatDateTime } from '@/lib/utils'
import type { ConnectorStatus } from '@/types'

export function ConnectorsPage() {
  const { refreshWorkspace } = useAuth()
  const [searchParams] = useSearchParams()
  const [statusData, setStatusData] = useState<ConnectorStatus | null>(
    () => getCachedData<ConnectorStatus>('/connectors/status') ?? null,
  )
  const [catalog, setCatalog] = useState<
    Awaited<ReturnType<typeof api.getConnectorCatalog>>['connectors']
  >(() => getCachedData<{ connectors: Awaited<ReturnType<typeof api.getConnectorCatalog>>['connectors'] }>('/connectors/catalog')?.connectors ?? [])
  const [tokenInputs, setTokenInputs] = useState<Record<string, string>>({})
  const [syncedList, setSyncedList] = useState<
    Array<{ id: string; external_id: string; title: string; resource_type: string }>
  >([])
  const [loading, setLoading] = useState(() => !getCachedData<ConnectorStatus>('/connectors/status'))
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState<string | null>(
    searchParams.get('connected') ? 'Google Workspace connected successfully.' : null,
  )
  const [error, setError] = useState<string | null>(searchParams.get('error'))

  const load = useCallback(async () => {
    try {
      const [data, cat] = await Promise.all([api.getConnectorStatus(), api.getConnectorCatalog()])
      setStatusData(data)
      setCatalog(cat.connectors)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to fetch connector status')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  const handleConnect = async () => {
    setError(null)
    try {
      const { auth_url } = await api.getGoogleConnectUrl()
      window.location.href = auth_url
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to initiate Google OAuth')
    }
  }

  const handleSync = async () => {
    setBusy(true)
    setError(null)
    setNotice(null)
    try {
      const res = await api.syncGoogleDrive()
      setSyncedList(res.resources)
      setNotice(`Synced ${res.synced_count} Google Drive resource(s) into your PACT resource registry.`)
      await refreshWorkspace()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Drive sync failed')
    } finally {
      setBusy(false)
    }
  }

  const handleDisconnect = async () => {
    setBusy(true)
    setError(null)
    setNotice(null)
    try {
      await api.disconnectGoogle()
      setSyncedList([])
      setNotice('Disconnected Google Workspace and revoked stored OAuth tokens.')
      await Promise.all([load(), refreshWorkspace()])
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Disconnect failed')
    } finally {
      setBusy(false)
    }
  }

  if (loading) {
    return <div className="mx-auto max-w-4xl p-6"><div className="h-52 animate-pulse rounded-xl bg-white border border-slate-200" /></div>
  }

  const g = statusData?.google

  return (
    <div className="mx-auto max-w-4xl p-4 sm:p-6 lg:p-8 space-y-6">
      <div>
        <h1 className="text-xl font-bold tracking-tight text-slate-900">Google Workspace Connectors</h1>
        <p className="text-sm text-slate-500">
          Direct OAuth 2.0 integration with encrypted token vault storage. Credentials are only released after PactGateway mints a single-use token.
        </p>
      </div>

      {notice && (
        <div className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-xs font-medium text-emerald-800 flex items-center gap-2">
          <CheckCircle2 className="h-4 w-4 text-[#16A34A]" /> {notice}
        </div>
      )}

      {error && (
        <div className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-xs font-medium text-red-700">
          {error}
        </div>
      )}

      {!statusData?.google_oauth_configured && (
        <Card className="border-amber-200 bg-amber-50/70 p-4 text-xs text-amber-950 space-y-1">
          <div className="font-semibold">Google OAuth Client Credentials Required</div>
          <p>
            Set <code className="font-mono">GOOGLE_CLIENT_ID</code> and <code className="font-mono">GOOGLE_CLIENT_SECRET</code> in{' '}
            <code className="font-mono">.env</code> (and enable Drive, Docs, Sheets, and Gmail APIs in Google Cloud Console) to connect a live Google account.
          </p>
        </Card>
      )}

      <Card>
        <CardHeader
          title="Google Workspace (Drive, Docs, Sheets, Gmail)"
          subtitle="Offline refresh-token vault encrypted with Fernet at rest"
          action={<StatusPill status={g?.status || 'DISCONNECTED'} />}
        />
        <div className="p-5 space-y-5">
          {g?.connected ? (
            <>
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-4 text-xs">
                <div className="rounded-lg border border-slate-200 bg-slate-50 p-3">
                  <div className="text-slate-500">Connected Account</div>
                  <div className="mt-1 font-semibold text-slate-900 truncate">{g.provider_email}</div>
                </div>
                <div className="rounded-lg border border-slate-200 bg-slate-50 p-3">
                  <div className="text-slate-500">Refresh Token Vault</div>
                  <div className="mt-1 font-semibold text-slate-900">
                    {g.has_refresh_token ? 'Encrypted & Active' : 'Access-only (Reconnect recommended)'}
                  </div>
                </div>
                <div className="rounded-lg border border-slate-200 bg-slate-50 p-3">
                  <div className="text-slate-500">Access Token Expiry</div>
                  <div className="mt-1 font-semibold text-slate-900">
                    {g.token_expires_at ? formatDateTime(g.token_expires_at) : 'N/A'}
                  </div>
                </div>
              </div>

              <div>
                <div className="text-xs font-semibold text-slate-700 mb-2">Granted OAuth Scopes</div>
                <div className="flex flex-wrap gap-1.5">
                  {g.granted_scopes.map((scope) => (
                    <span
                      key={scope}
                      className="rounded-md border border-slate-200 bg-slate-50 px-2 py-0.5 font-mono text-[11px] text-slate-700"
                    >
                      {scope.replace('https://www.googleapis.com/auth/', '')}
                    </span>
                  ))}
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-3 pt-1">
                <Button variant="primary" disabled={busy} onClick={() => void handleSync()}>
                  <RefreshCw className={`h-4 w-4 ${busy ? 'animate-spin' : ''}`} />
                  Sync Google Drive Files
                </Button>
                <Button variant="outline" disabled={busy} onClick={() => void handleConnect()}>
                  <KeyRound className="h-4 w-4" />
                  Reconnect / Refresh Consent
                </Button>
                <Button variant="danger" disabled={busy} onClick={() => void handleDisconnect()}>
                  <Unplug className="h-4 w-4" />
                  Disconnect &amp; Revoke
                </Button>
              </div>
            </>
          ) : (
            <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
              <div className="space-y-1">
                <div className="text-sm font-semibold text-slate-900">Not connected yet</div>
                <p className="text-xs text-slate-500">
                  Authorize PACT to access your Google Drive, Docs, Sheets, and Gmail via OAuth 2.0.
                </p>
              </div>
              <Button
                variant="primary"
                disabled={!statusData?.google_oauth_configured}
                onClick={() => void handleConnect()}
              >
                <Plug className="h-4 w-4" />
                Connect Google Workspace
              </Button>
            </div>
          )}
        </div>
      </Card>

      {syncedList.length > 0 && (
        <Card>
          <CardHeader title="Recently Synced Drive Resources" subtitle="Registered in ReBAC with you as owner" />
          <div className="divide-y divide-slate-100">
            {syncedList.map((r) => (
              <div key={r.id} className="px-5 py-3 flex items-center justify-between text-xs">
                <div>
                  <div className="font-semibold text-slate-900">{r.title}</div>
                  <div className="font-mono text-[11px] text-slate-500">
                    {r.resource_type} · {r.external_id}
                  </div>
                </div>
                <ShieldCheck className="h-4 w-4 text-[#16A34A]" />
              </div>
            ))}
          </div>
        </Card>
      )}

      {catalog.filter((c) => c.manifest.provider_id !== 'google').length > 0 && (
        <Card>
          <CardHeader
            title="Universal Connector Catalog"
            subtitle="Slack and GitHub integrations governed by PactGateway & ReBAC"
          />
          <div className="divide-y divide-slate-100">
            {catalog
              .filter((c) => c.manifest.provider_id !== 'google')
              .map((item) => {
                const pid = item.manifest.provider_id
                return (
                  <div key={pid} className="p-5 flex flex-col gap-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <div className="flex items-center gap-2">
                          <span className="text-sm font-semibold text-slate-900">
                            {item.manifest.display_name}
                          </span>
                          <StatusPill status={item.connection.connected ? 'ALLOW' : 'PENDING'} />
                        </div>
                        <p className="text-xs text-slate-500 mt-0.5">{item.manifest.description}</p>
                      </div>
                      <span className="text-[11px] font-mono text-slate-400">
                        {item.tools.length} tools · {item.manifest.auth_type}
                      </span>
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                      <input
                        type="password"
                        className="flex-1 min-w-[200px] rounded-md border border-slate-300 px-3 py-1.5 text-xs"
                        placeholder={`Enter ${item.manifest.display_name} token`}
                        value={tokenInputs[pid] || ''}
                        onChange={(e) => setTokenInputs((prev) => ({ ...prev, [pid]: e.target.value }))}
                      />
                      <Button
                        variant="primary"
                        disabled={busy || !(tokenInputs[pid] || '').trim()}
                        onClick={async () => {
                          setBusy(true)
                          setError(null)
                          try {
                            await api.configureConnector(pid, tokenInputs[pid].trim())
                            setTokenInputs((prev) => ({ ...prev, [pid]: '' }))
                            setNotice(`Configured ${item.manifest.display_name}.`)
                            await load()
                          } catch (err) {
                            setError(err instanceof Error ? err.message : 'Configuration failed')
                          } finally {
                            setBusy(false)
                          }
                        }}
                      >
                        Save Token
                      </Button>
                      {item.connection.connected && (
                        <Button
                          variant="secondary"
                          disabled={busy}
                          onClick={async () => {
                            setBusy(true)
                            try {
                              await api.disconnectProvider(pid)
                              setNotice(`Disconnected ${item.manifest.display_name}.`)
                              await load()
                            } catch (err) {
                              setError(err instanceof Error ? err.message : 'Disconnect failed')
                            } finally {
                              setBusy(false)
                            }
                          }}
                        >
                          Disconnect
                        </Button>
                      )}
                    </div>
                  </div>
                )
              })}
          </div>
        </Card>
      )}
    </div>
  )
}
