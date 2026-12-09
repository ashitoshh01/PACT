from datetime import timedelta
import logging
import os
import socket
from typing import Optional

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.agent.orchestrator import run_task_to_completion, schedule_task_execution
from app.core.config import get_settings
from app.core.database import SessionLocal
from app.models.automation import Automation, AutomationRun
from app.models.common import utcnow
from app.models.oauth import OAuthConnection
from app.models.security import AuditLog
from app.models.task import TaskStep
from app.models.user import User
from app.services.task_service import create_task


logger = logging.getLogger(__name__)
scheduler = AsyncIOScheduler(timezone="UTC")
CLAIM_TTL_SECONDS = 600


def _worker_identity() -> str:
    return f"{socket.gethostname()}:{os.getpid()}"


def recover_stale_automation_runs(db: Session) -> int:
    """Recover crashed/timed-out automation runs whose DB claim lock expired."""
    now = utcnow()
    stale_autos = (
        db.query(Automation)
        .filter(Automation.locked_until.is_not(None), Automation.locked_until <= now)
        .all()
    )
    recovered = 0
    for auto in stale_autos:
        stale_runs = (
            db.query(AutomationRun)
            .filter(
                AutomationRun.automation_id == auto.id,
                AutomationRun.status.in_(("RUNNING", "QUEUED")),
            )
            .all()
        )
        for run in stale_runs:
            run.status = "FAILED"
            run.error_message = "Recovered stale run after worker crash or claim timeout."
            run.completed_at = now
            recovered += 1
            db.add(
                AuditLog(
                    user_id=auto.owner_user_id,
                    environment="protected",
                    task_id=run.task_id,
                    event_type="AUTOMATION_RUN_RECOVERED",
                    actor="system:automation_scheduler",
                    resource_type="automation",
                    resource_id=auto.id,
                    decision="DENY",
                    risk_score=40,
                    reason_codes=["AUTOMATION_STALE_CLAIM_RECOVERED"],
                    summary=f"Recovered stale automation run {run.id} for '{auto.name}'.",
                    context_json={"automation_id": auto.id, "run_id": run.id},
                )
            )
        auto.locked_until = None
    if stale_autos:
        db.commit()
    return recovered


async def _run_scheduled_automation(automation_id: str) -> None:
    try:
        with SessionLocal() as db:
            recover_stale_automation_runs(db)
            auto = db.get(Automation, automation_id)
            if auto is None or not auto.enabled:
                return
            user = db.get(User, auto.owner_user_id)
            if user is None:
                return
            slot_key = utcnow().strftime("%Y-%m-%dT%H:%M")
            idem_key = f"cron:{auto.id}:{slot_key}"
            await execute_automation(
                db,
                automation=auto,
                user=user,
                triggered_by="cron",
                run_sync=True,
                idempotency_key=idem_key,
                slot_key=slot_key,
            )
    except Exception as exc:
        logger.exception("Scheduled automation %s failed: %s", automation_id, exc)


def sync_automation_job(automation: Automation) -> None:
    """Register or remove cron job in APScheduler."""
    settings = get_settings()
    if not settings.AUTOMATION_SCHEDULER_ENABLED:
        return
    job_id = f"auto_{automation.id}"
    try:
        if scheduler.get_job(job_id):
            scheduler.remove_job(job_id)
        if automation.enabled and automation.trigger_type == "cron" and automation.cron_expression:
            trigger = CronTrigger.from_crontab(automation.cron_expression.strip())
            scheduler.add_job(
                _run_scheduled_automation,
                trigger=trigger,
                id=job_id,
                args=[automation.id],
                replace_existing=True,
                misfire_grace_time=300,
                coalesce=True,
                max_instances=1,
            )
    except Exception as exc:
        logger.warning("Invalid or unschedulable cron '%s' for automation %s: %s", automation.cron_expression, automation.id, exc)


