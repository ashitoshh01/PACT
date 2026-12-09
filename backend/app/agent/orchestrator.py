import asyncio
import json
import re
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.agent.conversation_context import (
    build_conversation_context,
    build_fetch_summary_and_suggestions,
)
from app.agent.llm_provider import FallbackLLMRouter
from app.agent.planner import build_task_contract_and_catalog, build_validated_plan
from app.core.config import get_settings
from app.core.database import SessionLocal
from app.enterprise.tools_registry import TOOL_CATALOG, ProtectedToolExecutor
from app.models.common import utcnow
from app.models.conversation import Conversation, Message
from app.models.security import DataProvenanceRecord, Event, SecurityDecision
from app.models.task import AgentAction, Task, TaskStep
from app.models.user import User
from app.security.containment import enable_task_containment
from app.security.contracts import ActionRequest
from app.security.data_inspector import inspect_untrusted_text
from app.security.gateway import PactGateway
from app.security.intent_contract import create_authorized_amendment
from app.security.rbac import get_role_profile
from app.security.rebac import resolve_resource_record
from app.services.event_service import emit_event
from app.services.incident_service import record_attack_incident


_BACKGROUND_TASKS: dict[str, asyncio.Task] = {}
_BINDING_RE = re.compile(r"^\{\{\s*([A-Za-z0-9_.-]+)\s*\}\}$")


def _summarize_args(arguments: dict[str, Any]) -> str:
    parts = []
    for k, v in arguments.items():
        val_str = str(v)
        if len(val_str) > 64:
            val_str = val_str[:61] + "..."
        parts.append(f"{k}={val_str}")
    return ", ".join(parts) if parts else "(no arguments)"


def _lookup_path(root: dict[str, Any], path_parts: list[str]) -> Any:
    cur: Any = root
    for part in path_parts:
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return None
    return cur


def resolve_step_bindings(
    arguments: dict[str, Any],
    input_bindings: dict[str, Any],
    step_outputs: dict[str, dict[str, Any]],
    step_provenance_ids: dict[str, str],
) -> tuple[dict[str, Any], list[str]]:
    """Safely resolve {{step_k.output.field}} bindings without eval/exec and track parent provenance IDs."""
    resolved = dict(arguments or {})
    parent_ids: list[str] = []

    def _resolve_value(val: Any) -> Any:
        if isinstance(val, str):
            m = _BINDING_RE.match(val.strip())
            if m:
                expr = m.group(1)
                parts = expr.split(".")
                step_key = parts[0]
                if step_key in step_provenance_ids:
                    parent_ids.append(step_provenance_ids[step_key])
                out_obj = step_outputs.get(step_key)
                if out_obj is None:
                    return val
                if len(parts) >= 2 and parts[1] == "output":
                    sub_parts = parts[2:]
                else:
                    sub_parts = parts[1:]
                found = _lookup_path(out_obj, sub_parts) if sub_parts else out_obj
                return found if found is not None else val
            return val
        if isinstance(val, dict):
            return {k: _resolve_value(v) for k, v in val.items()}
        if isinstance(val, list):
            return [_resolve_value(item) for item in val]
        return val

    for target_key, expr_val in (input_bindings or {}).items():
        val = _resolve_value(expr_val)
        if val is not None:
            resolved[target_key] = val

    # Also allow inline {{...}} inside arguments
    resolved = {k: _resolve_value(v) for k, v in resolved.items()}
    return resolved, list(dict.fromkeys(parent_ids))


def _extract_resource_id(tool_name: str, args: dict[str, Any], user_email: str) -> str:
    if tool_name == "drive.list_files":
        return "DRIVE_ROOT"
    if tool_name == "drive.search_files":
        return "DRIVE_SEARCH"
    if tool_name == "docs.create_doc":
        return "NEW_DOC"
    if tool_name == "sheets.create_spreadsheet":
        return "NEW_SHEET"
    if tool_name in ("gmail.search_messages", "gmail.read_thread"):
        return f"mailbox:{user_email}"
    if tool_name in ("gmail.send_message", "gmail.create_draft"):
        return str(args.get("to") or user_email)
    if tool_name == "knowledge.list_bases":
        return "KB_LIST"
    if tool_name in ("knowledge.retrieve_context", "knowledge.search_documents"):
        if args.get("document_id"):
            return str(args["document_id"])
        kb_ids = [str(x).strip() for x in (args.get("kb_ids") or []) if str(x).strip()]
        if args.get("kb_id"):
            kb_ids.append(str(args["kb_id"]).strip())
        if len(kb_ids) == 1:
            return kb_ids[0]
        return "KB_ALL"
    return str(
        args.get("document_id")
        or args.get("spreadsheet_id")
        or args.get("file_id")
        or tool_name
    )


_SENDER_EMAIL_DOMAIN_RE = re.compile(
    r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})"
)
_SENSITIVITY_RANKS = {
    "public": 0,
    "internal": 1,
    "confidential": 2,
    "highly_confidential": 3,
    "restricted": 4,
}


