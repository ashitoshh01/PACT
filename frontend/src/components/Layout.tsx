import React, { useState } from 'react'
import { NavLink, Outlet, useNavigate } from 'react-router-dom'
import {
  Activity,
  Bell,
  Bot,
  CheckCheck,
  Cpu,
  FileSearch,
  GitBranch,
  LayoutDashboard,
  ListChecks,
  LogOut,
  ScrollText,
  Settings,
  Shield,
  ShieldCheck,
  Swords,
} from 'lucide-react'
import { useAuth } from '@/contexts/AuthContext'
import { EnvironmentBanner } from '@/components/ui/primitives'
import { cn, formatTime } from '@/lib/utils'

const NAV_ITEMS = [
  { to: '/overview', label: 'Overview', icon: LayoutDashboard },
  { to: '/workspace', label: 'Agent Workspace', icon: Bot },
  { to: '/tasks', label: 'Tasks', icon: ListChecks },
  { to: '/activity', label: 'Activity & Outbox', icon: Activity },
  { to: '/security', label: 'Security Center', icon: Shield },
  { to: '/attacks', label: 'Attack Explorer', icon: GitBranch },
  { to: '/redteam', label: 'Red-Team Lab', icon: Swords },
  { to: '/policies', label: 'Policies', icon: FileSearch },
  { to: '/audit', label: 'Audit Logs', icon: ScrollText },
  { to: '/settings', label: 'Settings', icon: Settings },
]

