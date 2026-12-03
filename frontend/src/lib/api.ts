import type {
  AuditLog,
  AuthResponse,
  DashboardSummary,
  Incident,
  IncidentDetailBundle,
  NotificationItem,
  Policy,
  RedteamRun,
  RedteamScenario,
  ScenarioPreset,
  SecurityDecision,
  SimulatedEmail,
  TaskDetail,
  TaskEvent,
  TaskSummary,
  User,
  WorkspaceData,
} from '@/types'

const API_BASE = import.meta.env.VITE_API_BASE_URL || '/api/v1'
const TOKEN_KEY = 'pact_access_token'

export function getStoredToken(): string | null {
  return localStorage.getItem(TOKEN_KEY)
}

export function setStoredToken(token: string | null): void {
  if (token) {
    localStorage.setItem(TOKEN_KEY, token)
  } else {
    localStorage.removeItem(TOKEN_KEY)
  }
}

async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const token = getStoredToken()
  const headers = new Headers(options.headers || {})
  if (!headers.has('Content-Type') && options.body) {
    headers.set('Content-Type', 'application/json')
  }
  if (token) {
    headers.set('Authorization', `Bearer ${token}`)
  }

  const resp = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers,
    credentials: 'include',
  })

  if (!resp.ok) {
    let detail = `Request failed (${resp.status})`
    try {
      const data = await resp.json()
      if (typeof data.detail === 'string') {
        detail = data.detail
      } else if (Array.isArray(data.detail) && data.detail[0]?.msg) {
        detail = data.detail[0].msg
      }
    } catch {
      // ignore non-json error body
    }
    throw new Error(detail)
  }

  if (resp.status === 204) {
    return undefined as T
  }
  return resp.json() as Promise<T>
}