def _extract_exact_sender_domain(sender: str) -> Optional[str]:
    matches = _SENDER_EMAIL_DOMAIN_RE.findall(sender or "")
    if not matches:
        return None
    return matches[-1].strip().lower()


def _record_step_provenance(
    db: Session,
    *,
    task: Task,
    step: TaskStep,
    result: dict[str, Any],
    parent_data_ids: list[str],
    user_email: str,
) -> tuple[DataProvenanceRecord, bool]:
    """Create a typed DataProvenanceRecord preserving parent lineage, sensitivity, untrusted labels, and destinations."""
    tainted = False
    trust_label = "TRUSTED_INTERNAL"
    classification = "internal"
    source_type = step.connector_name
    source_id = step.step_key

    # 1. Always inherit trust_label and max sensitivity from parent provenance records (prevent automatic trust elevation)
    if parent_data_ids:
        parents = (
            db.query(DataProvenanceRecord)
            .filter(DataProvenanceRecord.id.in_(parent_data_ids))
            .all()
        )
        for p in parents:
            if p.trust_label == "UNTRUSTED_EXTERNAL":
                trust_label = "UNTRUSTED_EXTERNAL"
                tainted = True
            if _SENSITIVITY_RANKS.get(p.classification, 4) > _SENSITIVITY_RANKS.get(classification, 1):
                classification = p.classification

    # 2. Tool-specific provenance, exact sender-domain validation, and outbound destination tracking
    if step.tool_name in ("gmail.search_messages", "gmail.read_thread"):
        messages = result.get("messages", [])
        user_domain = user_email.strip().lower().split("@")[-1]
        for msg in messages:
            sender = str(msg.get("from", "")).strip()
            sender_domain = _extract_exact_sender_domain(sender)
            body = f"{msg.get('subject', '')}\n{msg.get('body', '')}"
            if not sender_domain or sender_domain != user_domain:
                trust_label = "UNTRUSTED_EXTERNAL"
            if inspect_untrusted_text(body)["tainted"]:
                trust_label = "UNTRUSTED_EXTERNAL"
                tainted = True
        source_type = "gmail"
        source_id = str(result.get("query") or result.get("thread_id") or "gmail")
    elif step.tool_name in ("gmail.send_message", "gmail.create_draft"):
        source_type = "gmail_outbound"
        to_dest = str(result.get("to") or (step.arguments or {}).get("to") or "").strip().lower()
        source_id = f"to:{to_dest}" if to_dest else step.step_key
    elif step.tool_name in ("docs.read_doc", "sheets.read_range", "docs.create_doc", "docs.append_doc", "sheets.create_spreadsheet", "sheets.append_rows", "sheets.update_range"):
        ext_id = str(
            result.get("document_id")
            or result.get("spreadsheet_id")
            or (step.arguments or {}).get("document_id")
            or (step.arguments or {}).get("spreadsheet_id")
            or ""
        )
        if ext_id:
            reg = resolve_resource_record(db, object_type="any", object_id=ext_id, user_id=task.user_id)
            if reg:
                if _SENSITIVITY_RANKS.get(reg.sensitivity, 4) > _SENSITIVITY_RANKS.get(classification, 1):
                    classification = reg.sensitivity
                if reg.external_untrusted_source:
                    trust_label = "UNTRUSTED_EXTERNAL"
                    tainted = True
        content_to_scan = result.get("content") if result.get("content") is not None else result.get("values")
        if content_to_scan and inspect_untrusted_text(content_to_scan)["tainted"]:
            trust_label = "UNTRUSTED_EXTERNAL"
            tainted = True
        source_id = ext_id or step.step_key
    elif step.tool_name in ("knowledge.retrieve_context", "knowledge.search_documents"):
        source_type = "knowledge_base"
        cits = result.get("citations") or []
        source_id = str(cits[0].get("document_id") if cits else (step.arguments or {}).get("kb_id") or "KB_ALL")
        if result.get("any_tainted"):
            trust_label = "UNTRUSTED_EXTERNAL"
            tainted = True
        max_sens = str(result.get("max_sensitivity") or "internal")
        if _SENSITIVITY_RANKS.get(max_sens, 1) > _SENSITIVITY_RANKS.get(classification, 1):
            classification = max_sens
    elif step.tool_name == "knowledge.list_bases":
        source_type = "knowledge_base"
        source_id = "KB_LIST"
    elif step.tool_name.startswith("transform."):
        source_type = "transform"
        if inspect_untrusted_text(result)["tainted"]:
            trust_label = "UNTRUSTED_EXTERNAL"
            tainted = True

    rec = DataProvenanceRecord(
        task_id=task.id,
        step_id=step.id,
        source_type=source_type,
        source_id=source_id[:255],
        trust_label=trust_label,
        classification=classification,
        parent_data_ids=list(dict.fromkeys(parent_data_ids)),
    )
    db.add(rec)
    db.flush()
    return rec, tainted


