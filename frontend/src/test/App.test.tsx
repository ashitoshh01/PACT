import { describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { LoginPage } from '@/features/auth/LoginPage'
import { ChatWorkspacePage } from '@/features/chat/ChatWorkspacePage'
import { AccessPage } from '@/features/access/AccessPage'
import { KnowledgeBasesPage } from '@/features/knowledge/KnowledgeBasesPage'
import { Layout } from '@/components/Layout'
import { EnvironmentBanner, RoleBadge, StatusPill } from '@/components/ui/primitives'

const mockGetConversation = vi.fn()
const mockSendChatMessage = vi.fn()
const mockListKnowledgeBases = vi.fn().mockResolvedValue([])

vi.mock('@/contexts/AuthContext', () => ({
  useAuth: () => ({
    user: {
      id: 'usr_1',
      email: 'alice@company.com',
      display_name: 'Alice Manager',
      role: 'manager',
      role_confirmed: true,
      auth_provider: 'local',
      environment: 'protected',
      environment_label: 'PACT Protected Workspace',
      protection_enabled: true,
      created_at: '2026-12-05T10:00:00Z',
    },
    llmStatus: {
      configured_provider: 'ollama',
      fallback_provider: 'gemini',
      active_mode: 'ollama',
      active_model: 'qwen2.5:7b',
      ollama_reachable: true,
      ollama_model: 'qwen2.5:7b',
    },
    workspaceData: {
      llm_status: {
        configured_provider: 'ollama',
        fallback_provider: 'gemini',
        active_mode: 'ollama',
        active_model: 'qwen2.5:7b',
        ollama_reachable: true,
        ollama_model: 'qwen2.5:7b',
      },
      google_connected: true,
      google_email: 'alice@gmail.com',
      accessible_resources: [],
      pending_incoming_shares: 1,
      active_automations_count: 0,
      contained_tasks: [],
    },
    conversations: [],
    notifications: [],
    unreadCount: 0,
    lastWorkspaceEvent: null,
    login: vi.fn(),
    register: vi.fn(),
    logout: vi.fn(),
    markRead: vi.fn(),
    markAllRead: vi.fn(),
    refreshConversations: vi.fn(),
    refreshWorkspace: vi.fn(),
    setConversations: vi.fn(),
  }),
}))

vi.mock('@/lib/api', () => ({
  getCachedData: vi.fn().mockReturnValue(undefined),
  setCachedData: vi.fn(),
  invalidateApiCache: vi.fn(),
  clearApiCache: vi.fn(),
  api: {
    listRoles: vi.fn().mockResolvedValue([
      {
        role_id: 'manager',
        display_name: 'Manager',
        description: 'Manages team access',
        max_sensitivity: 'confidential',
        can_manage_rebac: true,
        allowed_tools_count: 18,
      },
      {
        role_id: 'developer',
        display_name: 'Developer',
        description: 'Scoped collaboration',
        max_sensitivity: 'internal',
        can_manage_rebac: false,
        allowed_tools_count: 18,
      },
    ]),
    getAuthProviders: vi.fn().mockResolvedValue({
      google_oauth_enabled: true,
      local_auth_enabled: true,
    }),
    getAccessOverview: vi.fn().mockResolvedValue({
      role_profile: {
        role_id: 'manager',
        display_name: 'Manager',
        description: 'Manages team access',
        max_sensitivity: 'confidential',
        can_manage_rebac: true,
        allowed_tools: ['docs.read_doc'],
      },
      resources: [],
      incoming_requests: [
        {
          id: 'shr_1',
          resource_id: 'res_1',
          resource_title: 'Q1 Roadmap Doc',
          resource_type: 'google_doc',
          resource_sensitivity: 'internal',
          granted_by_user_id: 'usr_mgr',
          granted_by_email: 'lead@company.com',
          granted_by_name: 'Lead',
          target_email: 'alice@company.com',
          relation: 'viewer',
          status: 'PENDING',
          created_at: '2026-12-05T10:00:00Z',
        },
      ],
      outgoing_requests: [],
      pending_incoming_count: 1,
      teams: [],
    }),
    getConversation: (...args: unknown[]) => mockGetConversation(...args),
    sendChatMessage: (...args: unknown[]) => mockSendChatMessage(...args),
    listKnowledgeBases: (...args: unknown[]) => mockListKnowledgeBases(...args),
    createKnowledgeBase: vi.fn(),
    deleteKnowledgeBase: vi.fn(),
  },
  subscribeSSE: vi.fn(() => () => {}),
}))

describe('PACT V2 UI Components', () => {
  it('renders clean login without demo credentials and allows role selection during registration', async () => {
    render(
      <MemoryRouter>
        <LoginPage />
      </MemoryRouter>,
    )

    expect(screen.queryByText(/normal\.demo@pact\.local/i)).not.toBeInTheDocument()
    expect(screen.queryByText(/secure\.demo@pact\.local/i)).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /Create Account/i }))
    expect(await screen.findByText(/Workspace Role/i)).toBeInTheDocument()
  })

  it('renders time-based greeting without unnecessary welcome clutter', () => {
    window.HTMLElement.prototype.scrollIntoView = vi.fn()
    vi.useFakeTimers()
    try {
      vi.setSystemTime(new Date(2026, 11, 6, 9, 30, 0))
      const { unmount } = render(
        <MemoryRouter>
          <ChatWorkspacePage />
        </MemoryRouter>,
      )
      expect(screen.getByText(/Good Morning Alice Manager,/i)).toBeInTheDocument()
      expect(screen.getByText(/What's on your mind today\?/i)).toBeInTheDocument()
      expect(screen.queryByText(/How can your PACT agent help\?/i)).not.toBeInTheDocument()
      expect(screen.queryByText(/Write any natural-language task/i)).not.toBeInTheDocument()
      expect(screen.queryByText(/Your Reachable Resources/i)).not.toBeInTheDocument()
      unmount()

      vi.setSystemTime(new Date(2026, 11, 6, 14, 0, 0))
      const afternoon = render(
        <MemoryRouter>
          <ChatWorkspacePage />
        </MemoryRouter>,
      )
      expect(screen.getByText(/Good Afternoon Alice Manager,/i)).toBeInTheDocument()
      afternoon.unmount()

      vi.setSystemTime(new Date(2026, 11, 6, 20, 0, 0))
      render(
        <MemoryRouter>
          <ChatWorkspacePage />
        </MemoryRouter>,
      )
      expect(screen.getByText(/Good Evening Alice Manager,/i)).toBeInTheDocument()
    } finally {
      vi.useRealTimers()
    }
  })

  it('collapses sidebar via hamburger button and re-opens via centered arrow button', () => {
    render(
      <MemoryRouter>
        <Routes>
          <Route path="/" element={<Layout />}>
            <Route index element={<div>Main Content</div>} />
          </Route>
        </Routes>
      </MemoryRouter>,
    )

    const collapseBtn = screen.getByRole('button', { name: /Collapse sidebar/i })
    expect(screen.queryByRole('button', { name: /Open sidebar/i })).not.toBeInTheDocument()

    fireEvent.click(collapseBtn)
    const openBtn = screen.getByRole('button', { name: /Open sidebar/i })
    expect(openBtn).toBeInTheDocument()

    fireEvent.click(openBtn)
    expect(screen.queryByRole('button', { name: /Open sidebar/i })).not.toBeInTheDocument()
  })

  it('renders incoming access requests with Accept and Decline buttons', async () => {
    render(
      <MemoryRouter>
        <AccessPage />
      </MemoryRouter>,
    )
    expect(await screen.findByText('Q1 Roadmap Doc')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Accept/i })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Decline/i })).toBeInTheDocument()
  })

  it('displays PACT 4D Gateway banner, RoleBadge, and StatusPill', () => {
    render(
      <div>
        <EnvironmentBanner />
        <RoleBadge role="manager" />
        <StatusPill status="WAITING_SCOPE_AMENDMENT" />
      </div>,
    )
    expect(screen.getByText('PACT 4D Gateway Active')).toBeInTheDocument()
    expect(screen.getByText('manager')).toBeInTheDocument()
    expect(screen.getByText('WAITING SCOPE AMENDMENT')).toBeInTheDocument()
  })

  it('collapses fetched records behind Show now toggle and triggers suggested next commands', async () => {
    window.HTMLElement.prototype.scrollIntoView = vi.fn()
    mockGetConversation.mockResolvedValue({
      id: 'cnv_1',
      title: 'Check important emails',
      pinned: false,
      is_archived: false,
      created_at: '2026-12-05T10:00:00Z',
      updated_at: '2026-12-05T10:00:00Z',
      message_count: 2,
      messages: [
        {
          id: 'm_user',
          conversation_id: 'cnv_1',
          role: 'user',
          content: 'Check my important emails',
          artifacts_json: {},
          created_at: '2026-12-05T10:00:00Z',
        },
        {
          id: 'm_bot',
          conversation_id: 'cnv_1',
          role: 'assistant',
          content: 'Records are fetched: 2 Gmail message(s) found.',
          artifacts_json: {
            items: [],
            fetch_summary: {
              kind: 'gmail_messages',
              headline: 'Records are fetched (2 Gmail messages)',
              subheadline: 'Query: in:inbox',
              count: 2,
              ai_summary: '2 key emails found.',
              records: [
                {
                  title: 'Deployment crashed for PACT',
                  subtitle: 'Railway <hello@notify.railway.app>',
                  meta: '2026-12-05',
                  snippet: 'Build failed in humble-kindness.',
                },
              ],
            },
            suggested_actions: [
              { label: 'Make a Google Doc of it', prompt: 'Make a Google Doc of these fetched emails', kind: 'doc' },
              { label: 'Find more important emails', prompt: 'Find more important emails in my inbox', kind: 'mail' },
            ],
          },
          created_at: '2026-12-05T10:00:01Z',
        },
      ],
    })
    mockSendChatMessage.mockResolvedValue({})

    render(
      <MemoryRouter initialEntries={['/c/cnv_1']}>
        <Routes>
          <Route path="/c/:conversationId" element={<ChatWorkspacePage />} />
        </Routes>
      </MemoryRouter>,
    )

    expect(await screen.findByText('Records are fetched (2 Gmail messages)')).toBeInTheDocument()
    expect(screen.queryByText(/Deployment crashed for PACT/i)).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /Show now/i }))
    expect(await screen.findByText(/Deployment crashed for PACT/i)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Hide output/i })).toBeInTheDocument()

    const docChip = screen.getByRole('button', { name: /Make a Google Doc of it/i })
    expect(screen.getByRole('button', { name: /Find more important emails/i })).toBeInTheDocument()
    fireEvent.click(docChip)
    expect(mockSendChatMessage).toHaveBeenCalledWith('cnv_1', 'Make a Google Doc of these fetched emails', 'normal')
  })
})

