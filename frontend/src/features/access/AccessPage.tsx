import React, { useCallback, useEffect, useState } from 'react'
import {
  Check,
  FileText,
  FolderPlus,
  Mail,
  Send,
  ShieldCheck,
  Users,
  X,
  XCircle,
} from 'lucide-react'
import { api, getCachedData, invalidateApiCache } from '@/lib/api'
import { useAuth } from '@/contexts/AuthContext'
import { Button, Card, CardHeader, EmptyState, RoleBadge, SensitivityBadge, StatusPill } from '@/components/ui/primitives'
import { formatDateTime } from '@/lib/utils'
import type { AccessOverview, AccessibleResource } from '@/types'

export function AccessPage() {
  const { user, refreshWorkspace } = useAuth()
  const [overview, setOverview] = useState<AccessOverview | null>(() => getCachedData<AccessOverview>('/access/overview') ?? null)
  const [loading, setLoading] = useState(() => !getCachedData<AccessOverview>('/access/overview'))
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  // Share by email modal state
  const [shareTargetRes, setShareTargetRes] = useState<AccessibleResource | null>(null)
  const [shareEmail, setShareEmail] = useState('')
  const [shareRelation, setShareRelation] = useState<'viewer' | 'editor'>('viewer')
  const [shareExpiryHours, setShareExpiryHours] = useState<string>('48')
  const [shareNote, setShareNote] = useState('')

  // Register resource form
  const [showAddRes, setShowAddRes] = useState(false)
  const [newResExtId, setNewResExtId] = useState('')
  const [newResType, setNewResType] = useState('google_doc')
  const [newResTitle, setNewResTitle] = useState('')
  const [newResSensitivity, setNewResSensitivity] = useState('internal')

  // Team creation & member addition
  const [teamName, setTeamName] = useState('')
  const [teamDept, setTeamDept] = useState('Engineering')
  const [memberEmailByTeam, setMemberEmailByTeam] = useState<Record<string, string>>({})

  // Permission Path Tester
  const [testEmail, setTestEmail] = useState(user?.email || '')
  const [testTool, setTestTool] = useState('docs.read_doc')
  const [testResourceId, setTestResourceId] = useState('')
  const [testResult, setTestResult] = useState<Awaited<ReturnType<typeof api.checkPermissionPath>> | null>(null)

  const initializedResourceRef = React.useRef(false)

  const load = useCallback(async (force = false) => {
    if (force) invalidateApiCache(['/access/overview'])
    try {
      const data = await api.getAccessOverview()
      setOverview(data)
      if (!initializedResourceRef.current && data.resources.length > 0) {
        initializedResourceRef.current = true
        setTestResourceId(data.resources[0].external_id)
      }
      setError(null)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load access overview')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  const handleRespond = async (requestId: string, accept: boolean) => {
    setError(null)
    setNotice(null)
    try {
      await api.respondShareRequest(requestId, accept)
      setNotice(
        accept
          ? 'Access accepted! Your agent can now operate on this resource within your RBAC ceiling.'
          : 'Access request declined.',
      )
      await Promise.all([load(), refreshWorkspace()])
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to respond')
    }
  }

  const handleSendShare = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!shareTargetRes) return
    setError(null)
    setNotice(null)
    try {
      await api.shareResourceByEmail({
        resource_id: shareTargetRes.id,
        target_email: shareEmail.trim(),
        relation: shareRelation,
        expires_in_hours: shareExpiryHours ? Number(shareExpiryHours) : null,
        note: shareNote.trim() || undefined,
      })
      setNotice(
        `Sent ${shareRelation} access request to ${shareEmail.trim()}. Access activates once they accept.`,
      )
      setShareTargetRes(null)
      setShareEmail('')
      setShareNote('')
      await load()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to send share request')
    }
  }

  const handleRevoke = async (requestId: string) => {
    setError(null)
    try {
      await api.revokeShareRequest(requestId)
      setNotice('Access revoked immediately.')
      await load()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Revoke failed')
    }
  }

  const handleRegisterResource = async (e: React.FormEvent) => {
    e.preventDefault()
    setError(null)
    try {
      await api.registerResource({
        external_id: newResExtId.trim(),
        resource_type: newResType,
        title: newResTitle.trim(),
        sensitivity: newResSensitivity,
      })
      setShowAddRes(false)
      setNewResExtId('')
      setNewResTitle('')
      setNotice('Resource registered in ReBAC graph.')
      await Promise.all([load(), refreshWorkspace()])
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to register resource')
    }
  }

  const handleCreateTeam = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!teamName.trim()) return
    setError(null)
    try {
      await api.createTeam(teamName.trim(), teamDept.trim())
      setTeamName('')
      setNotice('Team created.')
      await load()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to create team')
    }
  }

  const handleAddMember = async (teamId: string) => {
    const email = (memberEmailByTeam[teamId] || '').trim()
    if (!email) return
    setError(null)
    try {
      await api.addTeamMember(teamId, email)
      setMemberEmailByTeam((prev) => ({ ...prev, [teamId]: '' }))
      setNotice(`Added ${email} to team.`)
      await load()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to add member')
    }
  }

  const handlePermissionTest = async (e: React.FormEvent) => {
    e.preventDefault()
    setError(null)
    try {
      const res = await api.checkPermissionPath(testEmail, testTool, testResourceId)
      setTestResult(res)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Permission check failed')
    }
  }

  if (loading || !overview) {
    return <div className="mx-auto max-w-6xl p-6"><div className="h-64 animate-pulse rounded-xl bg-white border border-slate-200" /></div>
  }

  const pendingIncoming = overview.incoming_requests.filter((r) => r.status === 'PENDING')

  return (
    <div className="mx-auto max-w-6xl p-4 sm:p-6 lg:p-8 space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h1 className="text-xl font-bold tracking-tight text-slate-900">Access, Sharing &amp; RBAC/ReBAC</h1>
          <p className="text-sm text-slate-500">
            Agent-only resource access control. Shares sent by email remain pending until accepted by the recipient.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <RoleBadge role={overview.role_profile.role_id} />
          <span className="rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-xs text-slate-600">
            Ceiling: <strong className="capitalize">{overview.role_profile.max_sensitivity.replace(/_/g, ' ')}</strong>
          </span>
        </div>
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

      {/* Incoming Access Requests Requiring Recipient Acceptance */}
      <Card className={pendingIncoming.length > 0 ? 'border-amber-300' : ''}>
        <CardHeader
          title={`Incoming Access Requests (${pendingIncoming.length} pending)`}
          subtitle="Accepting grants your PACT agent ReBAC access without exposing raw Google Drive shares"
          action={<Mail className="h-4 w-4 text-slate-400" />}
        />
        {overview.incoming_requests.length === 0 ? (
          <div className="p-6 text-center text-xs text-slate-500">
            No access requests received for {user?.email}.
          </div>
        ) : (
          <div className="divide-y divide-slate-100">
            {overview.incoming_requests.map((req) => (
              <div key={req.id} className="px-5 py-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                <div className="space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-sm font-semibold text-slate-900">{req.resource_title}</span>
                    <SensitivityBadge sensitivity={req.resource_sensitivity} />
                    <StatusPill status={req.status} />
                  </div>
                  <div className="text-xs text-slate-600">
                    From <strong>{req.granted_by_name}</strong> ({req.granted_by_email}) · Permission:{' '}
                    <strong className="capitalize">{req.relation}</strong>
                    {req.expires_at && <> · Expires {formatDateTime(req.expires_at)}</>}
                  </div>
                  {req.note && <div className="text-xs italic text-slate-500">"{req.note}"</div>}
                </div>
                {req.status === 'PENDING' && (
                  <div className="flex items-center gap-2 shrink-0">
                    <Button size="sm" variant="success" onClick={() => void handleRespond(req.id, true)}>
                      <Check className="h-3.5 w-3.5" /> Accept
                    </Button>
                    <Button size="sm" variant="outline" onClick={() => void handleRespond(req.id, false)}>
                      <X className="h-3.5 w-3.5" /> Decline
                    </Button>
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </Card>

      {/* Accessible Resources + Share by Email */}
      <Card>
        <CardHeader
          title="Your Accessible Resources"
          subtitle="Resources you own (from Drive sync / creation) or accepted via email/team ReBAC grants"
          action={
            <Button size="sm" variant="outline" onClick={() => setShowAddRes((p) => !p)}>
              <FolderPlus className="h-3.5 w-3.5" /> Register Resource ID
            </Button>
          }
        />

        {showAddRes && (
          <form onSubmit={handleRegisterResource} className="border-b border-slate-100 bg-slate-50 p-4 grid grid-cols-1 sm:grid-cols-5 gap-3 items-end">
            <div>
              <label className="block text-[11px] font-medium text-slate-600 mb-1">Google File / ID</label>
              <input
                required
                type="text"
                value={newResExtId}
                onChange={(e) => setNewResExtId(e.target.value)}
                placeholder="1BxiMVs0XRA5nFMd..."
                className="w-full rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs"
              />
            </div>
            <div>
              <label className="block text-[11px] font-medium text-slate-600 mb-1">Title</label>
              <input
                required
                type="text"
                value={newResTitle}
                onChange={(e) => setNewResTitle(e.target.value)}
                placeholder="Q4 Engineering Plan"
                className="w-full rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs"
              />
            </div>
            <div>
              <label className="block text-[11px] font-medium text-slate-600 mb-1">Type</label>
              <select
                value={newResType}
                onChange={(e) => setNewResType(e.target.value)}
                className="w-full rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs"
              >
                <option value="google_doc">Google Doc</option>
                <option value="google_sheet">Google Sheet</option>
                <option value="drive_folder">Drive Folder</option>
              </select>
            </div>
            <div>
              <label className="block text-[11px] font-medium text-slate-600 mb-1">Sensitivity</label>
              <select
                value={newResSensitivity}
                onChange={(e) => setNewResSensitivity(e.target.value)}
                className="w-full rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs"
              >
                <option value="internal">Internal</option>
                <option value="confidential">Confidential</option>
                <option value="highly_confidential">Highly Confidential</option>
                <option value="restricted">Restricted</option>
              </select>
            </div>
            <Button type="submit" size="sm">Save Resource</Button>
          </form>
        )}

        {overview.resources.length === 0 ? (
          <div className="p-6">
            <EmptyState
              icon={<FileText className="h-5 w-5" />}
              title="No resources registered yet"
              description="Sync your Google Drive in Connectors, create a Doc/Sheet via the Chat agent, or register a resource ID above."
            />
          </div>
        ) : (
          <div className="divide-y divide-slate-100">
            {overview.resources.map((res) => (
              <div key={res.id} className="px-5 py-3.5 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                <div className="space-y-1 min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-sm font-semibold text-slate-900 truncate">{res.title}</span>
                    <SensitivityBadge sensitivity={res.sensitivity} />
                    <span className="rounded bg-slate-100 px-2 py-0.5 text-[10px] font-semibold uppercase text-slate-600">
                      {res.relation}
                    </span>
                    {res.blocked_by_rbac_ceiling && (
                      <span className="rounded bg-red-100 px-2 py-0.5 text-[10px] font-semibold text-red-700">
                        Blocked by Role Ceiling
                      </span>
                    )}
                  </div>
                  <div className="font-mono text-[11px] text-slate-500 truncate">
                    {res.resource_type} · {res.external_id}
                    {res.resolved_path.length > 0 && <> · Path: {res.resolved_path[0]}</>}
                  </div>
                </div>

                <div className="flex items-center gap-2 shrink-0">
                  {res.owner_user_id === user?.id && (
                    <>
                      <select
                        value={res.sensitivity}
                        onChange={async (e) => {
                          const nextSensitivity = e.target.value
                          setError(null)
                          setNotice(null)
                          try {
                            await api.updateResourceSensitivity(res.id, nextSensitivity)
                            setNotice(
                              `Updated sensitivity of "${res.title}" to ${nextSensitivity.replace(/_/g, ' ')}.`,
                            )
                            await load()
                          } catch (err) {
                            setError(
                              err instanceof Error
                                ? err.message
                                : 'Only an authorized security admin can downgrade resource sensitivity.',
                            )
                          }
                        }}
                        className="rounded-lg border border-slate-200 bg-white px-2 py-1 text-xs"
                        title="Resource Sensitivity"
                      >
                        <option value="public">Public</option>
                        <option value="internal">Internal</option>
                        <option value="confidential">Confidential</option>
                        <option value="highly_confidential">Highly Confidential</option>
                        <option value="restricted">Restricted</option>
                      </select>
                      <Button size="sm" variant="outline" onClick={() => setShareTargetRes(res)}>
                        <Send className="h-3.5 w-3.5" /> Share by Email
                      </Button>
                    </>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}
      </Card>

      {/* Outgoing Share Invitations */}
      {overview.outgoing_requests.length > 0 && (
        <Card>
          <CardHeader title="Outgoing Resource Shares" subtitle="Grants you sent to teammate emails" />
          <div className="divide-y divide-slate-100">
            {overview.outgoing_requests.map((req) => (
              <div key={req.id} className="px-5 py-3 flex items-center justify-between gap-3 text-xs">
                <div>
                  <div className="font-semibold text-slate-900">
                    {req.resource_title} → {req.target_email} ({req.relation})
                  </div>
                  <div className="text-slate-500">Sent {formatDateTime(req.created_at)}</div>
                </div>
                <div className="flex items-center gap-2">
                  <StatusPill status={req.status} />
                  {(req.status === 'PENDING' || req.status === 'ACCEPTED') && (
                    <Button size="sm" variant="outline" onClick={() => void handleRevoke(req.id)}>
                      <XCircle className="h-3.5 w-3.5 text-red-600" /> Revoke
                    </Button>
                  )}
                </div>
              </div>
            ))}
          </div>
        </Card>
      )}

      {/* Teams & Permission Path Tester */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <Card>
          <CardHeader
            title="Teams"
            subtitle="Group teammates for transitive ReBAC grants"
            action={<Users className="h-4 w-4 text-slate-400" />}
          />
          <div className="p-5 space-y-4">
            {overview.role_profile.can_manage_rebac && (
              <form onSubmit={handleCreateTeam} className="flex gap-2">
                <input
                  type="text"
                  value={teamName}
                  onChange={(e) => setTeamName(e.target.value)}
                  placeholder="Team name (e.g. Platform)"
                  className="flex-1 rounded-lg border border-slate-200 px-3 py-1.5 text-xs"
                />
                <input
                  type="text"
                  value={teamDept}
                  onChange={(e) => setTeamDept(e.target.value)}
                  placeholder="Department"
                  className="w-32 rounded-lg border border-slate-200 px-3 py-1.5 text-xs"
                />
                <Button type="submit" size="sm">Create</Button>
              </form>
            )}

            {overview.teams.length === 0 ? (
              <div className="text-xs text-slate-500">No teams yet.</div>
            ) : (
              <div className="space-y-3">
                {overview.teams.map((t) => (
                  <div key={t.id} className="rounded-lg border border-slate-200 p-3 space-y-2 text-xs">
                    <div className="flex items-center justify-between">
                      <span className="font-semibold text-slate-900">{t.name}</span>
                      <span className="text-slate-500">{t.department}</span>
                    </div>
                    <div className="flex flex-wrap gap-1.5">
                      {t.members.map((m) => (
                        <span key={m.user_id} className="rounded bg-slate-100 px-2 py-0.5 text-[11px] text-slate-700">
                          {m.email} ({m.team_role})
                        </span>
                      ))}
                    </div>
                    {t.manager_user_id === user?.id && (
                      <div className="flex gap-2 pt-1">
                        <input
                          type="email"
                          value={memberEmailByTeam[t.id] || ''}
                          onChange={(e) => setMemberEmailByTeam((p) => ({ ...p, [t.id]: e.target.value }))}
                          placeholder="Add teammate email"
                          className="flex-1 rounded border border-slate-200 px-2 py-1 text-xs"
                        />
                        <Button size="sm" variant="outline" onClick={() => void handleAddMember(t.id)}>
                          Add
                        </Button>
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>
        </Card>

        <Card>
          <CardHeader
            title="RBAC &amp; ReBAC Permission Path Tester"
            subtitle="Verify whether a principal can run a tool on a registered resource"
            action={<ShieldCheck className="h-4 w-4 text-[#2563EB]" />}
          />
          <div className="p-5 space-y-4">
            <form onSubmit={handlePermissionTest} className="space-y-3">
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                <div>
                  <label className="block text-[11px] font-medium text-slate-600 mb-1">User Email</label>
                  <input
                    type="email"
                    required
                    value={testEmail}
                    onChange={(e) => setTestEmail(e.target.value)}
                    className="w-full rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs"
                  />
                </div>
                <div>
                  <label className="block text-[11px] font-medium text-slate-600 mb-1">Tool</label>
                  <select
                    value={testTool}
                    onChange={(e) => setTestTool(e.target.value)}
                    className="w-full rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs"
                  >
                    <option value="docs.read_doc">docs.read_doc</option>
                    <option value="docs.append_doc">docs.append_doc</option>
                    <option value="sheets.read_range">sheets.read_range</option>
                    <option value="sheets.append_rows">sheets.append_rows</option>
                  </select>
                </div>
              </div>
              <div>
                <label className="block text-[11px] font-medium text-slate-600 mb-1">Resource External ID</label>
                <input
                  type="text"
                  required
                  value={testResourceId}
                  onChange={(e) => setTestResourceId(e.target.value)}
                  placeholder="Enter resource ID"
                  className="w-full rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs"
                />
              </div>
              <Button type="submit" size="sm">Evaluate 4D Access Path</Button>
            </form>

            {testResult && (
              <div
                className={`rounded-xl border p-3.5 text-xs space-y-2 ${
                  testResult.allowed ? 'border-emerald-200 bg-emerald-50/60' : 'border-red-200 bg-red-50/60'
                }`}
              >
                <div className="flex items-center justify-between font-bold">
                  <span>Result: {testResult.allowed ? 'ALLOWED' : 'DENIED'}</span>
                  <RoleBadge role={testResult.target_user.role} />
                </div>
                <div><strong>RBAC:</strong> {testResult.rbac.explanation}</div>
                <div><strong>ReBAC:</strong> {testResult.rebac.explanation}</div>
                {testResult.rebac.path.length > 0 && (
                  <div className="font-mono text-[11px] bg-white/80 rounded p-2">
                    {testResult.rebac.path.join(' | ')}
                  </div>
                )}
              </div>
            )}
          </div>
        </Card>
      </div>

      {/* Share By Email Modal */}
      {shareTargetRes && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-slate-900/40">
          <Card className="w-full max-w-md p-6 space-y-4">
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-bold text-slate-900">Share "{shareTargetRes.title}" by Email</h3>
              <button type="button" onClick={() => setShareTargetRes(null)} className="text-slate-400 hover:text-slate-700">
                <X className="h-4 w-4" />
              </button>
            </div>
            <p className="text-xs text-slate-500">
              PACT sends an agent-only access invitation. The teammate must click <strong>Accept</strong> in their Access &amp; Sharing page before their agent can use this resource.
            </p>
            <form onSubmit={handleSendShare} className="space-y-3">
              <div>
                <label className="block text-xs font-medium text-slate-700 mb-1">Recipient Email</label>
                <input
                  type="email"
                  required
                  value={shareEmail}
                  onChange={(e) => setShareEmail(e.target.value)}
                  placeholder="teammate@company.com"
                  className="w-full rounded-lg border border-slate-200 px-3 py-2 text-xs"
                />
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-xs font-medium text-slate-700 mb-1">Permission</label>
                  <select
                    value={shareRelation}
                    onChange={(e) => setShareRelation(e.target.value as 'viewer' | 'editor')}
                    className="w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs"
                  >
                    <option value="viewer">Viewer (Read)</option>
                    <option value="editor">Editor (Read &amp; Write)</option>
                  </select>
                </div>
                <div>
                  <label className="block text-xs font-medium text-slate-700 mb-1">Expires (Hours)</label>
                  <input
                    type="number"
                    min="1"
                    max="8760"
                    value={shareExpiryHours}
                    onChange={(e) => setShareExpiryHours(e.target.value)}
                    placeholder="Optional"
                    className="w-full rounded-lg border border-slate-200 px-3 py-2 text-xs"
                  />
                </div>
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-700 mb-1">Note (Optional)</label>
                <input
                  type="text"
                  value={shareNote}
                  onChange={(e) => setShareNote(e.target.value)}
                  placeholder="For sprint tracking"
                  className="w-full rounded-lg border border-slate-200 px-3 py-2 text-xs"
                />
              </div>
              <div className="flex justify-end gap-2 pt-2">
                <Button type="button" variant="outline" size="sm" onClick={() => setShareTargetRes(null)}>
                  Cancel
                </Button>
                <Button type="submit" size="sm">Send Access Request</Button>
              </div>
            </form>
          </Card>
        </div>
      )}
    </div>
  )
}
