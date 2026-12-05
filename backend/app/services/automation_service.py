import logging
from typing import Optional

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy.orm import Session

from app.agent.orchestrator import run_task_to_completion, schedule_task_execution
from app.core.config import get_settings
from app.core.database import SessionLocal
from app.models.automation import Automation, AutomationRun
from app.models.common import utcnow
from app.models.task import TaskStep
from app.models.user import User
from app.services.task_service import create_task


logger = logging.getLogger(__name__)
scheduler = AsyncIOScheduler(timezone="UTC")


async def _run_scheduled_automation(automation_id: str) -> None:
    try:
        with SessionLocal() as db:
            auto = db.get(Automation, automation_id)
            if auto is None or not auto.enabled:
                return
            user = db.get(User, auto.owner_user_id)
            if user is None:
                return
            await execute_automation(db, automation=auto, user=user, triggered_by="cron", run_sync=True)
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
) -> AutomationRun:
    """Launch an automation strictly through Task + TaskIntentContract + PactGateway."""
    prompt = automation.prompt_template.strip() or automation.description.strip() or automation.name
    task = create_task(
        db,
        user=user,
        title=f"[Automation] {automation.name}",
        description=prompt,
        scenario_type="automation",
        priority="normal",
        automation_id=automation.id,
        run_mode="live_google",
    )

    # If automation defines an explicit deterministic step template, attach steps directly (0-LLM execution)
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
    )
    automation.last_run_at = utcnow()
    db.add(run_rec)
    db.commit()
    db.refresh(run_rec)

    if run_sync:
        await run_task_to_completion(db, task.id, step_delay=0.0, force_deterministic=True)
        db.refresh(task)
        run_rec.status = task.status
        db.commit()
    else:
        schedule_task_execution(task.id)

    return run_rec