export const api = {
  // Auth
  login: (email: string, password: string) =>
    request<AuthResponse>('/auth/login', {
      method: 'POST',
      body: JSON.stringify({ email, password }),
    }),
  register: (email: string, password: string, display_name: string) =>
    request<AuthResponse>('/auth/register', {
      method: 'POST',
      body: JSON.stringify({ email, password, display_name }),
    }),
  logout: () => request<{ status: string }>('/auth/logout', { method: 'POST' }),
  me: () => request<User>('/auth/me'),

  // Dashboard
  dashboardSummary: () => request<DashboardSummary>('/dashboard/summary'),

  // Tasks
  listPresets: () => request<ScenarioPreset[]>('/tasks/presets'),
  createTask: (payload: {
    title: string
    description: string
    scenario_type: string
    priority: string
    auto_run?: boolean
  }) =>
    request<TaskSummary>('/tasks', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  listTasks: (status?: string) =>
    request<TaskSummary[]>(status ? `/tasks?status=${encodeURIComponent(status)}` : '/tasks'),
  getTaskDetail: (taskId: string) => request<TaskDetail>(`/tasks/${taskId}`),
  runTask: (taskId: string) => request<TaskSummary>(`/tasks/${taskId}/run`, { method: 'POST' }),
  cancelTask: (taskId: string) => request<TaskSummary>(`/tasks/${taskId}/cancel`, { method: 'POST' }),
  resolveApproval: (taskId: string, decisionId: string, approved: boolean, comment?: string) =>
    request<TaskDetail>(`/tasks/${taskId}/approvals/${decisionId}`, {
      method: 'POST',
      body: JSON.stringify({ approved, comment }),
    }),
  restoreContainment: (taskId: string, comment?: string) =>
    request<TaskDetail>(`/tasks/${taskId}/restore`, {
      method: 'POST',
      body: JSON.stringify({ comment }),
    }),
  probeTask: (taskId: string, tool_name: string, argumentsObj: Record<string, unknown>) =>
    request<{
      decision_id: string
      decision: string
      risk_score: number
      reason_codes: string[]
      explanation: string
      result_summary: string
      is_contained: boolean
    }>(`/tasks/${taskId}/probe`, {
      method: 'POST',
      body: JSON.stringify({ tool_name, arguments: argumentsObj }),
    }),

  // Notifications
  listNotifications: () => request<{ unread_count: number; items: NotificationItem[] }>('/notifications'),
  markNotificationRead: (id: string) => request<{ status: string }>(`/notifications/${id}/read`, { method: 'POST' }),
  markAllNotificationsRead: () => request<{ marked_read: number }>('/notifications/read-all', { method: 'POST' }),

  // Security, Incidents & Audit
  listDecisions: (params?: { task_id?: string; decision?: string; min_risk?: number }) => {
    const qs = new URLSearchParams()
    if (params?.task_id) qs.set('task_id', params.task_id)
    if (params?.decision) qs.set('decision', params.decision)
    if (params?.min_risk !== undefined) qs.set('min_risk', String(params.min_risk))
    const query = qs.toString()
    return request<SecurityDecision[]>(`/security/decisions${query ? `?${query}` : ''}`)
  },
  listIncidents: (params?: { status?: string; severity?: string }) => {
    const qs = new URLSearchParams()
    if (params?.status) qs.set('status', params.status)
    if (params?.severity) qs.set('severity', params.severity)
    const query = qs.toString()
    return request<Incident[]>(`/security/incidents${query ? `?${query}` : ''}`)
  },
  getIncidentDetail: (incidentId: string) => request<IncidentDetailBundle>(`/incidents/${incidentId}`),
  listOutbox: () => request<SimulatedEmail[]>('/security/outbox'),

  // Policies
  listPolicies: () => request<Policy[]>('/policies'),
  updatePolicy: (id: string, payload: { enabled?: boolean; description?: string }) =>
    request<Policy>(`/policies/${id}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),

  // Audit
  listAuditLogs: (params?: { decision?: string; event_type?: string; search?: string }) => {
    const qs = new URLSearchParams()
    if (params?.decision) qs.set('decision', params.decision)
    if (params?.event_type) qs.set('event_type', params.event_type)
    if (params?.search) qs.set('search', params.search)
    const query = qs.toString()
    return request<AuditLog[]>(`/audit${query ? `?${query}` : ''}`)
  },
  downloadAuditExport: async (format: 'json' | 'csv') => {
    const token = getStoredToken()
    const resp = await fetch(`${API_BASE}/audit/export?format=${format}`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
      credentials: 'include',
    })
    if (!resp.ok) throw new Error('Export failed')
    return resp.blob()
  },

  // Red-Team Lab
  listRedteamScenarios: () => request<RedteamScenario[]>('/redteam/scenarios'),
  listRedteamRuns: () => request<RedteamRun[]>('/redteam/runs'),
  runRedteam: (scenario_id?: string) =>
    request<RedteamRun>('/redteam/runs', {
      method: 'POST',
      body: JSON.stringify({ scenario_id: scenario_id || null }),
    }),
  downloadRedteamExport: async (runId: string, format: 'json' | 'csv') => {
    const token = getStoredToken()
    const resp = await fetch(`${API_BASE}/redteam/runs/${runId}/export?format=${format}`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
      credentials: 'include',
    })
    if (!resp.ok) throw new Error('Export failed')
    return resp.blob()
  },

  // Workspace Metadata
  getWorkspaceData: () => request<WorkspaceData>('/workspace/data'),
  resetDemo: () => request<{ status: string }>('/workspace/reset-demo', { method: 'POST' }),
}

export function subscribeSSE(
  path: string,
  onEvent: (event: TaskEvent) => void,
  onError?: (err: unknown) => void,
): () => void {
  const controller = new AbortController()
  let lastEventId: string | null = null
  let stopped = false

  async function connect() {
    while (!stopped && !controller.signal.aborted) {
      try {
        const token = getStoredToken()
        const headers: Record<string, string> = { Accept: 'text/event-stream' }
        if (token) headers['Authorization'] = `Bearer ${token}`
        if (lastEventId) headers['Last-Event-ID'] = lastEventId

        const resp = await fetch(`${API_BASE}${path}`, {
          headers,
          credentials: 'include',
          signal: controller.signal,
        })
        if (!resp.ok || !resp.body) {
          throw new Error(`SSE stream failed (${resp.status})`)
        }

        const reader = resp.body.getReader()
        const decoder = new TextDecoder()
        let buffer = ''

        while (!stopped) {
          const { value, done } = await reader.read()
          if (done) break
          buffer += decoder.decode(value, { stream: true })
          const frames = buffer.split('\n\n')
          buffer = frames.pop() || ''

          for (const frame of frames) {
            if (!frame.trim() || frame.startsWith(':')) continue
            let id: string | null = null
            let eventType = ''
            let dataStr = ''
            for (const line of frame.split('\n')) {
              if (line.startsWith('id:')) id = line.slice(3).trim()
              if (line.startsWith('event:')) eventType = line.slice(6).trim()
              if (line.startsWith('data:')) dataStr += line.slice(5).trim()
            }
            if (id) lastEventId = id
            if (eventType === 'stream_complete') {
              stopped = true
              controller.abort()
              return
            }
            if (dataStr) {
              try {
                const parsed = JSON.parse(dataStr)
                if (parsed && parsed.event_id) {
                  onEvent(parsed as TaskEvent)
                }
              } catch {
                // ignore control frames
              }
            }
          }
        }
      } catch (err) {
        if (controller.signal.aborted || stopped) break
        if (onError) onError(err)
        await new Promise((r) => setTimeout(r, 2000))
      }
    }
  }

  void connect()
  return () => {
    stopped = true
    controller.abort()
  }
}