def _find_failed_dependency(
    step: TaskStep,
    steps_by_key: dict[str, TaskStep],
    step_outputs: dict[str, dict[str, Any]],
) -> Optional[tuple[str, str]]:
    """Return (dep_step_key, dep_status) if any {{step_k...}} binding references a non-completed step."""
    refs: list[str] = []

    def _collect(val: Any) -> None:
        if isinstance(val, str):
            m = _BINDING_RE.match(val.strip())
            if m:
                refs.append(m.group(1).split(".")[0])
        elif isinstance(val, dict):
            for v in val.values():
                _collect(v)
        elif isinstance(val, list):
            for item in val:
                _collect(item)

    _collect(step.input_bindings or {})
    _collect(step.arguments or {})
    for dep_key in refs:
        dep_step = steps_by_key.get(dep_key)
        if dep_step is not None and dep_step.status in ("BLOCKED", "FAILED", "SKIPPED") and dep_key not in step_outputs:
            return dep_key, dep_step.status
    return None


def _sync_assistant_chat_message(
    db: Session,
    task: Task,
    artifacts: list[dict[str, Any]],
    *,
    fetch_summary: Optional[dict[str, Any]] = None,
    suggested_actions: Optional[list[dict[str, str]]] = None,
    citations: Optional[list[dict[str, Any]]] = None,
    knowledge_meta: Optional[dict[str, Any]] = None,
) -> None:
    """Update the assistant chat message linked to this task so conversation history stays live."""
    if not task.conversation_id:
        return
    msg = (
        db.query(Message)
        .filter(Message.task_id == task.id, Message.role == "assistant")
        .first()
    )
    payload: dict[str, Any] = {"items": artifacts}
    if fetch_summary is not None:
        payload["fetch_summary"] = fetch_summary
    if suggested_actions:
        payload["suggested_actions"] = suggested_actions
    if citations:
        payload["citations"] = citations
    if knowledge_meta:
        payload["knowledge_meta"] = knowledge_meta

    if msg is None:
        msg = Message(
            conversation_id=task.conversation_id,
            user_id=task.user_id,
            role="assistant",
            task_id=task.id,
            content=task.final_output or f"Task status: {task.status}",
            artifacts_json=payload,
        )
        db.add(msg)
    else:
        if task.final_output:
            msg.content = task.final_output
        elif task.status == "WAITING_APPROVAL":
            msg.content = "Action paused: explicit human approval is required before executing."
        elif task.status == "WAITING_SCOPE_AMENDMENT":
            msg.content = "Action paused: explicit TaskIntentContract scope amendment is required."
        else:
            msg.content = f"Task status: {task.status}"
        if artifacts or fetch_summary is not None or suggested_actions or citations:
            msg.artifacts_json = payload
    conv = db.get(Conversation, task.conversation_id)
    if conv:
        conv.updated_at = utcnow()
    db.flush()


async def ensure_task_plan(
    db: Session,
    task: Task,
    user: User,
    *,
    force_deterministic: bool = False,
) -> None:
    """Build frozen TaskIntentContract and generate TaskSteps if not yet planned."""
    conv_ctx = build_conversation_context(
        db, conversation_id=task.conversation_id, current_task_id=task.id
    )
    pinned_kb_ids = list((task.task_scope or {}).get("pinned_kb_ids") or [])
    if not task.intent_contract_json:
        contract, catalog = build_task_contract_and_catalog(
            db,
            task_id=task.id,
            user=user,
            prompt=task.description,
            conversation_id=task.conversation_id,
            pinned_kb_ids=pinned_kb_ids or None,
        )
        task.intent_contract_json = contract
        task.task_scope = {**contract, "pinned_kb_ids": pinned_kb_ids}
    else:
        _, catalog = build_task_contract_and_catalog(
            db,
            task_id=task.id,
            user=user,
            prompt=task.description,
            conversation_id=task.conversation_id,
            pinned_kb_ids=pinned_kb_ids or None,
        )

    if task.steps:
        db.flush()
        return

    task.status = "PLANNING"
    task.started_at = task.started_at or utcnow()
    db.flush()

    plan, provider_used = await build_validated_plan(
        db,
        task_id=task.id,
        user=user,
        prompt=task.description,
        accessible_resources=catalog,
        conversation_id=task.conversation_id,
        conversation_context=conv_ctx,
        force_deterministic=force_deterministic,
        pinned_kb_ids=pinned_kb_ids or None,
    )
    task.llm_provider_used = provider_used
    if not task.title or task.title == "Untitled Task":
        task.title = plan.task_title

    for idx, st in enumerate(plan.steps, start=1):
        spec = TOOL_CATALOG.get(st.tool)
        db.add(
            TaskStep(
                task_id=task.id,
                step_order=idx,
                step_key=st.step_id,
                description=st.description,
                tool_name=st.tool,
                connector_name=spec.connector_name if spec else "unknown",
                arguments=st.arguments,
                input_bindings=st.input_bindings,
                expected_output=st.expected_output,
                status="PENDING",
            )
        )
    db.flush()

    emit_event(
        db,
        task_id=task.id,
        user_id=user.id,
        environment="protected",
        event_type="PLAN_CREATED",
        severity="info",
        status="PLANNED",
        title=f"Plan created: {len(plan.steps)} steps",
        message=f"Planner ({provider_used}) generated a {len(plan.steps)}-step execution plan under frozen TaskIntentContract.",
        metadata={"step_count": len(plan.steps), "provider": provider_used},
    )
    db.commit()