describe('PACT V3 Knowledge & Citations UI', () => {
  it('renders Knowledge Bases directory cards and inline grounded citations panel in chat', async () => {
    window.HTMLElement.prototype.scrollIntoView = vi.fn()
    mockListKnowledgeBases.mockResolvedValue([
      {
        id: 'kb_corp',
        name: 'Enterprise IT & Security Corpus',
        description: 'Employee handbook and security runbooks.',
        owner_user_id: 'usr_1',
        indexing_technique: 'high_quality',
        chunk_structure: 'hierarchical_model',
        embedding_provider: 'gemini',
        embedding_model: 'gemini-embedding-001',
        embedding_dimension: 1536,
        retrieval_model: {
          search_method: 'hybrid_search',
          reranking_enable: true,
          reranking_mode: 'weighted_score',
          top_k: 6,
          score_threshold_enabled: false,
          score_threshold: 0,
          reorder_enabled: true,
          metadata_filtering_mode: 'automatic',
        },
        summary_index_setting: { enable: true },
        default_sensitivity: 'internal',
        is_active: true,
        document_count: 7,
        total_tokens: 14200,
        user_relation: 'owner',
        created_at: '2026-12-09T10:00:00Z',
        updated_at: '2026-12-09T10:00:00Z',
      },
    ])

    const kbView = render(
      <MemoryRouter>
        <KnowledgeBasesPage />
      </MemoryRouter>,
    )
    expect(await screen.findByText('Enterprise IT & Security Corpus')).toBeInTheDocument()
    expect(screen.getByText(/Parent-Child/i)).toBeInTheDocument()
    expect(screen.getByText(/Summary Index/i)).toBeInTheDocument()
    kbView.unmount()

    mockGetConversation.mockResolvedValue({
      id: 'cnv_rag',
      title: 'MFA grace period check',
      pinned: false,
      is_archived: false,
      created_at: '2026-12-09T10:00:00Z',
      updated_at: '2026-12-09T10:00:00Z',
      message_count: 2,
      messages: [
        {
          id: 'm_u',
          conversation_id: 'cnv_rag',
          role: 'user',
          content: 'What is the MFA grace period?',
          artifacts_json: {},
          created_at: '2026-12-09T10:00:00Z',
        },
        {
          id: 'm_a',
          conversation_id: 'cnv_rag',
          role: 'assistant',
          content: 'Hardware FIDO2 keys must be registered within 14 days [1].',
          artifacts_json: {
            citations: [
              {
                position: 1,
                kb_id: 'kb_corp',
                kb_name: 'Enterprise IT & Security Corpus',
                document_id: 'kbd_1',
                document_name: '01_Employee_Handbook_IT_Policy.md',
                segment_id: 'kbs_1',
                score: 0.912,
                sensitivity: 'internal',
                tainted: false,
                taint_tags: [],
                excerpt: 'Hardware FIDO2 security keys are mandatory within 14 days of onboarding.',
                provenance_id: 'prv_99',
              },
            ],
            knowledge_meta: {
              filtered_out_security_count: 1,
              any_tainted: false,
              max_sensitivity: 'internal',
              latency_ms: 42.5,
            },
          },
          created_at: '2026-12-09T10:00:01Z',
        },
      ],
    })

    render(
      <MemoryRouter initialEntries={['/c/cnv_rag']}>
        <Routes>
          <Route path="/c/:conversationId" element={<ChatWorkspacePage />} />
        </Routes>
      </MemoryRouter>,
    )

    const badge = await screen.findByRole('button', { name: '[1]' })
    expect(screen.getByText(/Grounded Sources \(1\)/i)).toBeInTheDocument()
    expect(screen.getByText(/1 restricted\/unshared doc\(s\) excluded/i)).toBeInTheDocument()

    fireEvent.click(badge)
    expect(await screen.findByText('01_Employee_Handbook_IT_Policy.md')).toBeInTheDocument()
    expect(screen.getByText(/prov=prv_99/i)).toBeInTheDocument()
  })
})
