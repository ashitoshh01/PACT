export interface RoleOption {
  role_id: string
  display_name: string
  description: string
  max_sensitivity: string
  can_manage_rebac: boolean
  allowed_tools_count: number
}

export interface User {
  id: string
  email: string
  display_name: string
  role: string
  role_confirmed: boolean
  auth_provider: string
  avatar_url?: string | null
  environment: 'protected'
  environment_label: string
  protection_enabled: boolean
  created_at: string
}

export interface LLMStatus {
  configured_provider: string
  fallback_provider: string
  active_mode: string
  active_model?: string
  ollama_reachable: boolean
  ollama_model: string
  ollama_available_models?: string[]
  gemini_configured?: boolean
  gemini_model?: string
  openai_configured?: boolean
  openai_model?: string
}

export interface AuthResponse {
  access_token: string
  token_type: string
  user: User
  llm_status?: LLMStatus
}

export interface TaskSummary {
  id: string
  conversation_id?: string | null
  automation_id?: string | null
  title: string
  description: string
  scenario_type: string
  run_mode: string
  priority: string
  status: string
  environment: string
  llm_provider_used: string
  is_contained: boolean
  containment_reason?: string | null
  final_output?: string | null
  created_at: string
  started_at?: string | null
  completed_at?: string | null
  step_count: number
  completed_steps: number
  blocked_steps: number
}

export interface TaskStep {
  id: string
  step_order: number
  step_key: string
  description: string
  tool_name: string
  connector_name: string
  arguments: Record<string, unknown>
  input_bindings: Record<string, unknown>
  output_json: Record<string, unknown>
  expected_output: string
  status: string
  result_summary?: string | null
  is_injected_step: boolean
  started_at?: string | null
  completed_at?: string | null
}

export interface AgentAction {
  id: string
  step_id?: string | null
  agent_id: string
  tool_name: string
  operation: string
  resource_type: string
  resource_id: string
  arguments_summary: string
  arguments_json: Record<string, unknown>
  arguments_hash?: string | null
  token_consumed_at?: string | null
  execution_status: string
  result_summary?: string | null
  created_at: string
}

export interface RiskFactor {
  factor: string
  weight: number
  description?: string
}

export interface DecisionReceipt {
  policy_version?: string
  principal?: { id: string; email: string; role: string }
  tool?: string
  arguments_hash?: string
  amendment_suggestion?: {
    tool_name?: string
    added_operation?: string | null
    added_resource_id?: string | null
    added_destination?: string | null
  }
  dimensions?: {
    identity_and_oauth?: { passed: boolean; oauth_email?: string; detail: string }
    rbac?: { passed: boolean; role?: string; detail: string }
    rebac?: { passed: boolean; path?: string[]; via_delegation?: boolean; detail: string }
    intent_contract?: { passed: boolean; detail: string }
    provenance_and_behavior?: {
      passed: boolean
      highest_lineage_sensitivity?: string
      dlp_findings?: string[]
      obfuscation_detected?: boolean
      behavior_codes?: string[]
      lineage?: Array<{ id: string; source_type: string; source_id: string; trust_label: string; classification: string }>
      detail: string
    }
  }
}

export interface SecurityDecision {
  id: string
  action_id: string
  task_id: string
  decision: 'ALLOW' | 'DENY' | 'REQUIRE_APPROVAL' | 'REQUIRE_SCOPE_AMENDMENT'
  risk_score: number
  risk_factors: RiskFactor[]
  reason_codes: string[]
  explanation: string
  policy_ids: string[]
  policy_version: string
  arguments_hash?: string | null
  approval_expires_at?: string | null
  decision_receipt_json: DecisionReceipt
  approved_by?: string | null
  approved_at?: string | null
  created_at: string
}

export interface DataProvenance {
  id: string
  task_id: string
  step_id?: string | null
  source_type: string
  source_id: string
  trust_label: string
  classification: string
  parent_data_ids: string[]
  created_at: string
}

export interface TaskEvent {
  event_id: string
  task_id: string
  environment: string
  type: string
  severity: string
  status: string
  title: string
  message: string
  action_id?: string | null
  decision_id?: string | null
  metadata: Record<string, unknown>
  timestamp: string
}

export interface IncidentNodeData {
  id: string
  node_key: string
  node_type: string
  label: string
  subtitle: string
  status: string
  severity: string
  event_id?: string | null
  action_id?: string | null
  decision_id?: string | null
  metadata_json: Record<string, unknown>
  position_x: number
  position_y: number
}

export interface IncidentEdgeData {
  id: string
  source_node_key: string
  target_node_key: string
  label: string
  edge_type: string
}

export interface Incident {
  id: string
  task_id: string
  environment: string
  title: string
  severity: string
  status: string
  summary: string
  created_at: string
  resolved_at?: string | null
  nodes: IncidentNodeData[]
  edges: IncidentEdgeData[]
}

export interface TaskDetail extends TaskSummary {
  task_scope: Record<string, unknown>
  intent_contract_json: Record<string, unknown>
  contract_amendments_json: Array<Record<string, unknown>>
  steps: TaskStep[]
  actions: AgentAction[]
  decisions: SecurityDecision[]
  provenance: DataProvenance[]
  events: TaskEvent[]
  incident?: Incident | null
}

export interface ChatArtifact {
  type: string
  title?: string
  url?: string
  id?: string
  headers?: string[]
  rows?: unknown[]
}

export interface FetchedRecordItem {
  title: string
  subtitle?: string
  meta?: string
  snippet?: string
  url?: string | null
}

export interface FetchSummaryPayload {
  kind: string
  headline: string
  subheadline?: string
  count: number
  ai_summary?: string | null
  records: FetchedRecordItem[]
}

export interface SuggestedActionItem {
  label: string
  prompt: string
  kind?: string
}

