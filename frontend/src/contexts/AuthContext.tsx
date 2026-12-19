import React, { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react'
import { api, clearApiCache, getStoredToken, invalidateApiCache, setStoredToken, subscribeSSE } from '@/lib/api'
import type {
  ConversationSummary,
  LLMStatus,
  NotificationItem,
  TaskEvent,
  User,
  WorkspaceData,
} from '@/types'

interface AuthContextValue {
  user: User | null
  llmStatus: LLMStatus | null
  workspaceData: WorkspaceData | null
  conversations: ConversationSummary[]
  loading: boolean
  notifications: NotificationItem[]
  unreadCount: number
  lastWorkspaceEvent: TaskEvent | null
  login: (email: string, password: string) => Promise<void>
  register: (email: string, password: string, displayName: string, role: string) => Promise<void>
  confirmRole: (role: string) => Promise<void>
  logout: () => Promise<void>
  refreshNotifications: (force?: boolean) => Promise<void>
  refreshConversations: (force?: boolean) => Promise<void>
  refreshWorkspace: (force?: boolean) => Promise<void>
  setConversations: React.Dispatch<React.SetStateAction<ConversationSummary[]>>
  markRead: (id: string) => Promise<void>
  markAllRead: () => Promise<void>
}

const AuthContext = createContext<AuthContextValue | null>(null)

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<User | null>(null)
  const [llmStatus, setLlmStatus] = useState<LLMStatus | null>(null)
  const [workspaceData, setWorkspaceData] = useState<WorkspaceData | null>(null)
  const [conversations, setConversations] = useState<ConversationSummary[]>([])
  const [loading, setLoading] = useState(true)
  const [notifications, setNotifications] = useState<NotificationItem[]>([])
  const [unreadCount, setUnreadCount] = useState(0)
  const [lastWorkspaceEvent, setLastWorkspaceEvent] = useState<TaskEvent | null>(null)

  const sseRefreshTimerRef = useRef<number | null>(null)

  const refreshNotifications = useCallback(async (force = false) => {
    if (force) invalidateApiCache(['/notifications'])
    try {
      const res = await api.listNotifications()
      setNotifications(res.items)
      setUnreadCount(res.unread_count)
    } catch {
      // ignore if unauthenticated
    }
  }, [])

  const refreshConversations = useCallback(async (force = false) => {
    if (force) invalidateApiCache(['/conversations'])
    try {
      const list = await api.listConversations()
      setConversations(list)
    } catch {
      // ignore if unauthenticated
    }
  }, [])

  const refreshWorkspace = useCallback(async (force = false) => {
    if (force) invalidateApiCache(['/workspace/data'])
    try {
      const ws = await api.getWorkspaceData()
      setWorkspaceData(ws)
      setLlmStatus(ws.llm_status)
    } catch {
      // ignore
    }
  }, [])

  const bootstrap = useCallback(async () => {
    try {
      const me = await api.me()
      setUser(me)
      setLoading(false)
      // Hydrate secondary workspace data in the background without blocking UI render
      void Promise.all([refreshWorkspace(), refreshNotifications(), refreshConversations()])
    } catch {
      if (getStoredToken()) {
        setStoredToken(null)
      }
      setUser(null)
      setLoading(false)
    }
  }, [refreshWorkspace, refreshNotifications, refreshConversations])

  useEffect(() => {
    void bootstrap()
  }, [bootstrap])

  useEffect(() => {
    if (!user) return
    const unsubscribe = subscribeSSE('/events/stream', (evt) => {
      setLastWorkspaceEvent(evt)
      if (sseRefreshTimerRef.current !== null) {
        window.clearTimeout(sseRefreshTimerRef.current)
      }
      sseRefreshTimerRef.current = window.setTimeout(() => {
        sseRefreshTimerRef.current = null
        void refreshNotifications(true)
        void refreshConversations(true)
      }, 250)
    })
    return () => {
      if (sseRefreshTimerRef.current !== null) {
        window.clearTimeout(sseRefreshTimerRef.current)
        sseRefreshTimerRef.current = null
      }
      unsubscribe()
    }
  }, [user, refreshNotifications, refreshConversations])

  const login = async (email: string, password: string) => {
    const res = await api.login(email, password)
    setStoredToken(res.access_token)
    setUser(res.user)
    if (res.llm_status) setLlmStatus(res.llm_status)
    void Promise.all([refreshWorkspace(), refreshNotifications(), refreshConversations()])
  }

  const register = async (email: string, password: string, displayName: string, role: string) => {
    const res = await api.register(email, password, displayName, role)
    setStoredToken(res.access_token)
    setUser(res.user)
    if (res.llm_status) setLlmStatus(res.llm_status)
    void Promise.all([refreshWorkspace(), refreshNotifications(), refreshConversations()])
  }

  const confirmRole = async (role: string) => {
    const res = await api.confirmOnboardingRole(role)
    setStoredToken(res.access_token)
    setUser(res.user)
    if (res.llm_status) setLlmStatus(res.llm_status)
    void Promise.all([refreshWorkspace(), refreshNotifications(), refreshConversations()])
  }

  const logout = async () => {
    try {
      await api.logout()
    } finally {
      setStoredToken(null)
      clearApiCache()
      setUser(null)
      setWorkspaceData(null)
      setConversations([])
      setNotifications([])
      setUnreadCount(0)
    }
  }

  const markRead = async (id: string) => {
    const nowIso = new Date().toISOString()
    let decremented = false
    setNotifications((prev) =>
      prev.map((n) => {
        if (n.id === id && !n.read_at) {
          decremented = true
          return { ...n, read_at: nowIso }
        }
        return n
      }),
    )
    if (decremented) setUnreadCount((c) => Math.max(0, c - 1))
    try {
      await api.markNotificationRead(id)
    } catch {
      void refreshNotifications(true)
    }
  }

  const markAllRead = async () => {
    const nowIso = new Date().toISOString()
    setNotifications((prev) => prev.map((n) => (n.read_at ? n : { ...n, read_at: nowIso })))
    setUnreadCount(0)
    try {
      await api.markAllNotificationsRead()
    } catch {
      void refreshNotifications(true)
    }
  }

  return (
    <AuthContext.Provider
      value={{
        user,
        llmStatus,
        workspaceData,
        conversations,
        loading,
        notifications,
        unreadCount,
        lastWorkspaceEvent,
        login,
        register,
        confirmRole,
        logout,
        refreshNotifications,
        refreshConversations,
        refreshWorkspace,
        setConversations,
        markRead,
        markAllRead,
      }}
    >
      {children}
    </AuthContext.Provider>
  )
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext)
  if (!ctx) throw new Error('useAuth must be used inside AuthProvider')
  return ctx
}
