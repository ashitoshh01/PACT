import type {
  AccessOverview,
  AuditLog,
  AuthResponse,
  AutomationItem,
  ChatMessage,
  ConnectorStatus,
  ConversationDetail,
  ConversationSummary,
  DashboardSummary,
  HitTestingResponse,
  Incident,
  IncidentDetailBundle,
  IndexingEstimateResponse,
  KBChildChunk,
  KBDocument,
  KBMetadataField,
  KBQueryLog,
  KBSegment,
  KnowledgeBase,
  LLMStatus,
  MetadataFilteringCondition,
  NotificationItem,
  Policy,
  RetrievalSettingsConfig,
  RoleOption,
  SecurityDecision,
  ShareRequestItem,
  SummaryIndexSettingConfig,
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
  const prev = localStorage.getItem(TOKEN_KEY)
  if (token) {
    localStorage.setItem(TOKEN_KEY, token)
  } else {
    localStorage.removeItem(TOKEN_KEY)
  }
  if (prev !== token) {
    clearApiCache()
  }
}

interface CacheEntry {
  data: unknown
  updatedAt: number
}

const _getCache = new Map<string, CacheEntry>()
const _inflightGets = new Map<string, Promise<unknown>>()
const CACHE_FRESH_MS = 2_500
const CACHE_MAX_AGE_MS = 300_000
const IS_TEST_ENV = import.meta.env.MODE === 'test'

function cacheKey(path: string): string {
  return `${getStoredToken() || 'anon'}::${path}`
}

export function getCachedData<T>(path: string): T | undefined {
  if (IS_TEST_ENV) return undefined
  const entry = _getCache.get(cacheKey(path))
  if (!entry) return undefined
  if (Date.now() - entry.updatedAt > CACHE_MAX_AGE_MS) {
    _getCache.delete(cacheKey(path))
    return undefined
  }
  return entry.data as T
}

export function setCachedData<T>(path: string, data: T): void {
  if (IS_TEST_ENV) return
  _getCache.set(cacheKey(path), { data, updatedAt: Date.now() })
}

export function invalidateApiCache(prefixes?: string[]): void {
  if (!prefixes || prefixes.length === 0) {
    _getCache.clear()
    return
  }
  const tokenPrefix = `${getStoredToken() || 'anon'}::`
  for (const key of Array.from(_getCache.keys())) {
    if (!key.startsWith(tokenPrefix)) continue
    const path = key.slice(tokenPrefix.length)
    if (prefixes.some((p) => path.startsWith(p))) {
      _getCache.delete(key)
    }
  }
}

export function clearApiCache(): void {
  _getCache.clear()
  _inflightGets.clear()
}

function invalidateForMutation(path: string): void {
  if (path.startsWith('/auth/')) {
    clearApiCache()
  } else if (path.startsWith('/conversations')) {
    invalidateApiCache(['/conversations', '/dashboard/summary', '/tasks'])
  } else if (path.startsWith('/tasks')) {
    invalidateApiCache(['/tasks', '/dashboard/summary', '/conversations', '/security/', '/audit'])
  } else if (path.startsWith('/access')) {
    invalidateApiCache(['/access/', '/workspace/data', '/notifications', '/knowledge/'])
  } else if (path.startsWith('/connectors')) {
    invalidateApiCache(['/connectors/', '/workspace/data', '/access/'])
  } else if (path.startsWith('/automations')) {
    invalidateApiCache(['/automations', '/workspace/data', '/tasks'])
  } else if (path.startsWith('/policies')) {
    invalidateApiCache(['/policies', '/audit'])
  } else if (path.startsWith('/knowledge')) {
    invalidateApiCache(['/knowledge/', '/workspace/data', '/access/'])
  } else if (path.startsWith('/agents')) {
    invalidateApiCache(['/agents'])
  } else if (path.startsWith('/notifications')) {
    invalidateApiCache(['/notifications'])
  } else if (path.startsWith('/llm/')) {
    invalidateApiCache(['/workspace/data'])
  }
}

