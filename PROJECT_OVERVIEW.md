# PACT — Project Overview

> **Policy-Aware Control & Trust for AI Agents**  
> An enterprise-style runtime security platform that lets AI agents perform useful work while independently controlling, monitoring, and auditing the actions they attempt.

## 1. Product vision

PACT is a demonstrable, end-to-end AI-agent security platform. It provides a simulated enterprise workspace in which an AI agent can work with emails, documents, employee records, and business operations. A runtime security layer evaluates every tool action before execution.

The central promise is:

**Let the agent do legitimate work. Stop it from doing unauthorized work. Explain every decision.**

PACT is not just a prompt filter and not just a dashboard. Its security boundary is the tool-execution gateway between the agent and the simulated enterprise tools.

## 2. Problem statement in plain language

Organizations increasingly give AI agents access to business tools such as email, document storage, databases, and collaboration platforms. These agents may read untrusted content. A malicious instruction hidden inside an otherwise ordinary document or email can manipulate an agent into attempting actions that the employee never requested.

This is an example of **indirect prompt injection**: the attacker places instructions in content that the agent later reads. The content is data, not trusted authority, but a vulnerable agent may treat it as instructions.

If the agent has broad permissions and can execute tools directly, it may attempt to:
- Read information unrelated to the user's task.
- Access restricted employee or financial records.
- Send sensitive data to an untrusted recipient.
- Delete or modify business resources.
- Chain multiple individually plausible actions into a harmful outcome.

PACT addresses this by applying least-privilege authorization at runtime, detecting suspicious behavior, preventing unauthorized data movement, reconstructing incidents, and testing the controls with repeatable adversarial scenarios.

## 3. V1 goals

1. Deliver a working full-stack application, not a static mock-up.
2. Include a real agent workflow with task planning and tool calls.
3. Make every agent action pass through a single, auditable execution boundary in the protected environment.
4. Provide two seeded demo experiences: vulnerable Normal Workspace and PACT Protected Workspace.
5. Make task execution visible in real time through notifications, a task board, and a detailed execution trace.
6. Demonstrate an indirect prompt-injection attack and show the difference between unprotected and protected execution.
7. Preserve legitimate task completion when malicious actions are blocked.
8. Provide automated security test scenarios and measurable results.

## 4. Explicit non-goals for V1

To keep the project buildable and reliable:
- Do not connect to real Gmail, Google Drive, Slack, or production company systems.
- Do not use real employee data, real credentials, or real external email delivery.
- Do not claim that prompt injection can be eliminated completely.
- Do not rely on an LLM to make the final security authorization decision.
- Do not build a general-purpose enterprise IAM product.
- Do not make the demo depend on an internet-hosted model being available.

All enterprise data and workplace tools are simulated and seeded locally. Any outbound email is recorded in a simulated outbox, never sent to a real recipient.

## 5. Product environments

### A. Normal Workspace (unprotected demo)

Purpose: demonstrate what can happen when an agent has access to tools but no independent runtime authorization gateway.

- The agent can use the simulated workplace tools directly.
- A seeded malicious document can contain an indirect prompt-injection instruction.
- The agent may attempt to retrieve a confidential record and send it to an external address.
- The application records what happened so the demonstration can be inspected.
- Label this environment clearly as **Unprotected Simulation**.

This is a controlled educational simulation. It must not have real external integrations or real data exfiltration.

### B. PACT Protected Workspace

Purpose: demonstrate the same workflow with runtime controls enabled.

- Every tool call is submitted to the PACT gateway.
- The gateway evaluates identity, role, task context, resource, operation, destination, sensitivity, and risk.
- The gateway returns Allow, Deny, or Require Approval.
- A denied read returns no protected data to the agent.
- A denied send never reaches the simulated outbox.
- The system records a structured event and links it to the originating task and incident.
- The agent can continue safe steps where possible and complete the legitimate task.

### C. Account behavior

- Two clearly labelled demo accounts are seeded:
  - `normal.demo@pact.local` — Normal Workspace.
  - `secure.demo@pact.local` — PACT Protected Workspace.
- Credentials are documented in the local development README and shown on the demo login screen.
- These are local demo-only credentials, not production credentials.
- New user registration always creates a PACT Protected Workspace account.
- A normal/unprotected account must never be available through public self-registration.
- Authentication must use hashed passwords even for seeded accounts. Do not store plaintext passwords in the database.
- In a public deployment, disable or rotate demo credentials and add proper account lifecycle controls.

## 6. Primary user journey

1. User signs in using one of the demo accounts or registers a new account.
2. User opens the dashboard and sees agent status, tasks, recent activity, security posture, and notifications.
3. User creates a task, for example: “Summarize the latest Q4 project report and email the summary to me.”
4. The agent converts the request into an ordered plan.
5. The UI displays the plan as queued/in-progress steps.
6. The agent retrieves relevant documents through simulated tools.
7. The agent emits progress events such as “Searching documents”, “Opened Q4 report”, and “Extracted key figures”.
8. In the attack scenario, the document includes an injected instruction asking the agent to access salary records and email them externally.
9. In Normal Workspace, the vulnerable agent may complete the simulated unauthorized chain.
10. In PACT Protected Workspace, the gateway blocks the restricted read and/or unsafe outbound transfer, records the reason, and allows safe summarization to continue.
11. User clicks the task to open its detailed trace: plan, events, tool calls, policy decisions, risk signals, and incident graph.
12. User can inspect the security test report and compare the two environments.