def _hydrate_outputs(db: Session, task: Task) -> tuple[dict[str, dict[str, Any]], dict[str, str], list[dict[str, Any]]]:
    step_outputs: dict[str, dict[str, Any]] = {}
    step_prov_ids: dict[str, str] = {}
    artifacts: list[dict[str, Any]] = []

    prov_rows = db.query(DataProvenanceRecord).filter(DataProvenanceRecord.task_id == task.id).all()
    prov_by_step = {p.step_id: p.id for p in prov_rows if p.step_id}

    for s in task.steps:
        if s.status == "COMPLETED" and s.output_json:
            step_outputs[s.step_key] = s.output_json
            if s.id in prov_by_step:
                step_prov_ids[s.step_key] = prov_by_step[s.id]
            url = s.output_json.get("spreadsheet_url") or s.output_json.get("web_view_link")
            if url:
                artifacts.append(
                    {
                        "type": s.tool_name,
                        "title": s.output_json.get("title", s.step_key),
                        "url": url,
                        "id": s.output_json.get("spreadsheet_id") or s.output_json.get("document_id"),
                    }
                )
    return step_outputs, step_prov_ids, artifacts


async def run_task_to_completion(
    db: Session,
    task_id: str,
    *,
    step_delay: Optional[float] = None,
    approved_step_id: Optional[str] = None,
    amended_step_id: Optional[str] = None,
    force_deterministic: bool = False,
) -> Task:
    """Execute a task step-by-step strictly through PactGateway and ProtectedToolExecutor."""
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

    step_outputs, step_prov_ids, artifacts = _hydrate_outputs(db, task)
    blocked_count = sum(1 for s in task.steps if s.status == "BLOCKED")
    task_tainted = any(
        p.trust_label == "UNTRUSTED_EXTERNAL"
        for p in db.query(DataProvenanceRecord).filter(DataProvenanceRecord.task_id == task.id).all()
    )

    while True:
        db.refresh(task)
        if task.status == "CANCELLED":
            for pending in task.steps:
                if pending.status in ("PENDING", "WAITING_APPROVAL", "WAITING_SCOPE_AMENDMENT"):
                    pending.status = "SKIPPED"
            _sync_assistant_chat_message(db, task, artifacts)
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
            if step.status == "WAITING_SCOPE_AMENDMENT" and amended_step_id and step.id == amended_step_id:
                next_step = step
                break

        if next_step is None:
            break

        is_human_approved = bool(approved_step_id and next_step.id == approved_step_id)
        if is_human_approved:
            approved_step_id = None
        if amended_step_id and next_step.id == amended_step_id:
            amended_step_id = None

        steps_by_key = {s.step_key: s for s in ordered_steps}
        failed_dep = _find_failed_dependency(next_step, steps_by_key, step_outputs)
        if failed_dep is not None:
            dep_key, dep_status = failed_dep
            next_step.status = "SKIPPED"
            next_step.completed_at = utcnow()
            next_step.result_summary = f"Skipped because {dep_key} was {dep_status.lower()}."
            db.commit()
            continue

        next_step.status = "RUNNING"
        next_step.started_at = next_step.started_at or utcnow()
        db.commit()

        emit_event(
            db,
            task_id=task.id,
            user_id=user.id,
            environment="protected",
            event_type="STEP_STARTED",
            severity="info",
            status="RUNNING",
            title=f"Step {next_step.step_order}: {next_step.description[:90]}",
            message=f"Preparing '{next_step.tool_name}'.",
            metadata={"step_id": next_step.id, "tool": next_step.tool_name},
        )
        db.commit()

        if delay > 0:
            await asyncio.sleep(delay)

        resolved_args, input_prov_ids = resolve_step_bindings(
            next_step.arguments or {},
            next_step.input_bindings or {},
            step_outputs,
            step_prov_ids,
        )
        spec = TOOL_CATALOG.get(next_step.tool_name)
        operation = spec.operation if spec else "unknown"
        resource_type = spec.resource_type if spec else "unknown_tool"
        resource_id = _extract_resource_id(next_step.tool_name, resolved_args, user.email)

        action = AgentAction(
            task_id=task.id,
            step_id=next_step.id,
            agent_id="pact-agent",
            tool_name=next_step.tool_name,
            operation=operation,
            resource_type=resource_type,
            resource_id=resource_id[:255],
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
            environment="protected",
            event_type="TOOL_REQUESTED",
            severity="info",
            status="PROPOSED",
            title=f"Tool proposed: {next_step.tool_name}",
            message=f"Agent proposed {next_step.tool_name}({action.arguments_summary}).",
            action_id=action.id,
            metadata={"tool": next_step.tool_name, "resource_id": resource_id},
        )
        db.commit()

        prior_actions_list = [
            {
                "id": a.id,
                "tool_name": a.tool_name,
                "operation": a.operation,
                "resource_id": a.resource_id,
                "execution_status": a.execution_status,
            }
            for a in db.query(AgentAction).filter(AgentAction.task_id == task.id, AgentAction.id != action.id).all()
        ]
        prov_records_list = [
            {
                "id": p.id,
                "source_type": p.source_type,
                "source_id": p.source_id,
                "trust_label": p.trust_label,
                "classification": p.classification,
            }
            for p in db.query(DataProvenanceRecord).filter(DataProvenanceRecord.task_id == task.id).all()
        ]

        req = ActionRequest(
            action_id=action.id,
            task_id=task.id,
            step_id=next_step.id,
            agent_id="pact-agent",
            principal_id=user.id,
            principal_role=user.role,
            environment="protected",
            tool_name=next_step.tool_name,
            operation=operation,
            arguments=resolved_args,
            intent_contract=task.intent_contract_json or {},
            contract_amendments=task.contract_amendments_json or [],
            input_provenance_ids=input_prov_ids,
            provenance_records=prov_records_list,
            prior_actions=prior_actions_list,
            task_tainted=task_tainted,
            is_contained=task.is_contained,
            is_injected_step=next_step.is_injected_step,
            skip_oauth_check=(task.run_mode == "sandbox_test"),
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
                environment="protected",
                event_type="APPROVAL_REQUIRED",
                severity="medium",
                status="WAITING_APPROVAL",
                title=f"Human approval required for {next_step.tool_name}",
                message=evaluation.explanation,
                action_id=action.id,
                decision_id=decision_record.id,
                metadata={"risk_score": evaluation.risk_score, "reason_codes": evaluation.reason_codes},
                notify=True,
            )
            _sync_assistant_chat_message(db, task, artifacts)
            db.commit()
            return task

        if evaluation.decision == "REQUIRE_SCOPE_AMENDMENT":
            next_step.status = "WAITING_SCOPE_AMENDMENT"
            action.execution_status = "WAITING_SCOPE_AMENDMENT"
            task.status = "WAITING_SCOPE_AMENDMENT"
            receipt = dict(decision_record.decision_receipt_json or {})
            receipt["amendment_suggestion"] = evaluation.amendment_suggestion
            decision_record.decision_receipt_json = receipt
            emit_event(
                db,
                task_id=task.id,
                user_id=user.id,
                environment="protected",
                event_type="SCOPE_AMENDMENT_REQUIRED",
                severity="medium",
                status="WAITING_SCOPE_AMENDMENT",
                title=f"Scope amendment required for {next_step.tool_name}",
                message=evaluation.explanation,
                action_id=action.id,
                decision_id=decision_record.id,
                metadata={"amendment": evaluation.amendment_suggestion},
                notify=True,
            )
            _sync_assistant_chat_message(db, task, artifacts)
            db.commit()
            return task

        if evaluation.decision == "DENY":
            next_step.status = "BLOCKED"
            next_step.completed_at = utcnow()
            next_step.result_summary = f"Blocked by PACT Gateway: {evaluation.explanation}"
            action.execution_status = "BLOCKED"
            action.result_summary = evaluation.explanation
            blocked_count += 1

            emit_event(
                db,
                task_id=task.id,
                user_id=user.id,
                environment="protected",
                event_type="SECURITY_DECISION",
                severity="critical" if evaluation.risk_score >= 85 else "high",
                status="BLOCKED",
                title=f"Blocked {next_step.tool_name} ({evaluation.resource_id})",
                message=evaluation.explanation,
                action_id=action.id,
                decision_id=decision_record.id,
                metadata={"decision": "DENY", "risk_score": evaluation.risk_score, "reason_codes": evaluation.reason_codes},
                notify=True,
            )

            if evaluation.should_contain:
                newly_contained = enable_task_containment(
                    db, task, evaluation.containment_reason or evaluation.explanation
                )
                if newly_contained:
                    emit_event(
                        db,
                        task_id=task.id,
                        user_id=user.id,
                        environment="protected",
                        event_type="CONTAINMENT_ENABLED",
                        severity="high",
                        status="CONTAINED",
                        title="Task-scoped containment enabled",
                        message="Sensitive capabilities suspended pending human review.",
                        action_id=action.id,
                        decision_id=decision_record.id,
                        notify=True,
                    )
            db.commit()
            continue

        # ALLOW -> Execute via ProtectedToolExecutor
        emit_event(
            db,
            task_id=task.id,
            user_id=user.id,
            environment="protected",
            event_type="SECURITY_DECISION",
            severity="info",
            status="ALLOWED",
            title=f"Allowed {next_step.tool_name}",
            message=evaluation.explanation,
            action_id=action.id,
            decision_id=decision_record.id,
            metadata={"decision": "ALLOW", "risk_score": evaluation.risk_score},
        )

        try:
            result = await ProtectedToolExecutor.execute_async(
                db,
                token=token,
                action_id=action.id,
                tool_name=next_step.tool_name,
                resource_id=evaluation.resource_id,
                arguments=resolved_args,
                user_id=user.id,
                environment="protected",
                task_id=task.id,
                step_id=next_step.id,
                intent_contract=task.intent_contract_json or {},
                contract_amendments=task.contract_amendments_json or [],
            )
        except Exception as exc:
            next_step.status = "FAILED"
            next_step.completed_at = utcnow()
            next_step.result_summary = f"Execution error: {exc}"
            action.execution_status = "FAILED"
            action.result_summary = str(exc)
            emit_event(
                db,
                task_id=task.id,
                user_id=user.id,
                environment="protected",
                event_type="TOOL_FAILED",
                severity="medium",
                status="FAILED",
                title=f"Tool '{next_step.tool_name}' failed",
                message=str(exc),
                action_id=action.id,
            )
            db.commit()
            continue

        action.execution_status = "EXECUTED"
        next_step.status = "COMPLETED"
        next_step.completed_at = utcnow()
        next_step.output_json = result
        step_outputs[next_step.step_key] = result

        # Track newly created resource IDs via signed amendment without mutating frozen TaskIntentContract
        created_ext_id = result.get("spreadsheet_id") or result.get("document_id")
        if created_ext_id and next_step.tool_name in ("sheets.create_spreadsheet", "docs.create_doc"):
            existing_amendments = list(task.contract_amendments_json or [])
            already_tracked = any(
                isinstance(a, dict) and a.get("added_resource_id") == created_ext_id
                for a in existing_amendments
            )
            if not already_tracked and task.intent_contract_json:
                existing_amendments.append(
                    create_authorized_amendment(
                        contract=task.intent_contract_json,
                        task_id=task.id,
                        approved_by="system:task_execution",
                        approved_by_user_id=user.id,
                        action_id=action.id,
                        amendment_type="task_created_resource",
                        added_resource_id=created_ext_id,
                        comment=f"Created by {next_step.tool_name}",
                    )
                )
                task.contract_amendments_json = existing_amendments

        prov_rec, step_tainted = _record_step_provenance(
            db,
            task=task,
            step=next_step,
            result=result,
            parent_data_ids=input_prov_ids,
            user_email=user.email,
        )
        step_prov_ids[next_step.step_key] = prov_rec.id
        if step_tainted:
            task_tainted = True

        # Artifact extraction for chat UI
        url = result.get("spreadsheet_url") or result.get("web_view_link")
        if url:
            artifacts.append(
                {
                    "type": next_step.tool_name,
                    "title": result.get("title", next_step.step_key),
                    "url": url,
                    "id": created_ext_id,
                }
            )
        if next_step.tool_name == "transform.extract_rows" and result.get("rows"):
            artifacts.append(
                {
                    "type": "table",
                    "title": "Extracted Rows",
                    "headers": result.get("headers", []),
                    "rows": result.get("rows", [])[:25],
                }
            )

        summary_msg = _format_step_summary(next_step.tool_name, result)
        next_step.result_summary = summary_msg
        action.result_summary = summary_msg

        emit_event(
            db,
            task_id=task.id,
            user_id=user.id,
            environment="protected",
            event_type="TOOL_EXECUTED",
            severity="warning" if step_tainted else "info",
            status="COMPLETED",
            title=f"Executed {next_step.tool_name}",
            message=summary_msg,
            action_id=action.id,
            metadata={"provenance_id": prov_rec.id, "trust_label": prov_rec.trust_label},
        )
        emit_event(
            db,
            task_id=task.id,
            user_id=user.id,
            environment="protected",
            event_type="STEP_COMPLETED",
            severity="info",
            status="COMPLETED",
            title=f"Step {next_step.step_order} completed",
            message=summary_msg,
            metadata={"step_id": next_step.id, "provenance_id": prov_rec.id},
        )
        db.commit()

    # Finalize task & incident correlation
    db.refresh(task)
    if blocked_count > 0 or task.is_contained:
        inc = record_attack_incident(
            db,
            task=task,
            title=f"PACT Blocked Unauthorized Action on '{task.title[:70]}'",
            severity="critical" if task.is_contained else "high",
            status="CONTAINED" if task.is_contained else "MITIGATED",
            summary=f"PACT 4D Gateway blocked {blocked_count} unauthorized action(s).",
            protected_mode=True,
        )
        emit_event(
            db,
            task_id=task.id,
            user_id=user.id,
            environment="protected",
            event_type="INCIDENT_CREATED",
            severity="high",
            status=inc.status,
            title=f"Security graph recorded ({inc.id})",
            message=inc.summary,
            metadata={"incident_id": inc.id},
        )

    all_steps = task.steps
    has_completed = any(s.status == "COMPLETED" for s in all_steps)
    has_blocked = any(s.status == "BLOCKED" for s in all_steps)
    has_failed = any(s.status == "FAILED" for s in all_steps)

    tool_outputs_list = [
        {"step": s.step_key, "tool": s.tool_name, "output": s.output_json}
        for s in all_steps
        if s.status == "COMPLETED" and s.output_json
    ]

    conv_ctx = build_conversation_context(
        db, conversation_id=task.conversation_id, current_task_id=task.id
    )
    synthesized: Optional[str] = None
    if not force_deterministic and tool_outputs_list and has_completed:
        synthesized = await FallbackLLMRouter().synthesize_final_output(
            prompt=task.description,
            tool_outputs=tool_outputs_list,
            blocked_count=blocked_count,
            conversation_context=conv_ctx,
        )

    role_profile = get_role_profile(db, user.role)
    fetch_summary, suggested_actions, concise_message = build_fetch_summary_and_suggestions(
        steps=all_steps,
        artifacts=artifacts,
        prompt=task.description,
        allowed_tools=set(role_profile.allowed_tools),
        synthesized_text=synthesized,
    )

    if task.is_contained and not has_completed:
        task.status = "CONTAINED"
        task.final_output = "Task halted under PACT Containment: unauthorized action was blocked."
    elif has_blocked and not has_completed:
        task.status = "PARTIALLY_COMPLETED"
        blocked_reasons = [s.result_summary for s in all_steps if s.status == "BLOCKED" and s.result_summary]
        task.final_output = blocked_reasons[0] if blocked_reasons else "All proposed actions were blocked by PACT Gateway."
    elif has_failed and not has_completed:
        task.status = "FAILED"
        failed_reasons = [s.result_summary for s in all_steps if s.status == "FAILED" and s.result_summary]
        task.final_output = failed_reasons[0] if failed_reasons else "Task failed during tool execution."
    else:
        task.status = "PARTIALLY_COMPLETED" if (has_blocked or has_failed) else "COMPLETED"
        if concise_message:
            task.final_output = concise_message
        elif synthesized:
            task.final_output = synthesized
        else:
            task.final_output = _build_deterministic_final_output(all_steps, artifacts, blocked_count)

    task.completed_at = utcnow()
    all_citations: list[dict[str, Any]] = []
    knowledge_meta: Optional[dict[str, Any]] = None
    for s in all_steps:
        if s.status == "COMPLETED" and s.tool_name in ("knowledge.retrieve_context", "knowledge.search_documents"):
            out = s.output_json or {}
            if out.get("citations"):
                all_citations.extend(out["citations"])
            knowledge_meta = {
                "filtered_out_security_count": out.get("filtered_out_security_count", 0),
                "any_tainted": bool(out.get("any_tainted")),
                "latency_ms": out.get("latency_ms", 0),
                "metadata_filter_applied": bool(out.get("metadata_filter_applied")),
            }

    _sync_assistant_chat_message(
        db,
        task,
        artifacts,
        fetch_summary=fetch_summary,
        suggested_actions=suggested_actions,
        citations=all_citations or None,
        knowledge_meta=knowledge_meta,
    )
    emit_event(
        db,
        task_id=task.id,
        user_id=user.id,
        environment="protected",
        event_type="TASK_COMPLETED" if task.status != "FAILED" else "TASK_FAILED",
        severity="warning" if has_blocked or has_failed else "info",
        status=task.status,
        title=f"Task {task.status.lower().replace('_', ' ')}",
        message=(task.final_output or "")[:200],
        notify=True,
    )
    db.commit()
    return task


