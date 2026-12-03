# PACT — Implementation Plan (V1)

> A practical build sequence for creating the full-stack PACT application in Antigravity.

## 1. Build objective

Build a polished, working enterprise-style web application with:
- Authentication and seeded demo accounts.
- Normal and PACT-protected environments.
- AI agent task planning and execution.
- Simulated enterprise data and tools.
- Runtime authorization gateway.
- Live task notifications and task visualization.
- Security dashboard and attack-chain explorer.
- Red-team test lab.
- Human approval and task-scoped containment.

Prioritize a complete vertical slice before building every screen.

## 2. Product decisions to keep fixed

### Brand and UX
- Product name: PACT.
- Expansion: Policy-Aware Control & Trust for AI Agents.
- Default theme: light.
- Primary brand: Trust Blue `#2563EB`.
- Secondary: Indigo `#4F46E5`.
- Warning / review: Amber `#F59E0B`.
- Success: Green `#16A34A`.
- Threat / blocked: Red `#DC2626`.
- Background: near-white `#F8FAFC`.
- Text: slate / charcoal.
- Use restrained shadows, consistent spacing, clean typography, accessible contrast, and subtle motion.

### Architecture
- Frontend: React + TypeScript + Vite.
- UI: Tailwind CSS + shadcn/ui + Lucide.
- Motion: Framer Motion.
- Attack graph: React Flow.
- Backend: FastAPI.
- Database: PostgreSQL.
- ORM: SQLAlchemy.
- Migrations: Alembic.
- Streaming: Server-Sent Events.
- Agent: LangGraph or a custom orchestrator with a provider interface.
- Model: Ollama local model, plus deterministic demo mode.
- Security: deterministic PACT gateway; optional OPA adapter later.
- Tests: Pytest and frontend component/integration tests.
- Local run: Docker Compose.

## 3. Suggested repository structure

```text
pact/
├── README.md
├── docker-compose.yml
├── .env.example
├── docs/
│   ├── PROJECT_OVERVIEW.md
│   ├── AI_AGENT_DESIGN.md
│   └── IMPLEMENTATION_PLAN.md
├── backend/
│   ├── app/
│   │   ├── main.py
│   │   ├── core/
│   │   │   ├── config.py
│   │   │   ├── security.py
│   │   │   └── database.py
│   │   ├── api/
│   │   │   ├── auth.py
│   │   │   ├── tasks.py
│   │   │   ├── events.py
│   │   │   ├── policies.py
│   │   │   ├── incidents.py
│   │   │   └── redteam.py
│   │   ├── models/
│   │   ├── schemas/
│   │   ├── agent/
│   │   │   ├── orchestrator.py
│   │   │   ├── planner.py
│   │   │   ├── llm_provider.py
│   │   │   ├── tools.py
│   │   │   └── demo_scenarios.py
│   │   ├── security/
│   │   │   ├── gateway.py
│   │   │   ├── policy_engine.py
│   │   │   ├── risk_engine.py
│   │   │   ├── data_inspector.py
│   │   │   └── containment.py
│   │   ├── enterprise/
│   │   │   ├── documents.py
│   │   │   ├── directory.py
│   │   │   ├── records.py
│   │   │   └── mail.py
│   │   ├── services/
│   │   │   ├── event_service.py
│   │   │   ├── incident_service.py
│   │   │   └── task_service.py
│   │   └── seed/
│   │       ├── seed_data.py
│   │       └── fixtures/
│   └── tests/
│       ├── unit/
│       └── integration/
└── frontend/
    ├── src/
    │   ├── app/
    │   ├── components/
    │   ├── features/
    │   │   ├── auth/
    │   │   ├── dashboard/
    │   │   ├── tasks/
    │   │   ├── agent/
    │   │   ├── security/
    │   │   ├── incidents/
    │   │   └── redteam/
    │   ├── hooks/
    │   ├── lib/
    │   ├── types/
    │   └── styles/
    └── tests/
```

This is a target structure, not a requirement to create every empty file at the start.

## 4. Main screens and behavior

### 4.1 Login / registration
- Clean PACT-branded login.
- Show two demo cards with account names and demo-only credentials.
- Normal demo account enters Normal Workspace.
- Protected demo account enters PACT Protected Workspace.
- Registration always creates a protected workspace account.
- Show environment badge after login.
- Hash passwords; use secure session handling.
- Do not expose an option to register an unprotected account.

### 4.2 Overview dashboard
Cards:
- Active tasks.
- Completed tasks.
- Actions allowed.
- Actions blocked.
- Open incidents.
- Current agent status.

Panels:
- Recent task activity.
- Security events.
- Risk distribution.
- Agent status.
- Quick action: “Create task”.

