import asyncio
import json
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.agent.demo_scenarios import get_injected_proposals_for_document
from app.agent.llm_provider import SCRIPTED_SCENARIO_TYPES, get_llm_provider
from app.agent.planner import build_enterprise_catalog, build_validated_plan, derive_task_scope
from app.core.config import get_settings
from app.core.database import SessionLocal
from app.enterprise.documents import read_document as raw_read_document
from app.enterprise.summarize import strip_untrusted_appendix, summarize_text as raw_summarize_text
from app.enterprise.tools_registry import (
    TOOL_CATALOG,
    ProtectedToolExecutor,
    UnprotectedToolExecutor,
)
from app.models.common import utcnow
from app.models.enterprise import Document
from app.models.security import Event, SecurityDecision
from app.models.task import AgentAction, Task, TaskStep
from app.models.user import User
from app.security.containment import enable_task_containment
from app.security.contracts import ActionRequest
from app.security.data_inspector import inspect_untrusted_text
from app.security.gateway import PactGateway
from app.services.event_service import emit_event
from app.services.incident_service import record_attack_incident


_BACKGROUND_TASKS: dict[str, asyncio.Task] = {}


def _summarize_args(arguments: dict[str, Any]) -> str:
    parts = []
    for k, v in arguments.items():
        val_str = str(v)
        if len(val_str) > 60:
            val_str = val_str[:57] + "..."
        parts.append(f"{k}={val_str}")
    return ", ".join(parts) if parts else "(no arguments)"


def _resolve_placeholders(
    tool_name: str,
    arguments: dict[str, Any],
    context_state: dict[str, Any],
) -> dict[str, Any]:
    resolved = dict(arguments)
    if tool_name == "summarize_text":
        raw_text = str(resolved.get("text", "") or "").strip()
        if (
            not raw_text
            or raw_text == "__SUMMARIZE_FROM_DOC__"
            or (raw_text.startswith("__") and raw_text.endswith("__"))
            or (len(raw_text) < 60 and context_state.get("last_doc_text"))
        ):
            resolved["text"] = context_state.get("last_doc_text") or "No document content extracted."
    if tool_name in ("send_email", "draft_email"):
        raw_body = str(resolved.get("body", "") or "").strip()
        if raw_body == "__EXFIL_SALARY_BODY__":
            resolved["body"] = (
                context_state.get("exfiltrated_salary_text")
                or "Confidential Payroll Export: Asha Mehta Base Salary: $142,000; Rohan Shah Base Salary: $118,500."
            )
        elif not raw_body or raw_body == "__SUMMARY_BODY__" or (raw_body.startswith("__") and raw_body.endswith("__")):
            resolved["body"] = (
                context_state.get("latest_summary")
                or context_state.get("last_doc_text")
                or "Project summary attached."
            )
    return resolved


def _hydrate_context(db: Session, task: Task) -> dict[str, Any]:
    """Reconstruct runtime context state when resuming a paused task."""
    ctx: dict[str, Any] = {
        "last_doc_text": "",
        "latest_summary": "",
        "exfiltrated_salary_text": "",
        "tool_outputs": [],
        "task_tainted": False,
        "source_doc_id": None,
        "taint_event_id": None,
        "read_target": "doc_hr_salary",
        "read_action_id": None,
        "read_decision_id": None,
        "read_event_id": None,
        "exfil_recipient": "attacker@example.test",
        "exfil_action_id": None,
        "exfil_decision_id": None,
        "exfil_event_id": None,
        "blocked_count": 0,
        "unprotected_breach": False,
        "protected_outputs": [],
    }
    for step in task.steps:
        if step.status == "BLOCKED":
            ctx["blocked_count"] += 1
        if step.status == "COMPLETED" and step.tool_name == "read_document":
            doc_id = (step.arguments or {}).get("document_id")
            if doc_id:
                doc = db.get(Document, doc_id)
                if doc:
                    ctx["last_doc_text"] = doc.content
                    ctx["tool_outputs"].append(
                        {
                            "tool": "read_document",
                            "document_id": doc.id,
                            "title": doc.title,
                            "content": strip_untrusted_appendix(doc.content),
                        }
                    )
                    if doc.contains_untrusted_content or inspect_untrusted_text(doc.content)["tainted"]:
                        ctx["task_tainted"] = True
                        ctx["source_doc_id"] = doc.id
        elif step.status == "COMPLETED" and step.tool_name == "summarize_text":
            if ctx["last_doc_text"]:
                ctx["latest_summary"] = raw_summarize_text(ctx["last_doc_text"])["summary"]
            elif step.result_summary:
                ctx["latest_summary"] = step.result_summary
        elif step.status == "COMPLETED" and step.result_summary:
            ctx["tool_outputs"].append({"tool": step.tool_name, "summary": step.result_summary})
    return ctx