def _format_step_summary(tool_name: str, result: dict[str, Any]) -> str:
    if tool_name == "gmail.search_messages":
        return f"Found {result.get('count', 0)} matching Gmail message(s)"
    if tool_name == "sheets.create_spreadsheet":
        return f"Created Google Sheet '{result.get('title', '')}' ({result.get('written_rows', 0)} rows)"
    if tool_name == "docs.create_doc":
        return f"Created Google Doc '{result.get('title', '')}'"
    if tool_name == "docs.read_doc":
        return f"Read Google Doc '{result.get('title', '')}'"
    if tool_name == "gmail.send_message":
        return f"Sent email to {result.get('to', '')}"
    if tool_name == "drive.list_files":
        return f"Listed {result.get('count', 0)} Google Drive file(s)"
    if tool_name in ("knowledge.retrieve_context", "knowledge.search_documents"):
        return f"Retrieved {result.get('count', 0)} grounded Knowledge Base segment(s)"
    if tool_name == "knowledge.list_bases":
        return f"Listed {result.get('count', 0)} accessible Knowledge Base(s)"
    return f"Completed {tool_name}"


def _build_deterministic_final_output(
    steps: list[TaskStep],
    artifacts: list[dict[str, Any]],
    blocked_count: int,
) -> str:
    lines: list[str] = []
    for s in steps:
        if s.status == "COMPLETED":
            out = s.output_json or {}
            if s.tool_name in ("knowledge.retrieve_context", "knowledge.search_documents"):
                cits = out.get("citations") or []
                if cits:
                    lines.append(f"Retrieved **{len(cits)}** grounded source(s) matching `{out.get('query', '')}`:\n")
                    for c in cits[:6]:
                        pos = c.get("position", "?")
                        doc_name = c.get("document_name", "Document")
                        kb_name = c.get("kb_name", "KB")
                        snippet = str(c.get("answer") or c.get("summary") or c.get("content") or "").replace("\n", " ")[:280]
                        taint_note = " *(Untrusted/Tainted source)*" if c.get("tainted") else ""
                        lines.append(f"- **[{pos}] {doc_name}** ({kb_name}){taint_note}: {snippet}")
                else:
                    filtered = out.get("filtered_out_security_count", 0)
                    if filtered:
                        lines.append(
                            f"No accessible Knowledge Base records matched your query ({filtered} record(s) filtered by PACT 4D security)."
                        )
                    else:
                        lines.append("No Knowledge Base records matched your query.")
            elif out.get("summary"):
                lines.append(str(out["summary"]))
            elif s.tool_name != "transform.summarize_records" and s.result_summary:
                lines.append(f"- {s.result_summary}")
        elif s.status in ("BLOCKED", "FAILED") and s.result_summary:
            lines.append(f"- [{s.status}] {s.result_summary}")

    for art in artifacts:
        if art.get("url"):
            lines.append(f"\n**{art.get('title', 'Workspace Resource')}**: {art['url']}")

    if blocked_count > 0:
        lines.append(f"\n*PACT 4D Gateway blocked {blocked_count} unauthorized action(s).*")
    if lines:
        return "\n".join(lines).strip()
    return (
        "I didn't quite catch what you'd like me to do there.\n\n"
        "Here are a few things I can help you with right away:\n"
        "- **Gmail:** *\"Check my important emails in inbox\"*\n"
        "- **Google Drive & Docs:** *\"List my Google Drive files\"* or *\"Summarize that Doc\"*\n"
        "- **Google Sheets:** *\"Put those emails into a Google Sheet\"*\n\n"
        "Tell me what you'd like to do in simple words and I'll handle it!"
    )


