import React, { useMemo, useState } from 'react'
import { NavLink, Outlet, useNavigate, useParams } from 'react-router-dom'
import {
  Bell,
  Check,
  CheckCheck,
  ChevronRight,
  Clock,
  Cpu,
  Edit3,
  FileSearch,
  KeyRound,
  LogOut,
  BookOpen,
  Menu,
  MessageSquare,
  Pin,
  Plug,
  Plus,
  ScrollText,
  Settings,
  Shield,
  ShieldCheck,
  Trash2,
  Users,
  X,
} from 'lucide-react'
import { useAuth } from '@/contexts/AuthContext'
import { api } from '@/lib/api'
import { EnvironmentBanner, RoleBadge } from '@/components/ui/primitives'
import { cn, formatTime } from '@/lib/utils'
import type { ConversationSummary } from '@/types'

function groupConversations(items: ConversationSummary[]) {
  const now = new Date()
  const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime()
  const startOfYesterday = startOfToday - 86400000

  const pinned: ConversationSummary[] = []
  const today: ConversationSummary[] = []
  const yesterday: ConversationSummary[] = []
  const earlier: ConversationSummary[] = []

  for (const c of items) {
    if (c.pinned) {
      pinned.push(c)
      continue
    }
    const ts = new Date(c.updated_at).getTime()
    if (ts >= startOfToday) today.push(c)
    else if (ts >= startOfYesterday) yesterday.push(c)
    else earlier.push(c)
  }

  return [
    { label: 'Pinned', items: pinned },
    { label: 'Today', items: today },
    { label: 'Yesterday', items: yesterday },
    { label: 'Earlier', items: earlier },
  ].filter((g) => g.items.length > 0)
}