interface RequestOptions extends RequestInit {
  /** Skip returning a fresh cached GET response (still updates cache with the result). */
  forceRefresh?: boolean
}

async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const method = (options.method || 'GET').toUpperCase()
  const isCacheableGet = method === 'GET' && !IS_TEST_ENV && !path.startsWith('/audit/export')
  const key = isCacheableGet ? cacheKey(path) : ''

  if (isCacheableGet && !options.forceRefresh) {
    const entry = _getCache.get(key)
    if (entry && Date.now() - entry.updatedAt < CACHE_FRESH_MS) {
      return entry.data as T
    }
    const pending = _inflightGets.get(key)
    if (pending) {
      return pending as Promise<T>
    }
  }

  const token = getStoredToken()
  const headers = new Headers(options.headers || {})
  if (!headers.has('Content-Type') && options.body && !(options.body instanceof FormData)) {
    headers.set('Content-Type', 'application/json')
  }
  if (token) {
    headers.set('Authorization', `Bearer ${token}`)
  }

  const { forceRefresh: _fr, ...fetchOptions } = options
  const doFetch = (async () => {
    const resp = await fetch(`${API_BASE}${path}`, {
      ...fetchOptions,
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
      if (method !== 'GET') invalidateForMutation(path)
      return undefined as T
    }
    const json = (await resp.json()) as T
    if (isCacheableGet) {
      _getCache.set(key, { data: json, updatedAt: Date.now() })
    } else if (method !== 'GET') {
      invalidateForMutation(path)
    }
    return json
  })()

  if (isCacheableGet) {
    _inflightGets.set(key, doFetch)
    try {
      return await doFetch
    } finally {
      _inflightGets.delete(key)
    }
  }
  return doFetch
}

