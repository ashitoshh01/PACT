import React, { useCallback, useEffect, useState } from 'react'
import { Edit3, Save, ShieldCheck, X } from 'lucide-react'
import { api, getCachedData } from '@/lib/api'
import { useAuth } from '@/contexts/AuthContext'
import type { Policy } from '@/types'
import { Button, Card, StatusPill } from '@/components/ui/primitives'

export function PoliciesPage() {
  const { user } = useAuth()
  const [policies, setPolicies] = useState<Policy[]>(() => getCachedData<Policy[]>('/policies') ?? [])
  const [loading, setLoading] = useState(() => !getCachedData<Policy[]>('/policies'))
  const [editingId, setEditingId] = useState<string | null>(null)
  const [draftDescription, setDraftDescription] = useState('')
  const [error, setError] = useState<string | null>(null)

  const canEdit = user?.role === 'manager' || user?.role === 'security_admin'

  const load = useCallback(async () => {
    try {
      const list = await api.listPolicies()
      setPolicies(list)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  const togglePolicy = async (pol: Policy) => {
    setError(null)
    const nextEnabled = !pol.enabled
    setPolicies((prev) => prev.map((p) => (p.id === pol.id ? { ...p, enabled: nextEnabled } : p)))
    try {
      const updated = await api.updatePolicy(pol.id, { enabled: nextEnabled })
      setPolicies((prev) => prev.map((p) => (p.id === updated.id ? updated : p)))
    } catch (err) {
      setPolicies((prev) => prev.map((p) => (p.id === pol.id ? pol : p)))
      setError(err instanceof Error ? err.message : 'Unable to update policy')
    }
  }

  const saveDescription = async (id: string) => {
    setError(null)
    try {
      const updated = await api.updatePolicy(id, { description: draftDescription })
      setPolicies((prev) => prev.map((p) => (p.id === updated.id ? updated : p)))
      setEditingId(null)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to save policy description')
    }
  }

  if (loading) {
    return (
      <div className="mx-auto max-w-5xl p-6">
        <div className="h-56 animate-pulse rounded-xl bg-white border border-slate-200" />
      </div>
    )
  }

  return (
    <div className="mx-auto max-w-5xl p-4 sm:p-6 lg:p-8 space-y-6">
      <div>
        <h1 className="text-xl font-bold tracking-tight text-slate-900">PACT 4D Policies</h1>
        <p className="text-sm text-slate-500">
          Deterministic security rules evaluated in strict priority order outside the AI model.
        </p>
      </div>

      {!canEdit && (
        <div className="rounded-xl border border-slate-200 bg-slate-50 px-4 py-3 text-xs text-slate-700">
          Viewing active rules in read-only mode. Managers and Security Admins can toggle or edit policy rules.
        </div>
      )}

      {error && (
        <div className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-xs font-medium text-red-700">
          {error}
        </div>
      )}

      <div className="grid grid-cols-1 gap-4">
        {policies.map((pol) => (
          <Card key={pol.id} className="p-5">
            <div className="flex flex-col md:flex-row md:items-start justify-between gap-4">
              <div className="space-y-2 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  <ShieldCheck className={`h-4 w-4 ${pol.enabled ? 'text-[#16A34A]' : 'text-slate-400'}`} />
                  <span className="font-mono text-xs font-bold text-[#2563EB]">{pol.id}</span>
                  <h3 className="text-sm font-semibold text-slate-900">{pol.name}</h3>
                  <StatusPill status={pol.decision} />
                  <span className="rounded bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-600">
                    Priority {pol.priority}
                  </span>
                </div>

                {editingId === pol.id ? (
                  <div className="flex flex-col sm:flex-row gap-2 pt-1">
                    <input
                      type="text"
                      value={draftDescription}
                      onChange={(e) => setDraftDescription(e.target.value)}
                      className="flex-1 rounded-lg border border-slate-300 px-3 py-1.5 text-xs"
                    />
                    <div className="flex gap-1.5">
                      <Button size="sm" onClick={() => void saveDescription(pol.id)}>
                        <Save className="h-3.5 w-3.5" /> Save
                      </Button>
                      <Button size="sm" variant="outline" onClick={() => setEditingId(null)}>
                        <X className="h-3.5 w-3.5" />
                      </Button>
                    </div>
                  </div>
                ) : (
                  <p className="text-xs text-slate-600 leading-relaxed">{pol.description}</p>
                )}

                <div className="flex flex-wrap gap-3 text-[11px] text-slate-500 pt-1">
                  <span>Scope: <strong className="text-slate-700">{pol.scope}</strong></span>
                  <span>Action: <strong className="font-mono text-slate-700">{pol.action}</strong></span>
                  <span>Resource: <strong className="font-mono text-slate-700">{pol.resource_pattern}</strong></span>
                </div>
              </div>

              {canEdit && (
                <div className="flex items-center gap-2 shrink-0">
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => {
                      setEditingId(pol.id)
                      setDraftDescription(pol.description)
                    }}
                  >
                    <Edit3 className="h-3.5 w-3.5" /> Edit
                  </Button>
                  <Button
                    size="sm"
                    variant={pol.enabled ? 'outline' : 'primary'}
                    onClick={() => void togglePolicy(pol)}
                  >
                    {pol.enabled ? 'Disable' : 'Enable'}
                  </Button>
                </div>
              )}
            </div>
          </Card>
        ))}
      </div>
    </div>
  )
}