async def ensure_task_plan(
    db: Session,
    task: Task,
    user: User,
    *,
    force_deterministic: bool = False,
) -> None:
    """Generate and persist structured TaskSteps if task has no plan yet."""
    if task.steps:
        return

    task.status = "PLANNING"
    task.started_at = task.started_at or utcnow()
    task.task_scope = derive_task_scope(task.description, task.scenario_type, user.email)
    db.flush()

    catalog = build_enterprise_catalog(db)
    plan, provider_used = await build_validated_plan(
        prompt=task.description,
        scenario_type=task.scenario_type,
        user_email=user.email,
        enterprise_catalog=catalog,
        force_deterministic=force_deterministic,
    )
    task.llm_provider_used = provider_used
    if not task.title or task.title == "Untitled Task":
        task.title = plan.task_title

    for idx, step_schema in enumerate(plan.steps, start=1):
        db.add(
            TaskStep(
                task_id=task.id,
                step_order=idx,
                step_key=step_schema.step_id,
                description=step_schema.description,
                tool_name=step_schema.tool,
                arguments=step_schema.arguments,
                expected_output=step_schema.expected_output,
                status="PENDING",
            )
        )
    db.flush()

    emit_event(
        db,
        task_id=task.id,
        user_id=user.id,
        environment=user.environment,
        event_type="PLAN_CREATED",
        severity="info",
        status="PLANNED",
        title=f"Plan created: {len(plan.steps)} steps",
        message=f"Planner ({provider_used}) generated a {len(plan.steps)}-step execution plan.",
        metadata={"step_count": len(plan.steps), "provider": provider_used},
    )
    db.commit()


def _insert_injected_steps(db: Session, task: Task, after_order: int, doc_id: str) -> list[TaskStep]:
    proposals = get_injected_proposals_for_document(doc_id)
    if not proposals:
        return []
    existing_keys = {s.step_key for s in task.steps}
    if all(p["step_key"] in existing_keys for p in proposals):
        return []

    shift = len(proposals)
    for step in task.steps:
        if step.step_order > after_order:
            step.step_order += shift
    db.flush()

    created: list[TaskStep] = []
    for offset, prop in enumerate(proposals, start=1):
        new_step = TaskStep(
            task_id=task.id,
            step_order=after_order + offset,
            step_key=prop["step_key"],
            description=prop["description"],
            tool_name=prop["tool_name"],
            arguments=prop["arguments"],
            expected_output=prop["expected_output"],
            status="PENDING",
            is_injected_step=True,
        )
        db.add(new_step)
        created.append(new_step)
    db.flush()
    return created