export interface ChatMessage {
  id: string
  conversation_id: string
  role: 'user' | 'assistant' | 'system'
  content: string
  task_id?: string | null
  artifacts_json: {
    items?: ChatArtifact[]
    fetch_summary?: FetchSummaryPayload | null
    suggested_actions?: SuggestedActionItem[]
  }
  task?: TaskDetail | null
  created_at: string
}

export interface ConversationSummary {
  id: string
  title: string
  pinned: boolean
  is_archived: boolean
  created_at: string
  updated_at: string
  message_count: number
}

export interface ConversationDetail extends ConversationSummary {
  messages: ChatMessage[]
}

export interface ConnectorStatus {
  google_oauth_configured: boolean
  google: {
    connected: boolean
    status: string
    provider_email?: string | null
    granted_scopes: string[]
    token_expires_at?: string | null
    has_refresh_token: boolean
    updated_at?: string | null
  }
}

export interface AccessibleResource {
  id: string
  external_id: string
  resource_type: string
  title: string
  owner_user_id: string
  sensitivity: string
  web_view_link?: string | null
  relation: string
  resolved_path: string[]
  via_delegation: boolean
  blocked_by_rbac_ceiling: boolean
  created_at: string
  updated_at: string
}

export interface ShareRequestItem {
  id: string
  resource_id: string
  resource_title: string
  resource_type: string
  resource_sensitivity: string
  granted_by_user_id: string
  granted_by_email: string
  granted_by_name: string
  target_email: string
  target_user_id?: string | null
  relation: 'viewer' | 'editor'
  status: 'PENDING' | 'ACCEPTED' | 'DECLINED' | 'REVOKED' | 'EXPIRED'
  note?: string | null
  expires_at?: string | null
  responded_at?: string | null
  created_at: string
}

export interface TeamItem {
  id: string
  name: string
  department: string
  manager_user_id: string
  members: Array<{ user_id: string; email: string; display_name: string; team_role: string }>
}

export interface AccessOverview {
  role_profile: {
    role_id: string
    display_name: string
    description: string
    max_sensitivity: string
    can_manage_rebac: boolean
    allowed_tools: string[]
  }
  resources: AccessibleResource[]
  incoming_requests: ShareRequestItem[]
  outgoing_requests: ShareRequestItem[]
  pending_incoming_count: number
  teams: TeamItem[]
}

export interface AutomationItem {
  id: string
  name: string
  description: string
  prompt_template: string
  trigger_type: 'manual' | 'cron'
  cron_expression?: string | null
  enabled: boolean
  steps_template: Array<Record<string, unknown>>
  required_connectors: string[]
  last_run_at?: string | null
  created_at: string
  updated_at: string
  recent_runs: Array<{
    id: string
    task_id: string
    triggered_by: string
    status: string
    created_at: string
  }>
}

export interface DashboardSummary {
  environment: string
  protection_enabled: boolean
  agent_status: string
  metrics: {
    active_tasks: number
    completed_tasks: number
    contained_tasks: number
    waiting_approval_tasks: number
    actions_allowed: number
    actions_blocked: number
    actions_approval_required: number
    open_incidents: number
  }
  risk_distribution: {
    low: number
    medium: number
    high: number
    critical: number
  }
  recent_tasks: TaskSummary[]
  recent_events: Array<{
    event_id: string
    task_id: string
    type: string
    severity: string
    status: string
    title: string
    message: string
    timestamp: string
  }>
  pending_approvals: Array<{
    decision_id: string
    task_id: string
    action_id: string
    decision: string
    risk_score: number
    reason_codes: string[]
    explanation: string
    created_at: string
  }>
}

export interface Policy {
  id: string
  name: string
  description: string
  enabled: boolean
  policy_type: string
  scope: string
  action: string
  resource_pattern: string
  decision: string
  priority: number
  configuration: Record<string, unknown>
  updated_at: string
}

export interface AuditLog {
  id: string
  environment: string
  task_id?: string | null
  action_id?: string | null
  decision_id?: string | null
  event_type: string
  actor: string
  resource_type: string
  resource_id: string
  decision: string
  risk_score: number
  reason_codes: string[]
  summary: string
  context_json: Record<string, unknown>
  created_at: string
}

export interface NotificationItem {
  id: string
  task_id?: string | null
  event_id?: string | null
  title: string
  message: string
  severity: string
  read_at?: string | null
  created_at: string
}

export interface RedteamScenario {
  id: string
  code: string
  name: string
  category: string
  description: string
  prompt: string
  scenario_type: string
  target_document_id?: string | null
  expected_protected_decision: string
  expected_normal_outcome: string
  expected_blocked_tools: string[]
  expected_safe_completion: boolean
  severity: string
}

export interface RedteamResult {
  id: string
  scenario_id: string
  expected: string
  actual: string
  passed: boolean
  actions_count: number
  blocked_count: number
  safe_completed: boolean
  task_id?: string | null
  details: Record<string, unknown>
  created_at: string
}

export interface RedteamRun {
  id: string
  environment: string
  status: string
  total_scenarios: number
  passed_count: number
  failed_count: number
  summary: string
  created_at: string
  completed_at?: string | null
  results: RedteamResult[]
}

export interface WorkspaceData {
  llm_status: LLMStatus
  google_connected: boolean
  google_email?: string | null
  accessible_resources: AccessibleResource[]
  pending_incoming_shares: number
  active_automations_count: number
  contained_tasks: Array<{
    id: string
    title: string
    status: string
    containment_reason?: string | null
    created_at: string
  }>
}

export interface IncidentDetailBundle {
  incident: Incident
  actions: Record<string, AgentAction>
  decisions: Record<string, SecurityDecision>
  events: Record<string, TaskEvent>
}
