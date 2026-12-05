import React, { createContext, useCallback, useContext, useEffect, useState } from 'react'
import { api, getStoredToken, setStoredToken, subscribeSSE } from '@/lib/api'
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
  refreshNotifications: () => Promise<void>
  refreshConversations: () => Promise<void>
  refreshWorkspace: () => Promise<void>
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

  const refreshNotifications = useCallback(async () => {
    try {
      const res = await api.listNotifications()
      setNotifications(res.items)
      setUnreadCount(res.unread_count)
    } catch {
      // ignore if unauthenticated
    }
  }, [])

  const refreshConversations = useCallback(async () => {
    try {
      const list = await api.listConversations()
      setConversations(list)
    } catch {
      // ignore if unauthenticated
    }
  }, [])

  const refreshWorkspace = useCallback(async () => {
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
      await Promise.all([refreshWorkspace(), refreshNotifications(), refreshConversations()])
    } catch {
      if (getStoredToken()) {
        setStoredToken(null)
      }
      setUser(null)
    } finally {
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
      void refreshNotifications()
      void refreshConversations()
    })
    return () => unsubscribe()
  }, [user, refreshNotifications, refreshConversations])

  const login = async (email: string, password: string) => {
    const res = await api.login(email, password)
    setStoredToken(res.access_token)
    setUser(res.user)
    if (res.llm_status) setLlmStatus(res.llm_status)
    await Promise.all([refreshWorkspace(), refreshNotifications(), refreshConversations()])
  }

  const register = async (email: string, password: string, displayName: string, role: string) => {
    const res = await api.register(email, password, displayName, role)
    setStoredToken(res.access_token)
    setUser(res.user)
    if (res.llm_status) setLlmStatus(res.llm_status)
    await Promise.all([refreshWorkspace(), refreshNotifications(), refreshConversations()])
  }

  const confirmRole = async (role: string) => {
    const res = await api.confirmOnboardingRole(role)
    setStoredToken(res.access_token)
    setUser(res.user)
    if (res.llm_status) setLlmStatus(res.llm_status)
    await Promise.all([refreshWorkspace(), refreshNotifications(), refreshConversations()])
  }

  const logout = async () => {
    try {
      await api.logout()
    } finally {
      setStoredToken(null)
      setUser(null)
      setWorkspaceData(null)
      setConversations([])
      setNotifications([])
      setUnreadCount(0)
    }
  }

  const markRead = async (id: string) => {
    await api.markNotificationRead(id)
    await refreshNotifications()
  }

  const markAllRead = async () => {
    await api.markAllNotificationsRead()
    await refreshNotifications()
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