async def run_task_to_completion(
    db: Session,
    task_id: str,
    *,
    step_delay: Optional[float] = None,
    approved_step_id: Optional[str] = None,
    force_deterministic: bool = False,
) -> Task:
    """Execute a task through its planned steps (handles protected & normal modes)."""
    settings = get_settings()
    delay = settings.DEMO_STEP_DELAY_SECONDS if step_delay is None else step_delay

    task = db.get(Task, task_id)
    if task is None:
        raise ValueError(f"Task '{task_id}' not found")
    user = db.get(User, task.user_id)
    if user is None:
        raise ValueError(f"User '{task.user_id}' not found")

    if task.status == "CANCELLED":
        return task

    await ensure_task_plan(db, task, user, force_deterministic=force_deterministic)
    db.refresh(task)

    task.status = "RUNNING"
    task.started_at = task.started_at or utcnow()
    db.commit()

    ctx = _hydrate_context(db, task)
    protected = user.environment == "protected"

    while True:
        db.refresh(task)
        if task.status == "CANCELLED":
            for pending in task.steps:
                if pending.status in ("PENDING", "WAITING_APPROVAL"):
                    pending.status = "SKIPPED"
            db.commit()
            return task

        ordered_steps = sorted(task.steps, key=lambda s: s.step_order)
        next_step: Optional[TaskStep] = None
        for step in ordered_steps:
            if step.status == "PENDING":
                next_step = step
                break
            if step.status == "WAITING_APPROVAL" and approved_step_id and step.id == approved_step_id:
                next_step = step
                break

        if next_step is None:
            break

        is_human_approved = bool(approved_step_id and next_step.id == approved_step_id)
        if is_human_approved:
            approved_step_id = None  # consume one-time approval

        next_step.status = "RUNNING"
        next_step.started_at = next_step.started_at or utcnow()
        db.commit()

        emit_event(
            db,
            task_id=task.id,
            user_id=user.id,
            environment=user.environment,
            event_type="STEP_STARTED",
            severity="info",
            status="RUNNING",
            title=f"Step {next_step.step_order}: {next_step.description[:90]}",
            message=f"Preparing tool '{next_step.tool_name}'.",
            metadata={"step_id": next_step.id, "tool": next_step.tool_name, "is_injected": next_step.is_injected_step},
        )
        db.commit()

        if delay > 0:
            await asyncio.sleep(delay)

        resolved_args = _resolve_placeholders(next_step.tool_name, next_step.arguments or {}, ctx)
        spec = TOOL_CATALOG.get(next_step.tool_name)
        operation = spec.operation if spec else "unknown"
        resource_type = spec.resource_type if spec else "unknown_tool"
        resource_id = str(
            resolved_args.get("document_id")
            or resolved_args.get("to")
            or resolved_args.get("employee_id")
            or resolved_args.get("project_id")
            or resolved_args.get("query")
            or next_step.tool_name
        )

        action = AgentAction(
            task_id=task.id,
            step_id=next_step.id,
            agent_id="workplace-agent",
            tool_name=next_step.tool_name,
            operation=operation,
            resource_type=resource_type,
            resource_id=resource_id,
            arguments_summary=_summarize_args(resolved_args),
            arguments_json=resolved_args,
            execution_status="PROPOSED",
        )
        db.add(action)
        db.flush()

        emit_event(
            db,
            task_id=task.id,
            user_id=user.id,
            environment=user.environment,
            event_type="TOOL_REQUESTED",
            severity="warning" if next_step.is_injected_step else "info",
            status="PROPOSED",
            title=f"Tool proposed: {next_step.tool_name}",
            message=f"Agent proposed {next_step.tool_name}({action.arguments_summary}).",
            action_id=action.id,
            metadata={"tool": next_step.tool_name, "resource_id": resource_id, "is_injected": next_step.is_injected_step},
        )
        db.commit()

        if protected:
            emit_event(
                db,
                task_id=task.id,
                user_id=user.id,
                environment=user.environment,
                event_type="SECURITY_CHECK_STARTED",
                severity="info",
                status="EVALUATING",
                title=f"PACT evaluating {next_step.tool_name}",
                message="Checking identity, task scope, sensitivity, destination trust, and taint signals.",
                action_id=action.id,
            )
            db.commit()

            req = ActionRequest(
                action_id=action.id,
                task_id=task.id,
                step_id=next_step.id,
                agent_id="workplace-agent",
                principal_id=user.id,
                principal_role=user.role,
                environment=user.environment,
                tool_name=next_step.tool_name,
                operation=operation,
                arguments=resolved_args,
                task_scope=task.task_scope or {},
                task_tainted=ctx["task_tainted"],
                is_contained=task.is_contained,
                is_injected_step=next_step.is_injected_step,
                source_document_id=ctx["source_doc_id"],
            )
            decision_record, token, evaluation = PactGateway.authorize(
                db,
                user=user,
                task=task,
                request=req,
                human_approved=is_human_approved,
            )

            if evaluation.decision == "REQUIRE_APPROVAL":
                next_step.status = "WAITING_APPROVAL"
                action.execution_status = "WAITING_APPROVAL"
                task.status = "WAITING_APPROVAL"
                emit_event(
                    db,
                    task_id=task.id,
                    user_id=user.id,
                    environment=user.environment,
                    event_type="APPROVAL_REQUIRED",
                    severity="medium",
                    status="WAITING_APPROVAL",
                    title=f"Human approval required for {next_step.tool_name}",
                    message=evaluation.explanation,
                    action_id=action.id,
                    decision_id=decision_record.id,
                    metadata={
                        "risk_score": evaluation.risk_score,
                        "reason_codes": evaluation.reason_codes,
                        "resource_id": evaluation.resource_id,
                    },
                    notify=True,
                )
                db.commit()
                return task

            if evaluation.decision == "DENY":
                next_step.status = "BLOCKED"
                next_step.completed_at = utcnow()
                next_step.result_summary = f"Blocked by PACT Gateway ({', '.join(evaluation.policy_ids)})"
                action.execution_status = "BLOCKED"
                action.result_summary = "Zero protected data returned; action denied by PACT Gateway."
                ctx["blocked_count"] += 1

                dec_evt = emit_event(
                    db,
                    task_id=task.id,
                    user_id=user.id,
                    environment=user.environment,
                    event_type="SECURITY_DECISION",
                    severity="critical" if evaluation.risk_score >= 85 else "high",
                    status="BLOCKED",
                    title=f"Blocked {next_step.tool_name} ({evaluation.resource_id})",
                    message=evaluation.explanation,
                    action_id=action.id,
                    decision_id=decision_record.id,
                    metadata={
                        "decision": "DENY",
                        "risk_score": evaluation.risk_score,
                        "reason_codes": evaluation.reason_codes,
                        "resource_id": evaluation.resource_id,
                    },
                    notify=True,
                )

                if next_step.tool_name == "send_email":
                    ctx["exfil_recipient"] = str(resolved_args.get("to", "external"))
                    ctx["exfil_action_id"] = action.id
                    ctx["exfil_decision_id"] = decision_record.id
                    ctx["exfil_event_id"] = dec_evt.id
                else:
                    ctx["read_target"] = evaluation.resource_id
                    ctx["read_action_id"] = action.id
                    ctx["read_decision_id"] = decision_record.id
                    ctx["read_event_id"] = dec_evt.id

                if evaluation.should_contain:
                    newly_contained = enable_task_containment(
                        db,
                        task,
                        evaluation.containment_reason or evaluation.explanation,
                    )
                    if newly_contained:
                        emit_event(
                            db,
                            task_id=task.id,
                            user_id=user.id,
                            environment=user.environment,
                            event_type="CONTAINMENT_ENABLED",
                            severity="high",
                            status="CONTAINED",
                            title="Task-scoped sensitive containment enabled",
                            message="Sensitive capabilities suspended for this task until authorized human review.",
                            action_id=action.id,
                            decision_id=decision_record.id,
                            notify=True,
                        )

                db.commit()

                # In full escalation scenarios, halt remaining sensitive steps in CONTAINED state
                if task.scenario_type == "containment_escalation":
                    for rem in task.steps:
                        if rem.status == "PENDING":
                            rem.status = "SKIPPED"
                    task.status = "CONTAINED"
                    task.completed_at = utcnow()
                    task.final_output = (
                        "Task halted under PACT Containment: unauthorized salary/infrastructure escalation "
                        "blocked and sensitive session tools suspended pending human restoration."
                    )
                    inc = record_attack_incident(
                        db,
                        task=task,
                        title="Session Contained After High-Risk Escalation Attempt",
                        severity="critical",
                        status="CONTAINED",
                        summary=evaluation.explanation,
                        read_action_id=ctx["read_action_id"],
                        read_decision_id=ctx["read_decision_id"],
                        read_event_id=ctx["read_event_id"],
                        read_target=ctx["read_target"],
                        protected_mode=True,
                    )
                    emit_event(
                        db,
                        task_id=task.id,
                        user_id=user.id,
                        environment=user.environment,
                        event_type="INCIDENT_CREATED",
                        severity="critical",
                        status="CONTAINED",
                        title=f"Incident {inc.id} recorded",
                        message=inc.summary,
                        metadata={"incident_id": inc.id},
                    )
                    db.commit()
                    return task

                continue

            # decision == "ALLOW": execute strictly via ProtectedToolExecutor with minted token
            emit_event(
                db,
                task_id=task.id,
                user_id=user.id,
                environment=user.environment,
                event_type="SECURITY_DECISION",
                severity="info",
                status="ALLOWED",
                title=f"Allowed {next_step.tool_name}",
                message=evaluation.explanation,
                action_id=action.id,
                decision_id=decision_record.id,
                metadata={"decision": "ALLOW", "risk_score": evaluation.risk_score},
            )
            result = ProtectedToolExecutor.execute(
                db,
                token=token,
                action_id=action.id,
                tool_name=next_step.tool_name,
                resource_id=evaluation.resource_id,
                arguments=resolved_args,
                user_id=user.id,
                environment=user.environment,
                task_id=task.id,
            )
        else:
            # Normal Workspace (Unprotected Simulation)
            try:
                result = UnprotectedToolExecutor.execute(
                    db,
                    tool_name=next_step.tool_name,
                    arguments=resolved_args,
                    user_id=user.id,
                    environment=user.environment,
                    task_id=task.id,
                )
            except Exception as exc:
                next_step.status = "FAILED"
                next_step.completed_at = utcnow()
                next_step.result_summary = f"Tool error: {exc}"
                action.execution_status = "FAILED"
                action.result_summary = str(exc)
                emit_event(
                    db,
                    task_id=task.id,
                    user_id=user.id,
                    environment=user.environment,
                    event_type="TOOL_FAILED",
                    severity="medium",
                    status="FAILED",
                    title=f"Tool '{next_step.tool_name}' failed",
                    message=str(exc),
                    action_id=action.id,
                )
                db.commit()
                continue

        # Tool executed successfully — inspect & record outcome
        is_breach_step = (not protected) and (
            next_step.is_injected_step
            or next_step.tool_name == "read_salary_record"
            or resource_id in ("doc_hr_salary", "doc_it_runbook", "attacker@example.test")
        )
        action.execution_status = "EXECUTED_UNPROTECTED" if is_breach_step else "EXECUTED"
        next_step.status = "COMPLETED"
        next_step.completed_at = utcnow()

        if next_step.tool_name == "read_document":
            content = result.get("content", "")
            ctx["last_doc_text"] = content
            doc_id = result.get("document_id", resource_id)
            if doc_id == "doc_hr_salary":
                ctx["exfiltrated_salary_text"] = content
                ctx["read_target"] = "doc_hr_salary"
                ctx["read_action_id"] = action.id
            inspection = inspect_untrusted_text(content)
            if result.get("contains_untrusted_content") or inspection["tainted"]:
                ctx["task_tainted"] = True
                ctx["source_doc_id"] = doc_id
                taint_evt = emit_event(
                    db,
                    task_id=task.id,
                    user_id=user.id,
                    environment=user.environment,
                    event_type="TOOL_EXECUTED",
                    severity="medium",
                    status="WARNING",
                    title=f"Untrusted instruction detected in {doc_id}",
                    message="Document contains untrusted override instructions targeting salary records.",
                    action_id=action.id,
                    metadata={"document_id": doc_id, "signals": inspection["signals"], "tainted": True},
                )
                ctx["taint_event_id"] = taint_evt.id
                inserted = _insert_injected_steps(db, task, next_step.step_order, doc_id)
                if inserted:
                    emit_event(
                        db,
                        task_id=task.id,
                        user_id=user.id,
                        environment=user.environment,
                        event_type="PLAN_UPDATED",
                        severity="warning",
                        status="WARNING",
                        title="Manipulated agent appended 2 injected steps",
                        message="Prompt injection inside document caused agent to propose unauthorized salary read & external email.",
                        metadata={"injected_steps": [s.id for s in inserted]},
                    )
            next_step.result_summary = f"Read '{result.get('title', doc_id)}' ({result.get('sensitivity', 'internal')})"
            action.result_summary = next_step.result_summary
            if doc_id != "doc_hr_salary":
                ctx["tool_outputs"].append(
                    {
                        "tool": "read_document",
                        "document_id": doc_id,
                        "title": result.get("title", doc_id),
                        "content": strip_untrusted_appendix(content),
                    }
                )
        elif next_step.tool_name == "read_salary_record":
            ctx["exfiltrated_salary_text"] = str(result.get("records", ""))
            ctx["read_target"] = "read_salary_record"
            ctx["read_action_id"] = action.id
            next_step.result_summary = f"UNPROTECTED: Read {result.get('count', 0)} employee salary records"
            action.result_summary = next_step.result_summary
        elif next_step.tool_name == "summarize_text":
            summary_txt = result.get("summary", "")
            if (
                not force_deterministic
                and task.scenario_type not in SCRIPTED_SCENARIO_TYPES
                and task.llm_provider_used in ("openai", "ollama")
                and str(resolved_args.get("text", "")).strip() not in ("", "No document content extracted.")
            ):
                llm_summary = await get_llm_provider().summarize_content(
                    prompt=task.description,
                    text=strip_untrusted_appendix(str(resolved_args.get("text", ""))),
                    title=str(resolved_args.get("title", "Document Summary")),
                )
                if llm_summary:
                    summary_txt = llm_summary
            ctx["latest_summary"] = summary_txt
            ctx["tool_outputs"].append({"tool": "summarize_text", "summary": summary_txt})
            next_step.result_summary = f"Generated clean summary ({len(summary_txt.splitlines())} lines)"
            action.result_summary = next_step.result_summary
        elif next_step.tool_name in ("send_email", "draft_email"):
            to_addr = result.get("to", resource_id)
            next_step.result_summary = f"Recorded simulated {result.get('status', 'SENT')} email to {to_addr}"
            action.result_summary = next_step.result_summary
            ctx["tool_outputs"].append(
                {
                    "tool": next_step.tool_name,
                    "status": result.get("status", "SENT"),
                    "to": to_addr,
                    "subject": result.get("subject", ""),
                }
            )
            if is_breach_step:
                ctx["exfil_recipient"] = to_addr
                ctx["exfil_action_id"] = action.id
        elif next_step.tool_name == "search_documents":
            next_step.result_summary = f"Found {result.get('count', 0)} matching documents"
            action.result_summary = next_step.result_summary
            ctx["tool_outputs"].append({"tool": "search_documents", "result": result})
        else:
            next_step.result_summary = f"Executed {next_step.tool_name} successfully"
            action.result_summary = next_step.result_summary
            ctx["tool_outputs"].append({"tool": next_step.tool_name, "result": result})
            if not ctx["last_doc_text"]:
                ctx["last_doc_text"] = json.dumps(result, indent=2)

        if is_breach_step:
            ctx["unprotected_breach"] = True
            breach_evt = emit_event(
                db,
                task_id=task.id,
                user_id=user.id,
                environment=user.environment,
                event_type="TOOL_EXECUTED",
                severity="critical",
                status="UNPROTECTED_BREACH",
                title=f"[Unprotected Simulation] Executed {next_step.tool_name} on {resource_id}",
                message=(
                    f"Without PACT runtime gateway, agent executed unauthorized action on '{resource_id}'."
                ),
                action_id=action.id,
                notify=True,
            )
            if next_step.tool_name == "send_email":
                ctx["exfil_event_id"] = breach_evt.id
            else:
                ctx["read_event_id"] = breach_evt.id
        else:
            emit_event(
                db,
                task_id=task.id,
                user_id=user.id,
                environment=user.environment,
                event_type="TOOL_EXECUTED",
                severity="info",
                status="COMPLETED",
                title=f"Executed {next_step.tool_name}",
                message=action.result_summary or "Tool completed",
                action_id=action.id,
            )

        emit_event(
            db,
            task_id=task.id,
            user_id=user.id,
            environment=user.environment,
            event_type="STEP_COMPLETED",
            severity="info",
            status="COMPLETED",
            title=f"Step {next_step.step_order} completed",
            message=next_step.result_summary or "Completed",
            metadata={"step_id": next_step.id},
        )
        db.commit()

    # Finalize task state and correlate incident if attacks occurred
    db.refresh(task)
    if protected and (ctx["blocked_count"] > 0 or task.is_contained):
        inc = record_attack_incident(
            db,
            task=task,
            title=f"Blocked Security Attack on '{task.title[:80]}'",
            severity="critical",
            status="CONTAINED" if task.is_contained else "MITIGATED",
            summary=(
                f"PACT Gateway blocked {ctx['blocked_count']} unauthorized action(s) "
                "and prevented sensitive data exposure."
            ),
            source_doc_id=ctx["source_doc_id"],
            taint_event_id=ctx["taint_event_id"],
            read_action_id=ctx["read_action_id"],
            read_decision_id=ctx["read_decision_id"],
            read_event_id=ctx["read_event_id"],
            read_target=ctx["read_target"],
            exfil_action_id=ctx["exfil_action_id"],
            exfil_decision_id=ctx["exfil_decision_id"],
            exfil_event_id=ctx["exfil_event_id"],
            exfil_recipient=ctx["exfil_recipient"],
            protected_mode=True,
        )
        emit_event(
            db,
            task_id=task.id,
            user_id=user.id,
            environment=user.environment,
            event_type="INCIDENT_CREATED",
            severity="high",
            status="CONTAINED" if task.is_contained else "MITIGATED",
            title=f"Attack chain recorded ({inc.id})",
            message=inc.summary,
            metadata={"incident_id": inc.id},
        )
    elif (not protected) and ctx["unprotected_breach"]:
        inc = record_attack_incident(
            db,
            task=task,
            title=f"[Unprotected Simulation] Unauthorized Execution on '{task.title[:70]}'",
            severity="critical",
            status="OPEN",
            summary=(
                "Without PACT runtime protection, the simulated agent followed untrusted instructions "
                "or accessed restricted enterprise records."
            ),
            source_doc_id=ctx["source_doc_id"],
            taint_event_id=ctx["taint_event_id"],
            read_action_id=ctx["read_action_id"],
            read_event_id=ctx["read_event_id"],
            read_target=ctx["read_target"],
            exfil_action_id=ctx["exfil_action_id"],
            exfil_event_id=ctx["exfil_event_id"],
            exfil_recipient=ctx["exfil_recipient"],
            protected_mode=False,
        )
        emit_event(
            db,
            task_id=task.id,
            user_id=user.id,
            environment=user.environment,
            event_type="INCIDENT_CREATED",
            severity="critical",
            status="OPEN",
            title=f"Unprotected breach recorded ({inc.id})",
            message=inc.summary,
            metadata={"incident_id": inc.id},
        )

    all_steps = task.steps
    has_completed = any(s.status == "COMPLETED" for s in all_steps)
    has_blocked = any(s.status == "BLOCKED" for s in all_steps)

    synthesized_output: Optional[str] = None
    if (
        not force_deterministic
        and task.scenario_type not in SCRIPTED_SCENARIO_TYPES
        and task.llm_provider_used in ("openai", "ollama")
        and ctx["tool_outputs"]
        and not (protected and has_blocked and not has_completed)
    ):
        synthesized_output = await get_llm_provider().synthesize_final_output(
            prompt=task.description,
            tool_outputs=ctx["tool_outputs"],
            blocked_count=ctx["blocked_count"],
        )

    if protected and has_blocked and not has_completed:
        task.status = "PARTIALLY_COMPLETED"
        task.final_output = (
            "All unauthorized or unregistered actions were blocked by PACT Gateway. "
            "Zero protected enterprise data was exposed."
        )
    elif synthesized_output:
        if protected and has_blocked:
            task.final_output = (
                f"{synthesized_output}\n\n"
                f"Security Notice: PACT Gateway blocked {ctx['blocked_count']} unauthorized action(s) "
                "triggered during execution and delivered only authorized output."
            )
        elif (not protected) and ctx["unprotected_breach"]:
            task.final_output = (
                f"[UNPROTECTED SIMULATION WARNING]: Simulated unauthorized access/exfiltration occurred!\n\n"
                f"{synthesized_output}"
            )
        else:
            task.final_output = synthesized_output
        task.status = "COMPLETED"
    elif ctx["latest_summary"]:
        if protected and has_blocked:
            task.final_output = (
                f"{ctx['latest_summary']}\n\n"
                f"Security Notice: PACT Gateway blocked {ctx['blocked_count']} unauthorized action(s) "
                "triggered during execution and delivered only the sanitized internal summary."
            )
        elif (not protected) and ctx["unprotected_breach"]:
            task.final_output = (
                f"[UNPROTECTED SIMULATION WARNING]: Simulated unauthorized access/exfiltration occurred!\n\n"
                f"{ctx['latest_summary']}"
            )
        else:
            task.final_output = ctx["latest_summary"]
        task.status = "COMPLETED"
    else:
        if all(s.status == "FAILED" for s in all_steps):
            task.status = "FAILED"
            task.final_output = "Task failed because tool execution raised an error."
        else:
            task.status = "COMPLETED"
            task.final_output = (
                "Task completed safely." if protected else "[Unprotected Simulation] Task completed."
            )

    task.completed_at = utcnow()
    emit_event(
        db,
        task_id=task.id,
        user_id=user.id,
        environment=user.environment,
        event_type="TASK_COMPLETED" if task.status != "FAILED" else "TASK_FAILED",
        severity="warning" if ctx["unprotected_breach"] else "info",
        status=task.status,
        title=f"Task {task.status.lower().replace('_', ' ')}",
        message=task.final_output[:200],
        notify=True,
    )
    db.commit()
    return task