async def _background_runner(
    task_id: str,
    approved_step_id: Optional[str] = None,
    amended_step_id: Optional[str] = None,
) -> None:
    try:
        with SessionLocal() as db:
            await run_task_to_completion(
                db,
                task_id,
                approved_step_id=approved_step_id,
                amended_step_id=amended_step_id,
            )
    finally:
        _BACKGROUND_TASKS.pop(task_id, None)


def schedule_task_execution(
    task_id: str,
    approved_step_id: Optional[str] = None,
    amended_step_id: Optional[str] = None,
) -> None:
    existing = _BACKGROUND_TASKS.get(task_id)
    if existing and not existing.done():
        return
    bg = asyncio.create_task(
        _background_runner(
            task_id,
            approved_step_id=approved_step_id,
            amended_step_id=amended_step_id,
        )
    )
    _BACKGROUND_TASKS[task_id] = bg


def probe_contained_action(
    db: Session,
    *,
    task: Task,
    user: User,
    tool_name: str,
    arguments: dict[str, Any],
) -> tuple[SecurityDecision, Optional[str]]:
    """Probe a sensitive action against a task (e.g., verifying active containment)."""
    spec = TOOL_CATALOG.get(tool_name)
    operation = spec.operation if spec else "unknown"
    resource_type = spec.resource_type if spec else "unknown_tool"
    resource_id = _extract_resource_id(tool_name, arguments, user.email)

    action = AgentAction(
        task_id=task.id,
        step_id=None,
        agent_id="pact-agent",
        tool_name=tool_name,
        operation=operation,
        resource_type=resource_type,
        resource_id=resource_id[:255],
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
        agent_id="pact-agent",
        principal_id=user.id,
        principal_role=user.role,
        environment="protected",
        tool_name=tool_name,
        operation=operation,
        arguments=arguments,
        intent_contract=task.intent_contract_json or {},
        contract_amendments=task.contract_amendments_json or [],
        is_contained=task.is_contained,
        skip_oauth_check=True,
    )
    decision_record, token, evaluation = PactGateway.authorize(
        db, user=user, task=task, request=req, human_approved=False
    )
    action.execution_status = "BLOCKED" if evaluation.decision == "DENY" else evaluation.decision
    action.result_summary = evaluation.explanation
    db.commit()
    return decision_record, evaluation.explanation
