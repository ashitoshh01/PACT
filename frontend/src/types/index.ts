export type EnvironmentType = 'normal' | 'protected'

export interface User {
  id: string
  email: string
  display_name: string
  role: string
  environment: EnvironmentType
  environment_label: string
  protection_enabled: boolean
  created_at: string
}

export interface LLMStatus {
  configured_provider: string
  active_mode: string
  active_model?: string
  openai_configured?: boolean
  openai_model?: string
  ollama_reachable: boolean
  ollama_model: string
}

export interface AuthResponse {
  access_token: string
  token_type: string
  user: User
  llm_status?: LLMStatus
}

export interface TaskSummary {
  id: string
  title: string
  description: string
  scenario_type: string
  priority: string
  status: string
  environment: EnvironmentType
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
  arguments: Record<string, unknown>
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
  execution_status: string
  result_summary?: string | null
  created_at: string
}

export interface RiskFactor {
  factor: string
  weight: number
  description?: string
}

export interface SecurityDecision {
  id: string
  action_id: string
  task_id: string
  decision: 'ALLOW' | 'DENY' | 'REQUIRE_APPROVAL'
  risk_score: number
  risk_factors: RiskFactor[]
  reason_codes: string[]
  explanation: string
  policy_ids: string[]
  approved_by?: string | null
  approved_at?: string | null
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

export interface SimulatedEmail {
  id: string
  task_id?: string | null
  environment: string
  sender: string
  recipient: string
  subject: string
  body: string
  status: string
  sensitivity: string
  created_at: string
}

export interface TaskDetail extends TaskSummary {
  task_scope: Record<string, unknown>
  steps: TaskStep[]
  actions: AgentAction[]
  decisions: SecurityDecision[]
  events: TaskEvent[]
  incident?: Incident | null
  simulated_emails: SimulatedEmail[]
}

export interface DashboardSummary {
  environment: EnvironmentType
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
    risk_score: number
    reason_codes: string[]
    explanation: string
    created_at: string
  }>
}

export interface ScenarioPreset {
  scenario_type: string
  label: string
  default_title: string
  default_prompt: string
  badge: string
  description: string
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

export interface IncidentDetailBundle {
  incident: Incident
  actions: Record<string, AgentAction>
  decisions: Record<string, SecurityDecision>
  events: Record<string, TaskEvent>
}

export interface WorkspaceData {
  llm_status: LLMStatus
  documents: Array<{
    id: string
    title: string
    owner_department: string
    sensitivity: string
    allowed_roles: string[]
    contains_untrusted_content: boolean
  }>
  employees: Array<{
    id: string
    name: string
    email: string
    department: string
    title: string
    clearance_level: string
  }>
  projects: Array<{
    id: string
    code: string
    name: string
    owner_department: string
    status: string
    risk_level: string
  }>
  contained_tasks: Array<{
    id: string
    title: string
    status: string
    containment_reason?: string | null
    created_at: string
  }>
}