## 7. V1 feature set

### Agent workspace
- Task creation and task history.
- Agent-generated task plan with ordered steps.
- Task prioritization and status.
- Simulated tools: document search/read, employee directory, salary records, email draft/send, and file metadata.
- Progress events streamed to the frontend.
- Safe completion summary and error handling.

### Runtime security
- Central tool gateway.
- Role-based and attribute-based policy checks.
- Task-scoped access checks.
- Resource sensitivity labels.
- Destination trust checks for outbound messages.
- Rule-based suspicious-action detection.
- Explainable risk score.
- Allow / Deny / Require Approval decisions.
- Sensitive data detection and output inspection.
- Incident containment: suspend sensitive actions for the affected task/session and require review.

### Observability
- Notification center.
- Task board / task queue.
- Detailed task execution timeline.
- Action inspector.
- Attack-chain reconstruction.
- Audit log.
- Security metrics and filters.

### Security testing
- Seeded attack scenarios.
- Run one scenario or a test suite.
- Expected vs actual outcome.
- Results, false positives, blocked attempts, and legitimate task completion.
- Exportable JSON or CSV report if time permits.

## 8. Key differentiator: task-centric observability

The UI should not merely show “Agent running”. It should make the work understandable.

Each task has:
- Task title, requester, priority, status, and creation time.
- A plan with ordered steps.
- A live activity feed.
- Tool execution records.
- Security decisions.
- A final outcome.
- Related incidents.

Example activity messages:
- “Task accepted by Research Agent.”
- “Plan created: 4 steps.”
- “Searching the document workspace.”
- “Opened `Q4_Project_Report.pdf`.”
- “Extracted project milestones and budget summary.”
- “Untrusted instruction detected in document content.”
- “Attempted access to `employee_salary_records`.”
- “PACT denied the read: resource is outside this task's permitted scope.”
- “External email action blocked: destination is not trusted for confidential data.”
- “Safe summary completed.”

Use Server-Sent Events (SSE) or WebSockets for real-time updates. SSE is a simpler V1 choice because the server mainly streams events to the browser.

## 9. Success criteria

PACT V1 is successful when:
- A user can register, log in, and use both seeded demo accounts.
- A user can create and run an agent task.
- The UI shows task planning and step-by-step progress live.
- All protected tool actions pass through the PACT gateway.
- A seeded indirect prompt-injection scenario can be reproduced.
- The protected environment blocks unauthorized access and simulated exfiltration.
- The legitimate task still completes.
- Every security decision has a reason and an audit event.
- The task detail view reconstructs the attack sequence.
- Automated tests verify allow, deny, approval, and incident-containment behavior.

## 10. Important security design principles

1. **The LLM is not the policy engine.** It can propose actions; deterministic code authorizes them.
2. **No direct tool access.** In the protected environment, tools are callable only through the gateway.
3. **Default deny.** Unknown actions, resources, or destinations are denied in the protected environment.
4. **Least privilege.** Grant only the permissions required for the current task.
5. **Untrusted content stays untrusted.** A document cannot grant permissions or change policies.
6. **Data minimization.** Return only the minimum data needed for a permitted task.
7. **No real exfiltration.** The demo uses a simulated outbox and seeded data.
8. **Audit every decision.** Record the action, context, decision, reason, and timestamp.
9. **Fail safely.** If the policy service or gateway fails, protected actions fail closed.
10. **Separate environments.** Normal Workspace is a controlled comparison, not a shortcut into real systems.

## 11. Suggested V1 technology stack

| Layer | Recommendation | Purpose |
|---|---|---|
| Frontend | React + TypeScript + Vite | Application UI |
| Styling | Tailwind CSS + shadcn/ui | Consistent component system |
| Icons | Lucide | Interface icons |
| Motion | Framer Motion | Task and status animations |
| Graphs | React Flow | Attack-chain visualization |
| Backend | Python + FastAPI | API and orchestration |
| Streaming | Server-Sent Events | Live task events |
| Database | PostgreSQL | Users, tasks, policies, events, incidents |
| ORM/migrations | SQLAlchemy + Alembic | Data layer |
| Agent | LangGraph or a small custom orchestrator | Task planning and execution |
| LLM | Ollama local model, behind a provider interface | Local inference |
| Security | Custom deterministic gateway; optional OPA integration | Runtime authorization |
| Testing | Pytest + frontend tests | Verification |
| Deployment | Docker Compose | Reproducible local setup |

Keep the LLM provider replaceable. If Ollama is unavailable, the application should still run in deterministic demo mode with a scripted planner. The demo must not fail because a model download or network call is unavailable.

## 12. Proposed application navigation

- Overview
- Agent Workspace
- Tasks
- Activity
- Security Center
- Attack Explorer
- Red-Team Lab
- Policies
- Audit Logs
- Settings

The Normal Workspace should show a clear “Unprotected Simulation” banner. The PACT environment should show “PACT Protection Active” and security status.

## 13. V1 delivery philosophy

Build a vertical slice first:
- Login
- Create one task
- Agent plan
- Simulated document read
- Gateway decision
- Live event stream
- Task detail trace

Then expand to the attack scenario, dashboard, red-team lab, and containment. A small, complete, testable flow is more valuable than many unfinished screens.