export const api = {
  // Auth & Roles
  listRoles: () => request<RoleOption[]>('/auth/roles'),
  getAuthProviders: () => request<{ google_oauth_enabled: boolean; local_auth_enabled: boolean }>('/auth/providers'),
  login: (email: string, password: string) =>
    request<AuthResponse>('/auth/login', {
      method: 'POST',
      body: JSON.stringify({ email, password }),
    }),
  register: (email: string, password: string, display_name: string, role: string) =>
    request<AuthResponse>('/auth/register', {
      method: 'POST',
      body: JSON.stringify({ email, password, display_name, role }),
    }),
  confirmOnboardingRole: (role: string) =>
    request<AuthResponse>('/auth/onboarding/role', {
      method: 'POST',
      body: JSON.stringify({ role }),
    }),
  getGoogleLoginUrl: (role?: string) =>
    request<{ auth_url: string }>(
      `/auth/google/login?mode=json${role ? `&role=${encodeURIComponent(role)}` : ''}`,
    ),
  logout: () => request<{ status: string }>('/auth/logout', { method: 'POST' }),
  me: () => request<User>('/auth/me'),

  // Conversations (ChatGPT-style threads)
  listConversations: () => request<ConversationSummary[]>('/conversations'),
  createConversation: (title = 'New Agent Chat') =>
    request<ConversationSummary>('/conversations', {
      method: 'POST',
      body: JSON.stringify({ title }),
    }),
  getConversation: (id: string) => request<ConversationDetail>(`/conversations/${id}`),
  updateConversation: (id: string, payload: { title?: string; pinned?: boolean; is_archived?: boolean }) =>
    request<ConversationSummary>(`/conversations/${id}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),
  deleteConversation: (id: string) =>
    request<void>(`/conversations/${id}`, { method: 'DELETE' }),
  sendChatMessage: (conversationId: string, content: string, priority: string = 'normal', kbIds?: string[]) =>
    request<ChatMessage>(`/conversations/${conversationId}/messages`, {
      method: 'POST',
      body: JSON.stringify({
        content,
        priority,
        ...(kbIds && kbIds.length > 0 ? { kb_ids: kbIds } : {}),
      }),
    }),

  // Connectors (Google OAuth 2.0)
  getConnectorStatus: () => request<ConnectorStatus>('/connectors/status'),
  getGoogleConnectUrl: () => request<{ auth_url: string }>('/connectors/google/connect?mode=json'),
  syncGoogleDrive: () =>
    request<{ synced_count: number; resources: Array<{ id: string; external_id: string; title: string; resource_type: string }> }>(
      '/connectors/google/sync',
      { method: 'POST' },
    ),
  disconnectGoogle: () => request<{ status: string }>('/connectors/google/disconnect', { method: 'POST' }),

  // Access, ReBAC & Email Share Handshake
  getAccessOverview: () => request<AccessOverview>('/access/overview'),
  registerResource: (payload: {
    external_id: string
    resource_type: string
    title: string
    sensitivity: string
    web_view_link?: string
  }) =>
    request<{ id: string; external_id: string; resource_type: string; title: string; sensitivity: string }>(
      '/access/resources',
      { method: 'POST', body: JSON.stringify(payload) },
    ),
  updateResourceSensitivity: (resourceId: string, sensitivity: string) =>
    request<{ id: string; sensitivity: string }>(`/access/resources/${resourceId}/sensitivity`, {
      method: 'PATCH',
      body: JSON.stringify({ sensitivity }),
    }),
  shareResourceByEmail: (payload: {
    resource_id: string
    target_email: string
    relation: 'viewer' | 'editor'
    expires_in_hours?: number | null
    note?: string
  }) =>
    request<ShareRequestItem>('/access/share', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  respondShareRequest: (requestId: string, accept: boolean) =>
    request<ShareRequestItem>(`/access/requests/${requestId}/respond`, {
      method: 'POST',
      body: JSON.stringify({ accept }),
    }),
  revokeShareRequest: (requestId: string) =>
    request<ShareRequestItem>(`/access/requests/${requestId}/revoke`, {
      method: 'POST',
    }),
  createTeam: (name: string, department: string) =>
    request<{ id: string; name: string; department: string }>('/access/teams', {
      method: 'POST',
      body: JSON.stringify({ name, department }),
    }),
  addTeamMember: (teamId: string, email: string, team_role: 'lead' | 'member' = 'member') =>
    request<{ team_id: string; user_id: string; email: string }>(`/access/teams/${teamId}/members`, {
      method: 'POST',
      body: JSON.stringify({ email, team_role }),
    }),
  shareResourceWithTeam: (teamId: string, resource_id: string, relation: 'viewer' | 'editor', expires_in_hours?: number | null) =>
    request<{ tuple_id: string }>(`/access/teams/${teamId}/share`, {
      method: 'POST',
      body: JSON.stringify({ resource_id, relation, expires_in_hours }),
    }),
  checkPermissionPath: (target_user_email: string, tool_name: string, resource_id: string) =>
    request<{
      allowed: boolean
      target_user: { email: string; role: string }
      resource: { exists: boolean; title: string; sensitivity: string; type: string }
      rbac: { allowed: boolean; reason_code?: string | null; explanation: string }
      rebac: { allowed: boolean; path: string[]; via_delegation: boolean; reason_code: string; explanation: string }
    }>('/access/check', {
      method: 'POST',
      body: JSON.stringify({ target_user_email, tool_name, resource_id }),
    }),

  // Automations
  listAutomations: () => request<AutomationItem[]>('/automations'),
  createAutomation: (payload: {
    name: string
    description: string
    prompt_template: string
    trigger_type: 'manual' | 'cron'
    cron_expression?: string | null
    enabled?: boolean
  }) =>
    request<AutomationItem>('/automations', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  updateAutomation: (id: string, payload: Partial<AutomationItem>) =>
    request<AutomationItem>(`/automations/${id}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),
  deleteAutomation: (id: string) =>
    request<void>(`/automations/${id}`, { method: 'DELETE' }),
  runAutomationNow: (id: string) =>
    request<{ run_id: string; automation_id: string; task_id: string; status: string }>(
      `/automations/${id}/run`,
      { method: 'POST' },
    ),

  // Tasks & Gateway Actions
  dashboardSummary: () => request<DashboardSummary>('/dashboard/summary'),
  listTasks: (status?: string) =>
    request<TaskSummary[]>(status ? `/tasks?status=${encodeURIComponent(status)}` : '/tasks'),
  getTaskDetail: (taskId: string) => request<TaskDetail>(`/tasks/${taskId}`),
  cancelTask: (taskId: string) => request<TaskSummary>(`/tasks/${taskId}/cancel`, { method: 'POST' }),
  resolveApproval: (taskId: string, decisionId: string, approved: boolean, comment?: string) =>
    request<TaskDetail>(`/tasks/${taskId}/approvals/${decisionId}`, {
      method: 'POST',
      body: JSON.stringify({ approved, comment }),
    }),
  amendTaskScope: (taskId: string, decisionId: string, approved: boolean, comment?: string) =>
    request<TaskDetail>(`/tasks/${taskId}/amend-scope/${decisionId}`, {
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

  // Workspace & LLM Diagnostics
  getWorkspaceData: () => request<WorkspaceData>('/workspace/data'),
  testLlmRouter: () => request<{ status: LLMStatus; failover_chain: string[] }>('/llm/test', { method: 'POST' }),

  // Knowledge Bases (V3 RAG Engine)
  listKnowledgeBases: (q?: string) => {
    const qs = q && q.trim() ? `?q=${encodeURIComponent(q.trim())}` : ''
    return request<KnowledgeBase[]>(`/knowledge/bases${qs}`)
  },
  createKnowledgeBase: (payload: {
    name: string
    description?: string
    indexing_technique?: 'high_quality' | 'economy'
    chunk_structure?: 'text_model' | 'qa_model' | 'hierarchical_model'
    default_sensitivity?: 'public' | 'internal' | 'confidential' | 'restricted'
    retrieval_model?: Partial<RetrievalSettingsConfig>
    summary_index_setting?: Partial<SummaryIndexSettingConfig>
  }) =>
    request<KnowledgeBase>('/knowledge/bases', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  getKnowledgeBase: (kbId: string) => request<KnowledgeBase>(`/knowledge/bases/${kbId}`),
  updateKnowledgeBase: (
    kbId: string,
    payload: {
      name?: string
      description?: string
      indexing_technique?: 'high_quality' | 'economy'
      chunk_structure?: 'text_model' | 'qa_model' | 'hierarchical_model'
      default_sensitivity?: 'public' | 'internal' | 'confidential' | 'restricted'
      retrieval_model?: RetrievalSettingsConfig
      summary_index_setting?: SummaryIndexSettingConfig
      is_active?: boolean
    }
  ) =>
    request<KnowledgeBase>(`/knowledge/bases/${kbId}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),
  deleteKnowledgeBase: (kbId: string) =>
    request<{ deleted: boolean; kb_id: string }>(`/knowledge/bases/${kbId}`, {
      method: 'DELETE',
    }),
  listKBQueries: (kbId: string, limit: number = 30) =>
    request<KBQueryLog[]>(`/knowledge/bases/${kbId}/queries?limit=${limit}`),
  estimateKBIndexing: (kbId: string, formData: FormData) =>
    request<IndexingEstimateResponse>(`/knowledge/bases/${kbId}/indexing-estimate`, {
      method: 'POST',
      body: formData,
    }),
  listKBDocuments: (kbId: string, includeArchived: boolean = false) =>
    request<KBDocument[]>(`/knowledge/bases/${kbId}/documents?include_archived=${includeArchived}`),
  uploadKBDocuments: (kbId: string, formData: FormData) =>
    request<KBDocument[]>(`/knowledge/bases/${kbId}/documents`, {
      method: 'POST',
      body: formData,
    }),
  syncGoogleToKB: (
    kbId: string,
    payload: {
      items: Array<{
        source_type: 'google_doc' | 'google_sheet' | 'gmail_thread'
        external_id: string
        title?: string
        sensitivity?: 'public' | 'internal' | 'confidential' | 'restricted'
        external_untrusted_source?: boolean
        web_view_link?: string
      }>
      doc_form?: 'text_model' | 'qa_model' | 'hierarchical_model'
      run_sync?: boolean
    }
  ) =>
    request<KBDocument[]>(`/knowledge/bases/${kbId}/sync-google`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  deleteKBDocument: (kbId: string, docId: string) =>
    request<{ deleted: boolean; document_id: string }>(`/knowledge/bases/${kbId}/documents/${docId}`, {
      method: 'DELETE',
    }),
  updateKBDocumentStatus: (
    kbId: string,
    docId: string,
    action: 'enable' | 'disable' | 'archive' | 'unarchive'
  ) =>
    request<KBDocument>(`/knowledge/bases/${kbId}/documents/${docId}/status/${action}`, {
      method: 'PATCH',
    }),
  pauseKBDocument: (kbId: string, docId: string) =>
    request<KBDocument>(`/knowledge/bases/${kbId}/documents/${docId}/pause`, {
      method: 'POST',
    }),
  resumeKBDocument: (kbId: string, docId: string, runSync: boolean = false) =>
    request<KBDocument>(`/knowledge/bases/${kbId}/documents/${docId}/resume?run_sync=${runSync}`, {
      method: 'POST',
    }),
  retryKBDocument: (kbId: string, docId: string, runSync: boolean = true) =>
    request<KBDocument>(`/knowledge/bases/${kbId}/documents/${docId}/retry?run_sync=${runSync}`, {
      method: 'POST',
    }),
  listDocumentSegments: (kbId: string, docId: string, q?: string) => {
    const qs = q && q.trim() ? `?q=${encodeURIComponent(q.trim())}` : ''
    return request<KBSegment[]>(`/knowledge/bases/${kbId}/documents/${docId}/segments${qs}`)
  },
  createDocumentSegment: (
    kbId: string,
    docId: string,
    payload: { content: string; answer?: string; keywords?: string[]; enabled?: boolean }
  ) =>
    request<KBSegment>(`/knowledge/bases/${kbId}/documents/${docId}/segments`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  updateDocumentSegment: (
    kbId: string,
    docId: string,
    segId: string,
    payload: { content?: string; answer?: string; keywords?: string[]; enabled?: boolean }
  ) =>
    request<KBSegment>(`/knowledge/bases/${kbId}/documents/${docId}/segments/${segId}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),
  deleteDocumentSegment: (kbId: string, docId: string, segId: string) =>
    request<{ deleted: boolean; segment_id: string }>(
      `/knowledge/bases/${kbId}/documents/${docId}/segments/${segId}`,
      { method: 'DELETE' }
    ),
  createSegmentChildChunk: (kbId: string, docId: string, segId: string, content: string) =>
    request<KBChildChunk>(
      `/knowledge/bases/${kbId}/documents/${docId}/segments/${segId}/child-chunks`,
      {
        method: 'POST',
        body: JSON.stringify({ content }),
      }
    ),
  listKBMetadataFields: (kbId: string) =>
    request<KBMetadataField[]>(`/knowledge/bases/${kbId}/metadata`),
  createKBMetadataField: (kbId: string, payload: { name: string; type: 'string' | 'number' | 'time' }) =>
    request<KBMetadataField>(`/knowledge/bases/${kbId}/metadata`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  deleteKBMetadataField: (kbId: string, fieldId: string) =>
    request<{ deleted: boolean; field_id: string }>(`/knowledge/bases/${kbId}/metadata/${fieldId}`, {
      method: 'DELETE',
    }),
  bindDocumentMetadata: (kbId: string, docId: string, metadata: Record<string, unknown>) =>
    request<KBDocument>(`/knowledge/bases/${kbId}/documents/${docId}/metadata`, {
      method: 'POST',
      body: JSON.stringify({ metadata }),
    }),
  hitTestKnowledgeBase: (
    kbId: string,
    payload: {
      query: string
      retrieval_model?: Partial<RetrievalSettingsConfig>
      top_k?: number
      score_threshold?: number
      metadata_filtering_mode?: 'disabled' | 'manual' | 'automatic'
      metadata_filtering_conditions?: MetadataFilteringCondition | null
      reorder_enabled?: boolean
    }
  ) =>
    request<HitTestingResponse>(`/knowledge/bases/${kbId}/hit-testing`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  // V4 Universal Connectors & MCP Gateway
  getConnectorCatalog: () =>
    request<{
      connectors: Array<{
        manifest: {
          provider_id: string
          display_name: string
          description: string
          auth_type: string
          required_scopes: string[]
          capabilities: string[]
        }
        connection: {
          connected: boolean
          status: string
          provider_email: string | null
          granted_scopes: string[]
        }
        tools: Array<{ name: string; description: string; operation: string; resource_type: string; is_write: boolean }>
      }>
    }>('/connectors/catalog'),

  configureConnector: (provider: string, accessToken: string, accountLabel?: string) =>
    request<{ status: string }>(`/connectors/${provider}/configure`, {
      method: 'POST',
      body: JSON.stringify({ access_token: accessToken, account_label: accountLabel }),
    }),

  syncProvider: (provider: string) =>
    request<{ synced_count: number; resources: Array<{ id: string; external_id: string; title: string; resource_type: string }> }>(
      `/connectors/${provider}/sync`,
      { method: 'POST' },
    ),

  disconnectProvider: (provider: string) =>
    request<{ status: string }>(`/connectors/${provider}/disconnect`, { method: 'POST' }),

  listAgentClients: () =>
    request<{
      agents: Array<{
        id: string
        name: string
        client_type: string
        key_prefix: string
        role_ceiling: string
        allowed_providers: string[]
        allowed_tools: string[]
        default_max_sensitivity: string
        is_active: boolean
        last_seen_at: string | null
        created_at: string | null
      }>
    }>('/agents'),

  createAgentClient: (payload: {
    name: string
    client_type: string
    role_ceiling: string
    allowed_providers: string[]
    allowed_tools?: string[]
    default_max_sensitivity?: string
  }) =>
    request<{ agent: Record<string, unknown>; api_key: string }>('/agents', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  revokeAgentClient: (agentId: string) =>
    request<{ agent: Record<string, unknown> }>(`/agents/${agentId}/revoke`, { method: 'POST' }),

  listUpstreamServers: () =>
    request<{
      servers: Array<{
        id: string
        slug: string
        display_name: string
        endpoint_url: string
        transport: string
        has_credential: boolean
        default_confidentiality: string
        default_integrity: string
        allowed_tools: string[]
        is_active: boolean
      }>
    }>('/agents/upstream-servers'),

  createUpstreamServer: (payload: {
    slug: string
    display_name: string
    endpoint_url: string
    service_credential?: string
    allowed_tools?: string[]
    default_confidentiality?: string
  }) =>
    request<{ server: Record<string, unknown> }>('/agents/upstream-servers', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  revokeUpstreamServer: (serverId: string) =>
    request<{ server: Record<string, unknown> }>(`/agents/upstream-servers/${serverId}/revoke`, { method: 'POST' }),
}

export function subscribeSSE(
  path: string,
  onEvent: (event: TaskEvent) => void,
  onComplete?: () => void,
): () => void {
  const token = getStoredToken()
  const qs = token ? `?token=${encodeURIComponent(token)}` : ''
  const es = new EventSource(`${API_BASE}${path}${qs}`, { withCredentials: true })

  const handleTaskEvent = (ev: MessageEvent) => {
    try {
      const parsed = JSON.parse(ev.data) as TaskEvent
      onEvent(parsed)
    } catch {
      // ignore malformed SSE chunk
    }
  }

  es.addEventListener('task_event', handleTaskEvent)
  es.addEventListener('workspace_event', handleTaskEvent)
  es.addEventListener('stream_complete', () => {
    onComplete?.()
    es.close()
  })
  es.onerror = () => {
    // Allow EventSource native reconnect for active streams
  }

  return () => {
    es.close()
  }
}