export function Layout() {
  const {
    user,
    llmStatus,
    workspaceData,
    conversations,
    notifications,
    unreadCount,
    logout,
    markRead,
    markAllRead,
    refreshConversations,
    setConversations,
  } = useAuth()
  const [bellOpen, setBellOpen] = useState(false)
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false)
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false)
  const [searchQuery, setSearchQuery] = useState('')
  const [editingConvId, setEditingConvId] = useState<string | null>(null)
  const [editingTitle, setEditingTitle] = useState('')
  const navigate = useNavigate()
  const { conversationId } = useParams<{ conversationId?: string }>()

  const filteredConvs = useMemo(() => {
    const q = searchQuery.trim().toLowerCase()
    if (!q) return conversations
    return conversations.filter((c) => c.title.toLowerCase().includes(q))
  }, [conversations, searchQuery])

  const groupedConvs = useMemo(() => groupConversations(filteredConvs), [filteredConvs])

  if (!user) return null

  const pendingShareCount = workspaceData?.pending_incoming_shares || 0

  const handleRenameSave = async (convId: string) => {
    const nextTitle = editingTitle.trim()
    if (!nextTitle) {
      setEditingConvId(null)
      return
    }
    setEditingConvId(null)
    setConversations((prev) => prev.map((c) => (c.id === convId ? { ...c, title: nextTitle } : c)))
    try {
      await api.updateConversation(convId, { title: nextTitle })
    } finally {
      void refreshConversations(true)
    }
  }

  const handleTogglePin = async (conv: ConversationSummary, e: React.MouseEvent) => {
    e.preventDefault()
    e.stopPropagation()
    const nextPinned = !conv.pinned
    setConversations((prev) => prev.map((c) => (c.id === conv.id ? { ...c, pinned: nextPinned } : c)))
    try {
      await api.updateConversation(conv.id, { pinned: nextPinned })
    } finally {
      void refreshConversations(true)
    }
  }

  const handleDeleteConv = async (convId: string, e: React.MouseEvent) => {
    e.preventDefault()
    e.stopPropagation()
    setConversations((prev) => prev.filter((c) => c.id !== convId))
    if (conversationId === convId) {
      navigate('/')
    }
    try {
      await api.deleteConversation(convId)
    } finally {
      void refreshConversations(true)
    }
  }

  const featureLinks = [
    {
      to: '/knowledge',
      label: 'Knowledge Bases',
      icon: BookOpen,
      badge:
        workspaceData && (workspaceData.knowledge_bases_count || 0) > 0
          ? String(workspaceData.knowledge_bases_count)
          : undefined,
      badgeTone: 'bg-indigo-100 text-indigo-700',
    },
    {
      to: '/connectors',
      label: 'Connectors',
      icon: Plug,
      badge: workspaceData?.google_connected ? 'Live' : undefined,
      badgeTone: 'bg-emerald-100 text-emerald-700',
    },
    {
      to: '/mcp-gateway',
      label: 'MCP Gateway',
      icon: ShieldCheck,
    },
    {
      to: '/access',
      label: 'Access & Sharing',
      icon: Users,
      badge: pendingShareCount > 0 ? String(pendingShareCount) : undefined,
      badgeTone: 'bg-amber-100 text-amber-800',
    },
    {
      to: '/automations',
      label: 'Automations',
      icon: Clock,
      badge:
        workspaceData && workspaceData.active_automations_count > 0
          ? String(workspaceData.active_automations_count)
          : undefined,
      badgeTone: 'bg-blue-100 text-blue-700',
    },
  ]

  const securityLinks = [
    { to: '/security', label: 'Security Center', icon: Shield },
    { to: '/policies', label: 'Policies', icon: FileSearch },
    { to: '/audit', label: 'Audit Logs', icon: ScrollText },
  ]

  const sidebarContent = (
    <div className="flex h-full flex-col bg-slate-50/90 border-r border-slate-200">
      {/* Sidebar Top: Brand + New Chat */}
      <div className="p-3 border-b border-slate-200/80 space-y-2.5 bg-white">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-[#2563EB] text-white shadow-sm">
              <ShieldCheck className="h-4.5 w-4.5" />
            </div>
            <div>
              <div className="text-sm font-bold tracking-tight text-slate-900">PACT</div>
              <div className="text-[10px] text-slate-400">4D Protected Agent</div>
            </div>
          </div>
          <div className="flex items-center gap-1">
            <button
              type="button"
              onClick={() => setSidebarCollapsed(true)}
              className="hidden lg:inline-flex rounded-lg p-1.5 text-slate-500 hover:bg-slate-100 hover:text-slate-800 transition-colors"
              aria-label="Collapse sidebar"
              title="Collapse sidebar"
            >
              <Menu className="h-4 w-4" />
            </button>
            <button
              type="button"
              onClick={() => setMobileMenuOpen(false)}
              className="lg:hidden rounded-lg p-1.5 text-slate-500 hover:bg-slate-100"
              aria-label="Close sidebar"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        <button
          type="button"
          onClick={() => {
            setMobileMenuOpen(false)
            navigate('/')
          }}
          className="flex w-full items-center justify-center gap-2 rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs font-semibold text-slate-800 shadow-sm hover:bg-slate-50 transition-colors"
        >
          <Plus className="h-4 w-4 text-[#2563EB]" />
          New Agent Chat
        </button>
      </div>

      {/* Scrollable Middle: Conversation History + V2 Features */}
      <div className="flex-1 overflow-y-auto px-2.5 py-3 space-y-5">
        {/* Conversation History */}
        <div className="space-y-2">
          <div className="px-1.5">
            <input
              type="text"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Search chats..."
              className="w-full rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-700 placeholder:text-slate-400 focus:border-[#2563EB] focus:outline-none"
            />
          </div>

          {groupedConvs.length === 0 ? (
            <div className="px-2 py-3 text-[11px] text-slate-400">
              No chats yet. Start a prompt to create your first thread.
            </div>
          ) : (
            <div className="space-y-3">
              {groupedConvs.map((group) => (
                <div key={group.label}>
                  <div className="px-2 pb-1 text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                    {group.label}
                  </div>
                  <div className="space-y-0.5">
                    {group.items.map((c) => {
                      const active = conversationId === c.id
                      return (
                        <div key={c.id} className="group relative">
                          {editingConvId === c.id ? (
                            <div className="flex items-center gap-1 px-1.5 py-1">
                              <input
                                type="text"
                                value={editingTitle}
                                autoFocus
                                onChange={(e) => setEditingTitle(e.target.value)}
                                onKeyDown={(e) => {
                                  if (e.key === 'Enter') void handleRenameSave(c.id)
                                  if (e.key === 'Escape') setEditingConvId(null)
                                }}
                                className="flex-1 rounded border border-blue-300 bg-white px-2 py-1 text-xs"
                              />
                              <button
                                type="button"
                                onClick={() => void handleRenameSave(c.id)}
                                className="rounded p-1 text-emerald-600 hover:bg-emerald-50"
                              >
                                <Check className="h-3.5 w-3.5" />
                              </button>
                            </div>
                          ) : (
                            <NavLink
                              to={`/c/${c.id}`}
                              onClick={() => setMobileMenuOpen(false)}
                              className={cn(
                                'flex items-center gap-2 rounded-lg px-2.5 py-2 text-xs transition-colors pr-14',
                                active
                                  ? 'bg-blue-50 text-[#2563EB] font-semibold'
                                  : 'text-slate-700 hover:bg-slate-200/60',
                              )}
                            >
                              <MessageSquare className="h-3.5 w-3.5 shrink-0 opacity-70" />
                              <span className="truncate">{c.title}</span>
                            </NavLink>
                          )}

                          {editingConvId !== c.id && (
                            <div className="absolute right-1.5 top-1/2 -translate-y-1/2 hidden group-hover:flex items-center gap-0.5 bg-slate-100/95 rounded px-0.5">
                              <button
                                type="button"
                                title={c.pinned ? 'Unpin' : 'Pin'}
                                onClick={(e) => void handleTogglePin(c, e)}
                                className="p-1 text-slate-400 hover:text-slate-800"
                              >
                                <Pin className={cn('h-3 w-3', c.pinned && 'text-[#2563EB]')} />
                              </button>
                              <button
                                type="button"
                                title="Rename"
                                onClick={(e) => {
                                  e.preventDefault()
                                  e.stopPropagation()
                                  setEditingConvId(c.id)
                                  setEditingTitle(c.title)
                                }}
                                className="p-1 text-slate-400 hover:text-slate-800"
                              >
                                <Edit3 className="h-3 w-3" />
                              </button>
                              <button
                                type="button"
                                title="Delete"
                                onClick={(e) => void handleDeleteConv(c.id, e)}
                                className="p-1 text-slate-400 hover:text-red-600"
                              >
                                <Trash2 className="h-3 w-3" />
                              </button>
                            </div>
                          )}
                        </div>
                      )
                    })}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* V2 Workspace Sections */}
        <div className="space-y-1 pt-2 border-t border-slate-200/80">
          <div className="px-2 pb-1 text-[10px] font-semibold uppercase tracking-wider text-slate-400">
            Workspace &amp; Access
          </div>
          {featureLinks.map(({ to, label, icon: Icon, badge, badgeTone }) => (
            <NavLink
              key={to}
              to={to}
              onClick={() => setMobileMenuOpen(false)}
              className={({ isActive }) =>
                cn(
                  'flex items-center justify-between rounded-lg px-2.5 py-2 text-xs font-medium transition-colors',
                  isActive
                    ? 'bg-blue-50 text-[#2563EB]'
                    : 'text-slate-700 hover:bg-slate-200/60',
                )
              }
            >
              <span className="flex items-center gap-2.5">
                <Icon className="h-4 w-4 shrink-0" />
                <span>{label}</span>
              </span>
              {badge && (
                <span className={cn('rounded-full px-1.5 py-0.5 text-[10px] font-semibold', badgeTone)}>
                  {badge}
                </span>
              )}
            </NavLink>
          ))}
        </div>

        {/* Security & Governance */}
        <div className="space-y-1 pt-2 border-t border-slate-200/80">
          <div className="px-2 pb-1 text-[10px] font-semibold uppercase tracking-wider text-slate-400">
            Security &amp; Audit
          </div>
          {securityLinks.map(({ to, label, icon: Icon }) => (
            <NavLink
              key={to}
              to={to}
              onClick={() => setMobileMenuOpen(false)}
              className={({ isActive }) =>
                cn(
                  'flex items-center gap-2.5 rounded-lg px-2.5 py-2 text-xs font-medium transition-colors',
                  isActive
                    ? 'bg-blue-50 text-[#2563EB]'
                    : 'text-slate-700 hover:bg-slate-200/60',
                )
              }
            >
              <Icon className="h-4 w-4 shrink-0" />
              <span>{label}</span>
            </NavLink>
          ))}
        </div>
      </div>

      {/* Bottom Profile & Settings Footer */}
      <div className="border-t border-slate-200 bg-white p-3 space-y-2.5">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2.5 min-w-0">
            {user.avatar_url ? (
              <img src={user.avatar_url} alt={user.display_name} className="h-8 w-8 rounded-full object-cover" />
            ) : (
              <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-slate-800 text-xs font-bold text-white">
                {user.display_name.slice(0, 2).toUpperCase()}
              </div>
            )}
            <div className="min-w-0">
              <div className="truncate text-xs font-semibold text-slate-900">{user.display_name}</div>
              <div className="truncate text-[10px] text-slate-500">{user.email}</div>
            </div>
          </div>
          <button
            type="button"
            onClick={() => void logout()}
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-800"
            title="Sign out"
          >
            <LogOut className="h-4 w-4" />
          </button>
        </div>

        <div className="flex items-center justify-between gap-2">
          <RoleBadge role={user.role} />
          <NavLink
            to="/settings"
            onClick={() => setMobileMenuOpen(false)}
            className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-[11px] font-medium text-slate-600 hover:bg-slate-100"
          >
            <Settings className="h-3.5 w-3.5" /> Settings
          </NavLink>
        </div>
      </div>
    </div>
  )

  return (
    <div className="h-screen w-full overflow-hidden bg-[#F8FAFC] text-slate-900 flex">
      {/* Desktop Sidebar */}
      <div className="relative hidden lg:flex h-full shrink-0">
        <aside
          className={cn(
            'h-full overflow-hidden transition-all duration-300 ease-in-out',
            sidebarCollapsed ? 'w-0' : 'w-72',
          )}
        >
          <div className="h-full w-72">{sidebarContent}</div>
        </aside>

        {sidebarCollapsed && (
          <button
            type="button"
            onClick={() => setSidebarCollapsed(false)}
            aria-label="Open sidebar"
            title="Open sidebar"
            className="group absolute left-0 top-1/2 -translate-y-1/2 z-30 flex h-12 w-6 items-center justify-center rounded-r-xl border border-l-0 border-slate-200 bg-white/95 text-slate-500 shadow-md backdrop-blur-sm transition-all hover:w-7 hover:border-blue-200 hover:bg-blue-50 hover:text-[#2563EB]"
          >
            <ChevronRight className="h-4 w-4 transition-transform group-hover:translate-x-0.5" />
          </button>
        )}
      </div>

      {/* Mobile Drawer */}
      {mobileMenuOpen && (
        <div className="fixed inset-0 z-50 flex lg:hidden">
          <div className="fixed inset-0 bg-slate-900/40" onClick={() => setMobileMenuOpen(false)} />
          <aside className="relative z-10 w-72 max-w-[85vw] h-full bg-white shadow-2xl">
            {sidebarContent}
          </aside>
        </div>
      )}

      {/* Right Workspace Column */}
      <div className="flex-1 flex flex-col min-w-0 h-full">
        {/* Compact Top Bar */}
        <header className="h-14 shrink-0 border-b border-slate-200 bg-white/95 backdrop-blur px-4 flex items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <button
              type="button"
              onClick={() => setMobileMenuOpen(true)}
              className="lg:hidden rounded-lg p-2 text-slate-600 hover:bg-slate-100"
              aria-label="Open menu"
            >
              <Menu className="h-5 w-5" />
            </button>
            <EnvironmentBanner compact />
            {llmStatus && (
              <div
                className="hidden sm:inline-flex items-center gap-1.5 rounded-full border border-slate-200 bg-slate-50 px-2.5 py-1 text-xs text-slate-600"
                title={`Primary: ${llmStatus.configured_provider} | Fallback: ${llmStatus.fallback_provider}`}
              >
                <Cpu className="h-3.5 w-3.5 text-[#4F46E5]" />
                <span>
                  {llmStatus.active_mode === 'ollama'
                    ? `Ollama (${llmStatus.ollama_model})`
                    : llmStatus.active_mode === 'gemini'
                      ? `Gemini (${llmStatus.gemini_model})`
                      : llmStatus.active_mode === 'openai'
                        ? `OpenAI (${llmStatus.openai_model})`
                        : 'Intent Engine'}
                </span>
              </div>
            )}
          </div>

          <div className="flex items-center gap-2">
            {workspaceData && !workspaceData.google_connected && (
              <button
                type="button"
                onClick={() => navigate('/connectors')}
                className="hidden md:inline-flex items-center gap-1.5 rounded-full border border-blue-200 bg-blue-50 px-2.5 py-1 text-xs font-medium text-[#2563EB] hover:bg-blue-100"
              >
                <KeyRound className="h-3.5 w-3.5" />
                Connect Google
              </button>
            )}

            {/* Notifications Bell */}
            <div className="relative">
              <button
                type="button"
                onClick={() => setBellOpen((prev) => !prev)}
                className="relative rounded-lg border border-slate-200 bg-white p-2 text-slate-600 hover:bg-slate-50"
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
                            else if (n.title.toLowerCase().includes('access request')) navigate('/access')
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
          </div>
        </header>

        {/* Main Scrollable / Chat Outlet */}
        <main className="flex-1 overflow-y-auto">
          <Outlet />
        </main>
      </div>
    </div>
  )
}
