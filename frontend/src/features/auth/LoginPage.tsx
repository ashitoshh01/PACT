import React, { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { motion } from 'framer-motion'
import { Lock, Mail, ShieldAlert, ShieldCheck, User as UserIcon } from 'lucide-react'
import { useAuth } from '@/contexts/AuthContext'
import { Button, Card } from '@/components/ui/primitives'

export function LoginPage() {
  const { login, register } = useAuth()
  const navigate = useNavigate()
  const [mode, setMode] = useState<'login' | 'register'>('login')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [displayName, setDisplayName] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [submitting, setSubmitting] = useState(false)

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setError(null)
    setSubmitting(true)
    try {
      if (mode === 'login') {
        await login(email, password)
      } else {
        await register(email, password, displayName)
      }
      navigate('/overview')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Authentication failed')
    } finally {
      setSubmitting(false)
    }
  }

  const demoSignIn = async (demoEmail: string, demoPassword: string) => {
    setMode('login')
    setEmail(demoEmail)
    setPassword(demoPassword)
    setError(null)
    setSubmitting(true)
    try {
      await login(demoEmail, demoPassword)
      navigate('/overview')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Demo login failed')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div className="min-h-screen bg-[#F8FAFC] flex flex-col justify-center py-10 px-4 sm:px-6 lg:px-8">
      <div className="mx-auto w-full max-w-5xl grid grid-cols-1 lg:grid-cols-12 gap-8 items-start">
        {/* Left Column: PACT Value Prop + Seeded Demo Account Cards */}
        <motion.div
          initial={{ opacity: 0, y: 12 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.25 }}
          className="lg:col-span-7 space-y-6"
        >
          <div className="flex items-center gap-3">
            <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-[#2563EB] text-white shadow-sm">
              <ShieldCheck className="h-6 w-6" />
            </div>
            <div>
              <h1 className="text-2xl font-bold tracking-tight text-slate-900">PACT</h1>
              <p className="text-sm text-slate-500">
                Policy-Aware Control &amp; Trust for AI Agents
              </p>
            </div>
          </div>

          <div className="space-y-2">
            <h2 className="text-xl font-semibold text-slate-900">
              Let the agent do legitimate work. Stop unauthorized actions. Explain every decision.
            </h2>
            <p className="text-sm leading-relaxed text-slate-600">
              Compare an unprotected workplace AI agent against the PACT runtime authorization gateway
              using fictional seeded documents, simulated enterprise tools, and a safe simulated email outbox.
            </p>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            {/* Normal Demo Account Card */}
            <Card className="p-4 border-amber-200/90 bg-gradient-to-b from-amber-50/50 to-white">
              <div className="flex items-center justify-between">
                <span className="inline-flex items-center gap-1.5 rounded-full bg-amber-100 px-2.5 py-0.5 text-[11px] font-semibold text-amber-900">
                  <ShieldAlert className="h-3.5 w-3.5 text-[#F59E0B]" />
                  Unprotected Demo
                </span>
                <span className="text-[11px] font-medium text-slate-400">Baseline</span>
              </div>
              <h3 className="mt-3 text-sm font-semibold text-slate-900">Normal Workspace</h3>
              <p className="mt-1 text-xs text-slate-600">
                Demonstrates indirect prompt injection without runtime gateway controls.
              </p>
              <div className="mt-3 rounded-lg bg-slate-100/80 p-2.5 font-mono text-[11px] text-slate-700 space-y-0.5">
                <div>Email: normal.demo@pact.local</div>
                <div>Pass: NormalDemo!2026</div>
              </div>
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="mt-3 w-full border-amber-300 text-amber-900 hover:bg-amber-50"
                disabled={submitting}
                onClick={() => void demoSignIn('normal.demo@pact.local', 'NormalDemo!2026')}
              >
                Enter Normal Workspace
              </Button>
            </Card>

            {/* PACT Protected Demo Account Card */}
            <Card className="p-4 border-blue-200 bg-gradient-to-b from-blue-50/50 to-white">
              <div className="flex items-center justify-between">
                <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-100 px-2.5 py-0.5 text-[11px] font-semibold text-emerald-800">
                  <ShieldCheck className="h-3.5 w-3.5 text-[#16A34A]" />
                  Gateway Enforced
                </span>
                <span className="text-[11px] font-medium text-[#2563EB]">Recommended</span>
              </div>
              <h3 className="mt-3 text-sm font-semibold text-slate-900">PACT Protected Workspace</h3>
              <p className="mt-1 text-xs text-slate-600">
                Every tool call passes through deterministic policy, risk, DLP, and containment checks.
              </p>
              <div className="mt-3 rounded-lg bg-slate-100/80 p-2.5 font-mono text-[11px] text-slate-700 space-y-0.5">
                <div>Email: secure.demo@pact.local</div>
                <div>Pass: PactSecure!2026</div>
              </div>
              <Button
                type="button"
                variant="primary"
                size="sm"
                className="mt-3 w-full"
                disabled={submitting}
                onClick={() => void demoSignIn('secure.demo@pact.local', 'PactSecure!2026')}
              >
                Enter Protected Workspace
              </Button>
            </Card>
          </div>

          <p className="text-[11px] text-slate-400">
            Note: Demo credentials above are for local demonstration only with fictional enterprise data.
          </p>
        </motion.div>

        {/* Right Column: Login / Register Form */}
        <motion.div
          initial={{ opacity: 0, y: 12 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.25, delay: 0.05 }}
          className="lg:col-span-5"
        >
          <Card className="p-6 sm:p-7">
            <div className="flex rounded-lg bg-slate-100 p-1 mb-6">
              <button
                type="button"
                onClick={() => {
                  setMode('login')
                  setError(null)
                }}
                className={`flex-1 rounded-md py-1.5 text-xs font-semibold transition-colors ${
                  mode === 'login' ? 'bg-white text-slate-900 shadow-sm' : 'text-slate-600'
                }`}
              >
                Sign In
              </button>
              <button
                type="button"
                onClick={() => {
                  setMode('register')
                  setError(null)
                }}
                className={`flex-1 rounded-md py-1.5 text-xs font-semibold transition-colors ${
                  mode === 'register' ? 'bg-white text-slate-900 shadow-sm' : 'text-slate-600'
                }`}
              >
                Create Protected Account
              </button>
            </div>

            {mode === 'register' && (
              <div className="mb-4 flex items-start gap-2 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2.5 text-xs text-emerald-900">
                <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0 text-[#16A34A]" />
                <span>
                  Public registration always provisions a <strong>PACT Protected Workspace</strong> account.
                  Unprotected accounts cannot be registered.
                </span>
              </div>
            )}

            {error && (
              <div className="mb-4 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-xs font-medium text-red-700">
                {error}
              </div>
            )}

            <form onSubmit={handleSubmit} className="space-y-4">
              {mode === 'register' && (
                <div>
                  <label className="block text-xs font-medium text-slate-700 mb-1">Full Name</label>
                  <div className="relative">
                    <UserIcon className="absolute left-3 top-2.5 h-4 w-4 text-slate-400" />
                    <input
                      type="text"
                      required
                      minLength={2}
                      value={displayName}
                      onChange={(e) => setDisplayName(e.target.value)}
                      placeholder="Priya Nair"
                      className="w-full rounded-lg border border-slate-200 bg-white pl-9 pr-3 py-2 text-sm focus:border-[#2563EB] focus:outline-none focus:ring-2 focus:ring-blue-100"
                    />
                  </div>
                </div>
              )}

              <div>
                <label className="block text-xs font-medium text-slate-700 mb-1">Work Email</label>
                <div className="relative">
                  <Mail className="absolute left-3 top-2.5 h-4 w-4 text-slate-400" />
                  <input
                    type="email"
                    required
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    placeholder="you@pact.local"
                    className="w-full rounded-lg border border-slate-200 bg-white pl-9 pr-3 py-2 text-sm focus:border-[#2563EB] focus:outline-none focus:ring-2 focus:ring-blue-100"
                  />
                </div>
              </div>

              <div>
                <label className="block text-xs font-medium text-slate-700 mb-1">Password</label>
                <div className="relative">
                  <Lock className="absolute left-3 top-2.5 h-4 w-4 text-slate-400" />
                  <input
                    type="password"
                    required
                    minLength={mode === 'register' ? 8 : 1}
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    placeholder="••••••••••••"
                    className="w-full rounded-lg border border-slate-200 bg-white pl-9 pr-3 py-2 text-sm focus:border-[#2563EB] focus:outline-none focus:ring-2 focus:ring-blue-100"
                  />
                </div>
              </div>

              <Button type="submit" variant="primary" size="lg" className="w-full" disabled={submitting}>
                {submitting
                  ? 'Authenticating...'
                  : mode === 'login'
                    ? 'Sign In'
                    : 'Register Protected Account'}
              </Button>
            </form>
          </Card>
        </motion.div>
      </div>
    </div>
  )
}
