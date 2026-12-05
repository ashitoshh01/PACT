import React, { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { ShieldCheck } from 'lucide-react'
import { useAuth } from '@/contexts/AuthContext'
import { api } from '@/lib/api'
import { Button, Card } from '@/components/ui/primitives'
import type { RoleOption } from '@/types'

export function OnboardingPage() {
  const { user, confirmRole } = useAuth()
  const navigate = useNavigate()
  const [roles, setRoles] = useState<RoleOption[]>([])
  const [selectedRole, setSelectedRole] = useState(user?.role || 'developer')
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    void api.listRoles().then(setRoles).catch(() => {})
  }, [])

  const handleConfirm = async (e: React.FormEvent) => {
    e.preventDefault()
    setSubmitting(true)
    setError(null)
    try {
      await confirmRole(selectedRole)
      navigate('/')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to save role')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div className="min-h-screen bg-[#F8FAFC] flex items-center justify-center p-4">
      <Card className="w-full max-w-lg p-6 sm:p-8 space-y-5">
        <div className="flex items-center gap-3">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-[#2563EB] text-white">
            <ShieldCheck className="h-5 w-5" />
          </div>
          <div>
            <h1 className="text-lg font-bold text-slate-900">Choose Your Workspace Role</h1>
            <p className="text-xs text-slate-500">
              Select the RBAC capability profile for {user?.email}.
            </p>
          </div>
        </div>

        {error && (
          <div className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-700">{error}</div>
        )}

        <form onSubmit={handleConfirm} className="space-y-3">
          {roles.map((r) => (
            <label
              key={r.role_id}
              className={`block cursor-pointer rounded-xl border p-3.5 transition-all ${
                selectedRole === r.role_id
                  ? 'border-[#2563EB] bg-blue-50/60 ring-1 ring-[#2563EB]'
                  : 'border-slate-200 bg-white hover:border-slate-300'
              }`}
            >
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <input
                    type="radio"
                    name="role"
                    value={r.role_id}
                    checked={selectedRole === r.role_id}
                    onChange={() => setSelectedRole(r.role_id)}
                  />
                  <span className="text-sm font-semibold text-slate-900">{r.display_name}</span>
                </div>
                <span className="text-[11px] font-medium text-slate-500 capitalize">
                  Ceiling: {r.max_sensitivity.replace(/_/g, ' ')}
                </span>
              </div>
              <p className="mt-1 pl-6 text-xs text-slate-600">{r.description}</p>
            </label>
          ))}

          <Button type="submit" className="w-full mt-2" disabled={submitting}>
            {submitting ? 'Saving...' : 'Enter PACT Agent Workspace'}
          </Button>
        </form>
      </Card>
    </div>
  )
}