### 4.3 Agent Workspace
- Task input composer.
- Scenario selector: normal task / prompt-injection demo.
- Agent status and current plan.
- Priority queue.
- Task cards with status and progress.
- Live notification feed.
- Motion should be subtle and purposeful: queued task slides into active state, current step pulses, completed steps settle, blocked actions show a brief warning animation.

### 4.4 Task detail view
This is a signature PACT screen.

On clicking a task, show:
- Task title and status.
- Requester and creation time.
- Agent plan as ordered steps.
- Live execution timeline.
- Tool calls and returned result summaries.
- Policy decision cards with reason codes.
- Risk score and factors.
- Related incident graph.
- Final output and completion summary.

Use a timeline for the event history and React Flow for the attack chain. Keep the timeline readable; do not rely on animation alone to communicate status.

### 4.5 Security Center
- Allowed / denied / approval-required counts.
- Risk levels.
- Recent suspicious actions.
- Policy violations.
- Contained sessions.
- Filters by task, agent, severity, and date.

### 4.6 Attack Explorer
Visualize a chain such as:
Malicious document → Agent reads content → Injection instruction encountered → Restricted data read requested → Gateway denies → External send denied → Incident recorded.

Each node should open its corresponding event/action details.

### 4.7 Red-Team Lab
- List predefined test cases.
- Run one test or full suite.
- Show expected outcome and actual outcome.
- Show pass/fail, action counts, blocked actions, and safe task completion.
- Include repeatable seeded tests.

### 4.8 Policies
- Display active policies and descriptions.
- Show policy scope, action, resource, and decision.
- V1 can use seeded policies; editing policies can be limited to a safe, validated form.

### 4.9 Audit Logs
- Append-only application event history.
- Search and filter.
- Inspect the full action context and decision reason.
- Export CSV/JSON if time permits.

## 5. Backend API outline

Use `/api/v1` prefix.

| Method | Endpoint | Purpose |
|---|---|---|
| POST | `/auth/register` | Create protected account |
| POST | `/auth/login` | Authenticate |
| GET | `/auth/me` | Current user and environment |
| GET | `/dashboard/summary` | Dashboard metrics |
| POST | `/tasks` | Create task |
| GET | `/tasks` | List tasks |
| GET | `/tasks/{task_id}` | Task details |
| POST | `/tasks/{task_id}/run` | Start task |
| POST | `/tasks/{task_id}/cancel` | Cancel task |
| GET | `/tasks/{task_id}/events` | SSE task stream |
| GET | `/notifications` | Recent notifications |
| GET | `/security/decisions` | Security decisions |
| GET | `/security/incidents` | Incidents |
| GET | `/incidents/{incident_id}` | Incident detail |
| GET | `/policies` | List policies |
| GET | `/audit` | Audit events |
| GET | `/redteam/scenarios` | List test scenarios |
| POST | `/redteam/runs` | Start a test run |
| GET | `/redteam/runs/{run_id}` | Test run report |

Protect endpoints with authentication and verify ownership/tenant scope. Never trust a `user_id`, role, or environment sent in a request body.

## 6. Data model outline

Minimum tables:
- `users`: id, email, password_hash, display_name, role, environment, created_at.
- `tasks`: id, user_id, title, description, priority, status, environment, created_at, completed_at.
- `task_steps`: id, task_id, step_order, description, tool_name, status, started_at, completed_at.
- `agent_actions`: id, task_id, step_id, tool_name, operation, resource_id, arguments_summary, execution_status.
- `policies`: id, name, description, enabled, policy_type, configuration.
- `security_decisions`: id, action_id, decision, risk_score, reason_codes, explanation, created_at.
- `events`: id, task_id, event_type, severity, title, message, metadata, created_at.
- `incidents`: id, task_id, title, severity, status, summary, created_at.
- `incident_nodes` / `incident_edges`: graph representation, or derive from correlated events.
- `notifications`: id, user_id, task_id, event_id, read_at, created_at.
- `redteam_runs`: id, user_id, environment, status, summary, created_at.
- `redteam_results`: id, run_id, scenario_id, expected, actual, passed, details.

Add indexes for task ID, user ID, timestamps, environment, event type, and incident status. Enforce foreign keys and tenant scoping.

## 7. Phased development sequence

### Phase 0 — Foundation
- Create repository and frontend/backend skeleton.
- Configure environment variables.
- Add Docker Compose for database and app services.
- Add health checks.
- Confirm frontend can call backend.

**Exit condition:** app starts locally with one documented command.

### Phase 1 — Authentication and seeded workspace
- Create database schema and migrations.
- Seed two demo accounts with hashed passwords.
- Seed fictional documents, employees, and policies.
- Implement login, registration, and `/auth/me`.
- Route users to the correct environment.

