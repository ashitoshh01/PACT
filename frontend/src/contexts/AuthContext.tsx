import React, { createContext, useCallback, useContext, useEffect, useState } from 'react'
import { api, getStoredToken, setStoredToken, subscribeSSE } from '@/lib/api'
import type { LLMStatus, NotificationItem, TaskEvent, User } from '@/types'

interface AuthContextValue {
  user: User | null
  llmStatus: LLMStatus | null
  loading: boolean
  notifications: NotificationItem[]
  unreadCount: number
  lastWorkspaceEvent: TaskEvent | null
  login: (email: string, password: string) => Promise<void>
  register: (email: string, password: string, displayName: string) => Promise<void>
  logout: () => Promise<void>
  refreshNotifications: () => Promise<void>
  markRead: (id: string) => Promise<void>
  markAllRead: () => Promise<void>
}

const AuthContext = createContext<AuthContextValue | null>(null)

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<User | null>(null)
  const [llmStatus, setLlmStatus] = useState<LLMStatus | null>(null)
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

  const bootstrap = useCallback(async () => {
    try {
      const me = await api.me()
      setUser(me)
      const [ws] = await Promise.all([api.getWorkspaceData(), refreshNotifications()])
      setLlmStatus(ws.llm_status)
    } catch {
      if (getStoredToken()) {
        setStoredToken(null)
      }
      setUser(null)
    } finally {
      setLoading(false)
    }
  }, [refreshNotifications])

  useEffect(() => {
    void bootstrap()
  }, [bootstrap])

  useEffect(() => {
    if (!user) return
    const unsubscribe = subscribeSSE('/events/stream', (evt) => {
      setLastWorkspaceEvent(evt)
      void refreshNotifications()
    })
    return () => unsubscribe()
  }, [user, refreshNotifications])

  const login = async (email: string, password: string) => {
    const res = await api.login(email, password)
    setStoredToken(res.access_token)
    setUser(res.user)
    if (res.llm_status) setLlmStatus(res.llm_status)
    await refreshNotifications()
  }

  const register = async (email: string, password: string, displayName: string) => {
    const res = await api.register(email, password, displayName)
    setStoredToken(res.access_token)
    setUser(res.user)
    if (res.llm_status) setLlmStatus(res.llm_status)
    await refreshNotifications()
  }

  const logout = async () => {
    try {
      await api.logout()
    } finally {
      setStoredToken(null)
      setUser(null)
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
        loading,
        notifications,
        unreadCount,
        lastWorkspaceEvent,
        login,
        register,
        logout,
        refreshNotifications,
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
  if (!ctx) throw new Error('useAuth must be used within AuthProvider')
  return ctx
}