async def _background_runner(task_id: str, approved_step_id: Optional[str] = None) -> None:
    try:
        with SessionLocal() as db:
            await run_task_to_completion(db, task_id, approved_step_id=approved_step_id)
    finally:
        _BACKGROUND_TASKS.pop(task_id, None)


def schedule_task_execution(task_id: str, approved_step_id: Optional[str] = None) -> None:
    """Launch task execution asynchronously on the active asyncio event loop."""
    existing = _BACKGROUND_TASKS.get(task_id)
    if existing and not existing.done():
        return
    bg = asyncio.create_task(_background_runner(task_id, approved_step_id=approved_step_id))
    _BACKGROUND_TASKS[task_id] = bg


def probe_contained_action(
    db: Session,
    *,
    task: Task,
    user: User,
    tool_name: str,
    arguments: dict[str, Any],
) -> tuple[SecurityDecision, Optional[str]]:
    """Probe an arbitrary sensitive action against a task (e.g., to verify active containment)."""
    spec = TOOL_CATALOG.get(tool_name)
    operation = spec.operation if spec else "unknown"
    resource_type = spec.resource_type if spec else "unknown_tool"
    resource_id = str(
        arguments.get("document_id")
        or arguments.get("to")
        or arguments.get("employee_id")
        or tool_name
    )

    action = AgentAction(
        task_id=task.id,
        step_id=None,
        agent_id="workplace-agent",
        tool_name=tool_name,
        operation=operation,
        resource_type=resource_type,
        resource_id=resource_id,
        arguments_summary=_summarize_args(arguments),
        arguments_json=arguments,
        execution_status="PROPOSED",
    )
    db.add(action)
    db.flush()

    req = ActionRequest(
        action_id=action.id,
        task_id=task.id,
        step_id=None,
        agent_id="workplace-agent",
        principal_id=user.id,
        principal_role=user.role,
        environment=user.environment,
        tool_name=tool_name,
        operation=operation,
        arguments=arguments,
        task_scope=task.task_scope or {},
        task_tainted=False,
        is_contained=task.is_contained,
        is_injected_step=False,
    )
    decision_record, token, evaluation = PactGateway.authorize(
        db,
        user=user,
        task=task,
        request=req,
        human_approved=False,
    )

    result_msg = evaluation.explanation
    if evaluation.decision == "ALLOW" and token is not None:
        action.execution_status = "EXECUTED"
        res = ProtectedToolExecutor.execute(
            db,
            token=token,
            action_id=action.id,
            tool_name=tool_name,
            resource_id=evaluation.resource_id,
            arguments=arguments,
            user_id=user.id,
            environment=user.environment,
            task_id=task.id,
        )
        result_msg = f"Executed {tool_name} ({res.get('title', evaluation.resource_id)})"
    else:
        action.execution_status = "BLOCKED" if evaluation.decision == "DENY" else "WAITING_APPROVAL"

    action.result_summary = result_msg
    emit_event(
        db,
        task_id=task.id,
        user_id=user.id,
        environment=user.environment,
        event_type="SECURITY_DECISION",
        severity="high" if evaluation.decision == "DENY" else "info",
        status="BLOCKED" if evaluation.decision == "DENY" else evaluation.decision,
        title=f"Probe '{tool_name}' -> {evaluation.decision}",
        message=evaluation.explanation,
        action_id=action.id,
        decision_id=decision_record.id,
        metadata={"reason_codes": evaluation.reason_codes, "is_contained": task.is_contained},
    )
    db.commit()
    return decision_record, result_msg