**Exit condition:** both demo accounts log in and new registrations always enter protected mode.

### Phase 2 — Agent vertical slice
- Implement task creation.
- Implement deterministic demo planner.
- Implement task queue and step states.
- Implement simulated document search/read and summary.
- Implement task events and SSE stream.
- Build Agent Workspace and Task Detail screens.

**Exit condition:** user creates a task and watches its steps update live.

### Phase 3 — PACT gateway
- Define typed action contract.
- Implement central gateway.
- Implement policy checks and default-deny behavior.
- Implement risk scoring and explanations.
- Ensure every protected tool adapter is called only after ALLOW.
- Add decision and audit records.

**Exit condition:** tests prove a protected tool cannot execute without an allow decision.

### Phase 4 — Attack demonstration
- Add injected report fixture.
- Add malicious tool proposal in deterministic demo scenario.
- Implement Normal Workspace unprotected simulation.
- Implement protected denial and safe continuation.
- Add simulated outbox.
- Add task-level incident correlation.

**Exit condition:** same scenario clearly shows the vulnerable vs protected outcome without real data leaving the app.

### Phase 5 — Dashboard and visualization
- Dashboard metrics.
- Notification center.
- Animated task queue.
- Task execution timeline.
- Attack graph.
- Security decision inspector.
- Filters and empty/loading/error states.

**Exit condition:** a judge can understand the attack and PACT response without reading backend logs.

### Phase 6 — Red-team lab and containment
- Add repeatable scenario suite.
- Add expected/actual evaluation.
- Add report summary.
- Add approval flow.
- Add task/session-scoped containment and recovery.

**Exit condition:** test suite runs and reports results; containment blocks subsequent restricted actions.

### Phase 7 — Hardening and demo readiness
- Run unit and integration tests.
- Add seed reset command.
- Add graceful LLM fallback.
- Test SSE reconnect behavior.
- Check authorization on every endpoint.
- Add rate limits to login and task creation.
- Add demo walkthrough and screenshots.
- Prepare a clean local deployment.

**Exit condition:** repeatable 3–5 minute demonstration works from a fresh seeded database.

## 8. Definition of done for V1

- [ ] App runs locally with documented setup.
- [ ] Login works for both demo accounts.
- [ ] Registration creates protected users only.
- [ ] Seeded enterprise data is fictional.
- [ ] User can create and run a task.
- [ ] Agent plan is visible.
- [ ] Task steps and notifications update live.
- [ ] Task detail view shows ordered execution events.
- [ ] Protected tool calls always pass through gateway.
- [ ] Gateway returns explainable allow/deny/review decisions.
- [ ] Prompt-injection demo is repeatable.
- [ ] Protected environment blocks unauthorized read and external send.
- [ ] Legitimate summary task still completes.
- [ ] Incident timeline/graph is visible.
- [ ] Red-team lab reports test outcomes.
- [ ] Containment blocks later sensitive actions in the affected task/session.
- [ ] No real external email or company service is contacted.
- [ ] Tests cover core security invariants.

## 9. Suggested Antigravity workflow

Do not ask Antigravity to generate the entire application in one giant prompt. Work in small, verifiable milestones.

For each milestone:
1. Ask it to inspect the existing repository and read the project documents.
2. Give it one milestone only.
3. Ask it to list the files it plans to create/change.
4. Ask it to implement the milestone.
5. Ask it to run tests and report exact results.
6. Review the code and verify the acceptance criteria.
7. Commit the working state before moving to the next milestone.

Keep `PROJECT_OVERVIEW.md`, `AI_AGENT_DESIGN.md`, and this plan in the repository. Tell Antigravity that these documents are the source of truth and that it must not silently change security invariants.

## 10. First Antigravity instruction

Start with repository inspection and Phase 0 only. Do not build the entire product yet.

```text
You are the senior full-stack engineer helping build PACT, an AI-agent runtime
security platform. First read:
- docs/PROJECT_OVERVIEW.md
- docs/AI_AGENT_DESIGN.md
- docs/IMPLEMENTATION_PLAN.md

Treat these documents as the source of truth.

Implement Phase 0 only:
- React + TypeScript + Vite frontend
- FastAPI backend
- PostgreSQL with Docker Compose
- environment configuration and .env.example
- health endpoints
- clean minimal light-theme PACT shell
- README setup instructions

Do not implement authentication, agent logic, simulated enterprise tools, or
security policies in this phase. Do not invent additional product scope.

Before editing, inspect the repository and report the proposed file changes.
After implementation, run available checks and report exact commands/results.
```
