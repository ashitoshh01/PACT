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

export interface CitationItem {
  position: number
  kb_id: string
  kb_name: string
  document_id: string
  document_name: string
  segment_id: string
  score: number
  vector_score?: number | null
  keyword_score?: number | null
  fts_score?: number | null
  sensitivity: string
  tainted: boolean
  taint_tags: string[]
  excerpt: string
  answer?: string | null
  summary?: string | null
  child_chunks?: Array<{ id?: string; content: string; score?: number; position?: number }>
  provenance_id?: string | null
  web_view_link?: string | null
}

export interface KnowledgeMeta {
  filtered_out_security_count: number
  any_tainted: boolean
  max_sensitivity: string
  latency_ms?: number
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
    citations?: CitationItem[]
    knowledge_meta?: KnowledgeMeta | null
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

export interface RagSecurityTelemetry {
  total_kb_documents: number
  injection_flagged_docs: number
  total_kb_queries: number
  blocked_retrieval_count: number
  escalations_count: number
  recent_escalations: Array<{
    id: string
    document_id: string
    summary: string
    risk_score: number
    reason_codes: string[]
    created_at: string
  }>
}

export interface WorkspaceData {
  llm_status: LLMStatus
  google_connected: boolean
  google_email?: string | null
  accessible_resources: AccessibleResource[]
  pending_incoming_shares: number
  active_automations_count: number
  knowledge_bases_count?: number
  rag_security_telemetry?: RagSecurityTelemetry | null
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

export interface RetrievalSettingsConfig {
  search_method: 'hybrid_search' | 'semantic_search' | 'full_text_search' | 'keyword_search'
  reranking_enable: boolean
  reranking_mode: 'weighted_score' | 'reranking_model'
  reranking_model?: { reranking_provider_name: string; reranking_model_name: string }
  weights?: {
    weight_type?: string
    vector_setting?: { vector_weight: number; embedding_provider_name?: string; embedding_model_name?: string }
    keyword_setting?: { keyword_weight: number }
  }
  top_k: number
  score_threshold_enabled: boolean
  score_threshold: number
  reorder_enabled: boolean
  metadata_filtering_mode: 'disabled' | 'manual' | 'automatic'
}

export interface SummaryIndexSettingConfig {
  enable: boolean
  model_name?: string | null
  summary_prompt?: string | null
}

export interface KnowledgeBase {
  id: string
  name: string
  description: string
  owner_user_id: string
  resource_registry_id?: string | null
  indexing_technique: 'high_quality' | 'economy'
  chunk_structure: 'text_model' | 'qa_model' | 'hierarchical_model'
  embedding_provider: string
  embedding_model: string
  embedding_dimension: number
  retrieval_model: RetrievalSettingsConfig
  summary_index_setting: SummaryIndexSettingConfig
  default_sensitivity: 'public' | 'internal' | 'confidential' | 'restricted'
  is_active: boolean
  document_count: number
  total_tokens: number
  user_relation: string
  created_at: string
  updated_at: string
}

export interface KBDocument {
  id: string
  kb_id: string
  resource_registry_id?: string | null
  position: number
  data_source_type: string
  source_external_id?: string | null
  name: string
  doc_form: 'text_model' | 'qa_model' | 'hierarchical_model' | string
  doc_language: string
  doc_metadata: Record<string, unknown>
  indexing_status: string
  status_stage_timestamps: Record<string, string>
  word_count: number
  tokens: number
  error_message?: string | null
  enabled: boolean
  archived: boolean
  sensitivity: string
  is_injection_suspect: boolean
  external_untrusted_source: boolean
  web_view_link?: string | null
  segment_count: number
  created_by: string
  created_at: string
  updated_at: string
}

export interface KBChildChunk {
  id: string
  kb_id: string
  document_id: string
  segment_id: string
  position: number
  content: string
  word_count: number
  index_node_id: string
  type: string
  created_at: string
}

export interface KBSegment {
  id: string
  kb_id: string
  document_id: string
  position: number
  content: string
  answer?: string | null
  word_count: number
  tokens: number
  keywords: string[]
  index_node_id: string
  hit_count: number
  enabled: boolean
  status: string
  security_flags: Record<string, unknown>
  summary?: string | null
  child_chunks: KBChildChunk[]
  created_at: string
  updated_at: string
}

export interface KBMetadataField {
  id: string
  kb_id: string
  name: string
  type: 'string' | 'number' | 'time' | string
  created_by: string
  created_at: string
}

export interface MetadataCondition {
  name: string
  comparison_operator: string
  value?: unknown
}

export interface MetadataFilteringCondition {
  logical_operator: 'and' | 'or'
  conditions: MetadataCondition[]
}

export interface HitTestingHit {
  position: number
  kb_id: string
  kb_name: string
  document_id: string
  document_name: string
  segment_id: string
  score: number
  vector_score?: number | null
  keyword_score?: number | null
  fts_score?: number | null
  sensitivity: string
  tainted: boolean
  taint_tags: string[]
  content: string
  answer?: string | null
  summary?: string | null
  child_chunks: Array<{ id?: string; content: string; score?: number; position?: number }>
  provenance_id?: string | null
  web_view_link?: string | null
}

export interface HitTestingResponse {
  query: string
  kb_id: string
  hits: HitTestingHit[]
  filtered_out_security_count: number
  any_tainted: boolean
  max_sensitivity: string
  metadata_filter_applied: boolean
  metadata_conditions?: Record<string, unknown> | null
  latency_ms: number
}

export interface IndexingEstimateResponse {
  total_segments: number
  total_words: number
  total_tokens: number
  chunk_structure: string
  preview: Array<{
    position: number
    content: string
    answer?: string | null
    word_count: number
    tokens: number
    child_chunks: Array<{ position: number; content: string }>
  }>
  admission: {
    filename: string
    extension: string
    byte_size: number
    sha256: string
    scan_status: string
  }
}

export interface KBQueryLog {
  id: string
  kb_id: string
  task_id?: string | null
  user_id: string
  query_text: string
  retrieval_method: string
  result_count: number
  filtered_out_security_count: number
  latency_ms: number
  created_at: string
}