export function Layout() {
  const { user, llmStatus, notifications, unreadCount, logout, markRead, markAllRead } = useAuth()
  const [bellOpen, setBellOpen] = useState(false)
  const navigate = useNavigate()

  if (!user) return null

  return (
    <div className="min-h-screen bg-[#F8FAFC] text-slate-900 flex flex-col">
      {/* Top Header */}
      <header className="sticky top-0 z-30 border-b border-slate-200 bg-white/95 backdrop-blur">
        <div className="flex h-16 items-center justify-between px-4 lg:px-6">
          <div className="flex items-center gap-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-[#2563EB] text-white shadow-sm">
              <ShieldCheck className="h-5 w-5" />
            </div>
            <div>
              <div className="flex items-center gap-2">
                <span className="text-base font-bold tracking-tight text-slate-900">PACT</span>
                <span className="hidden text-xs text-slate-400 sm:inline">
                  Policy-Aware Control &amp; Trust for AI Agents
                </span>
              </div>
            </div>
          </div>

          <div className="flex items-center gap-3">
            <EnvironmentBanner protectedMode={user.protection_enabled} compact />

            {llmStatus && (
              <div
                className="hidden md:inline-flex items-center gap-1.5 rounded-full border border-slate-200 bg-slate-50 px-2.5 py-1 text-xs text-slate-600"
                title={`Configured LLM provider: ${llmStatus.configured_provider}`}
              >
                <Cpu className="h-3.5 w-3.5 text-[#4F46E5]" />
                <span>
                  {llmStatus.active_mode === 'openai'
                    ? `OpenAI (${llmStatus.openai_model || llmStatus.active_model || 'gpt-4o-mini'})`
                    : llmStatus.active_mode === 'ollama'
                      ? `Ollama (${llmStatus.ollama_model})`
                      : 'Deterministic Demo Mode'}
                </span>
              </div>
            )}

            {/* Notifications Bell */}
            <div className="relative">
              <button
                type="button"
                onClick={() => setBellOpen((prev) => !prev)}
                className="relative rounded-lg border border-slate-200 bg-white p-2 text-slate-600 hover:bg-slate-50 hover:text-slate-900"
                aria-label="Notifications"
              >
                <Bell className="h-4 w-4" />
                {unreadCount > 0 && (
                  <span className="absolute -right-1 -top-1 flex h-4 min-w-[16px] items-center justify-center rounded-full bg-[#DC2626] px-1 text-[10px] font-bold text-white">
                    {unreadCount > 9 ? '9+' : unreadCount}
                  </span>
                )}
              </button>

              {bellOpen && (
                <div className="absolute right-0 mt-2 w-80 sm:w-96 rounded-xl border border-slate-200 bg-white shadow-xl z-50">
                  <div className="flex items-center justify-between border-b border-slate-100 px-4 py-3">
                    <span className="text-xs font-semibold text-slate-900">
                      Notifications ({unreadCount} unread)
                    </span>
                    <button
                      type="button"
                      onClick={() => void markAllRead()}
                      className="inline-flex items-center gap-1 text-[11px] font-medium text-[#2563EB] hover:underline"
                    >
                      <CheckCheck className="h-3.5 w-3.5" />
                      Mark all read
                    </button>
                  </div>
                  <div className="max-h-80 overflow-y-auto divide-y divide-slate-100">
                    {notifications.length === 0 ? (
                      <div className="px-4 py-6 text-center text-xs text-slate-500">
                        No notifications yet.
                      </div>
                    ) : (
                      notifications.slice(0, 12).map((n) => (
                        <button
                          key={n.id}
                          type="button"
                          onClick={() => {
                            void markRead(n.id)
                            setBellOpen(false)
                            if (n.task_id) navigate(`/tasks/${n.task_id}`)
                          }}
                          className={cn(
                            'w-full text-left px-4 py-3 hover:bg-slate-50 transition-colors',
                            !n.read_at && 'bg-blue-50/40',
                          )}
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="text-xs font-semibold text-slate-900 truncate">
                              {n.title}
                            </span>
                            <span className="text-[10px] text-slate-400 shrink-0">
                              {formatTime(n.created_at)}
                            </span>
                          </div>
                          <p className="mt-0.5 text-xs text-slate-600 line-clamp-2">{n.message}</p>
                        </button>
                      ))
                    )}
                  </div>
                </div>
              )}
            </div>

            {/* User & Logout */}
            <div className="hidden sm:flex items-center gap-2 border-l border-slate-200 pl-3">
              <div className="text-right">
                <div className="text-xs font-semibold text-slate-900">{user.display_name}</div>
                <div className="text-[11px] text-slate-500">{user.email}</div>
              </div>
              <button
                type="button"
                onClick={() => void logout()}
                className="rounded-lg p-2 text-slate-500 hover:bg-slate-100 hover:text-slate-900"
                title="Sign out"
              >
                <LogOut className="h-4 w-4" />
              </button>
            </div>
          </div>
        </div>

        {/* Unprotected Warning Strip for Normal Workspace */}
        {!user.protection_enabled && (
          <div className="border-t border-amber-200 bg-amber-50 px-4 py-1.5 text-center text-xs font-medium text-amber-900">
            Controlled Educational Simulation: Runtime PACT Security Gateway is disabled in Normal Workspace. Fictional data and simulated outbox only.
          </div>
        )}
      </header>

      <div className="flex flex-1">
        {/* Sidebar */}
        <aside className="hidden md:flex w-60 shrink-0 flex-col border-r border-slate-200 bg-white px-3 py-4">
          <nav className="space-y-1">
            {NAV_ITEMS.map(({ to, label, icon: Icon }) => (
              <NavLink
                key={to}
                to={to}
                className={({ isActive }) =>
                  cn(
                    'flex items-center gap-2.5 rounded-lg px-3 py-2 text-sm font-medium transition-colors',
                    isActive
                      ? 'bg-blue-50 text-[#2563EB]'
                      : 'text-slate-600 hover:bg-slate-50 hover:text-slate-900',
                  )
                }
              >
                <Icon className="h-4 w-4 shrink-0" />
                <span>{label}</span>
              </NavLink>
            ))}
          </nav>

          <div className="mt-auto rounded-xl border border-slate-200 bg-slate-50 p-3.5 text-xs">
            <div className="font-semibold text-slate-800">Security Invariant</div>
            <p className="mt-1 leading-relaxed text-slate-500">
              {user.protection_enabled
                ? 'Every agent tool action requires deterministic PactGateway authorization before execution.'
                : 'Unprotected mode executes tools directly so you can observe indirect prompt-injection risk.'}
            </p>
          </div>
        </aside>

        {/* Main View */}
        <main className="flex-1 overflow-x-hidden p-4 sm:p-6 lg:p-8">
          <div className="mx-auto max-w-7xl">
            <Outlet />
          </div>
        </main>
      </div>
    </div>
  )
}