def start_automation_scheduler() -> None:
    settings = get_settings()
    if not settings.AUTOMATION_SCHEDULER_ENABLED:
        return
    if not scheduler.running:
        scheduler.start()
    with SessionLocal() as db:
        recover_stale_automation_runs(db)
        try:
            from app.rag.ingestion_service import recover_stale_indexing_jobs

            recover_stale_indexing_jobs(db)
        except Exception as exc:
            logger.warning("Failed to recover stale KB indexing jobs on startup: %s", exc)
        crons = (
            db.query(Automation)
            .filter(Automation.enabled.is_(True), Automation.trigger_type == "cron")
            .all()
        )
        for auto in crons:
            sync_automation_job(auto)


def shutdown_automation_scheduler() -> None:
    if scheduler.running:
        scheduler.shutdown(wait=False)


async def execute_automation(
    db: Session,
    *,
    automation: Automation,
    user: User,
    triggered_by: str = "manual",
    run_sync: bool = False,
    idempotency_key: Optional[str] = None,
    slot_key: Optional[str] = None,
    max_retries: int = 1,
) -> AutomationRun:
    """Launch an automation with DB-backed claim, idempotency, permission recheck, and fresh TaskIntentContract."""
    if idempotency_key:
        existing_run = (
            db.query(AutomationRun)
            .filter(AutomationRun.idempotency_key == idempotency_key)
            .first()
        )
        if existing_run is not None:
            return existing_run

    now = utcnow()
    claim_until = now + timedelta(seconds=CLAIM_TTL_SECONDS)
    claimed = (
        db.query(Automation)
        .filter(
            Automation.id == automation.id,
            Automation.enabled.is_(True),
            or_(Automation.locked_until.is_(None), Automation.locked_until <= now),
        )
        .update(
            {
                Automation.locked_until: claim_until,
                Automation.last_claimed_slot: slot_key or automation.last_claimed_slot,
            },
            synchronize_session=False,
        )
    )
    db.flush()
    if claimed != 1:
        raise RuntimeError(f"Automation '{automation.id}' is disabled or already claimed by another worker.")

    try:
        # Recheck owner & required connector permissions on every run
        fresh_user = db.get(User, user.id)
        if fresh_user is None or automation.owner_user_id != fresh_user.id:
            raise PermissionError("Automation owner no longer exists or ownership changed.")

        needs_google = any(
            str(st.get("tool") or "").startswith(("drive.", "docs.", "sheets.", "gmail."))
            for st in (automation.steps_template or [])
        )
        if needs_google and "google" in (automation.required_connectors or []):
            conn = (
                db.query(OAuthConnection)
                .filter(
                    OAuthConnection.user_id == fresh_user.id,
                    OAuthConnection.provider == "google",
                    OAuthConnection.status == "CONNECTED",
                )
                .first()
            )
            if conn is None:
                db.add(
                    AuditLog(
                        user_id=fresh_user.id,
                        environment="protected",
                        event_type="AUTOMATION_PERMISSION_DENIED",
                        actor=fresh_user.email,
                        resource_type="automation",
                        resource_id=automation.id,
                        decision="DENY",
                        risk_score=65,
                        reason_codes=["OAUTH_CONNECTION_REQUIRED"],
                        summary=f"Blocked automation '{automation.name}': Google Workspace connector is not connected.",
                        context_json={"automation_id": automation.id, "triggered_by": triggered_by},
                    )
                )
                db.commit()
                raise PermissionError("Google Workspace connector must be connected to run this automation.")

        prompt = automation.prompt_template.strip() or automation.description.strip() or automation.name
        # Always generates a fresh, immutable TaskIntentContract bound to this task & current user role
        task = create_task(
            db,
            user=fresh_user,
            title=f"[Automation] {automation.name}",
            description=prompt,
            scenario_type="automation",
            priority="normal",
            automation_id=automation.id,
            run_mode="live_google",
        )

        if automation.steps_template:
            for idx, st in enumerate(automation.steps_template, start=1):
                db.add(
                    TaskStep(
                        task_id=task.id,
                        step_order=idx,
                        step_key=st.get("step_id") or f"step_{idx}",
                        description=st.get("description") or f"Step {idx}",
                        tool_name=st.get("tool") or "",
                        connector_name=st.get("connector_name") or "pact",
                        arguments=st.get("arguments") or {},
                        input_bindings=st.get("input_bindings") or {},
                        expected_output=st.get("expected_output") or "",
                        status="PENDING",
                    )
                )
            task.llm_provider_used = "automation_dag"
            db.flush()

        run_rec = AutomationRun(
            automation_id=automation.id,
            task_id=task.id,
            triggered_by=triggered_by,
            status="RUNNING",
            idempotency_key=idempotency_key,
            worker_id=_worker_identity(),
            attempt_count=1,
            started_at=now,
        )
        automation.last_run_at = now
        db.add(run_rec)
        db.add(
            AuditLog(
                user_id=fresh_user.id,
                environment="protected",
                task_id=task.id,
                event_type="AUTOMATION_RUN_STARTED",
                actor=fresh_user.email,
                resource_type="automation",
                resource_id=automation.id,
                decision="ALLOW",
                risk_score=15,
                reason_codes=["AUTOMATION_CLAIMED_AND_STARTED"],
                summary=f"Started automation '{automation.name}' ({triggered_by}).",
                context_json={
                    "automation_id": automation.id,
                    "run_id": run_rec.id,
                    "idempotency_key": idempotency_key,
                    "worker_id": run_rec.worker_id,
                },
            )
        )
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            if idempotency_key:
                existing = (
                    db.query(AutomationRun)
                    .filter(AutomationRun.idempotency_key == idempotency_key)
                    .first()
                )
                if existing is not None:
                    return existing
            raise
        db.refresh(run_rec)

        if run_sync:
            attempts = 0
            last_exc: Optional[Exception] = None
            while attempts < max(1, max_retries):
                attempts += 1
                run_rec.attempt_count = attempts
                try:
                    await run_task_to_completion(db, task.id, step_delay=0.0, force_deterministic=True)
                    db.refresh(task)
                    run_rec.status = task.status
                    run_rec.completed_at = utcnow()
                    db.add(
                        AuditLog(
                            user_id=fresh_user.id,
                            environment="protected",
                            task_id=task.id,
                            event_type="AUTOMATION_RUN_COMPLETED",
                            actor=fresh_user.email,
                            resource_type="automation",
                            resource_id=automation.id,
                            decision="ALLOW",
                            risk_score=10,
                            reason_codes=["AUTOMATION_COMPLETED"],
                            summary=f"Automation '{automation.name}' finished with status {task.status}.",
                            context_json={"run_id": run_rec.id, "attempts": attempts, "status": task.status},
                        )
                    )
                    last_exc = None
                    break
                except Exception as exc:
                    last_exc = exc
                    logger.warning("Automation run %s attempt %s failed: %s", run_rec.id, attempts, exc)
            if last_exc is not None:
                run_rec.status = "FAILED"
                run_rec.error_message = str(last_exc)[:500]
                run_rec.completed_at = utcnow()
                db.add(
                    AuditLog(
                        user_id=fresh_user.id,
                        environment="protected",
                        task_id=task.id,
                        event_type="AUTOMATION_RUN_FAILED",
                        actor=fresh_user.email,
                        resource_type="automation",
                        resource_id=automation.id,
                        decision="DENY",
                        risk_score=50,
                        reason_codes=["AUTOMATION_EXECUTION_ERROR"],
                        summary=f"Automation '{automation.name}' failed: {str(last_exc)[:200]}",
                        context_json={"run_id": run_rec.id, "attempts": attempts},
                    )
                )
            automation.locked_until = None
            db.commit()
        else:
            automation.locked_until = None
            db.commit()
            schedule_task_execution(task.id)

        return run_rec
    except Exception:
        db.query(Automation).filter(Automation.id == automation.id).update(
            {Automation.locked_until: None},
            synchronize_session=False,
        )
        db.commit()
        raise
