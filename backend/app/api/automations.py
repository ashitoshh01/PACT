from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import get_current_user
from app.models.automation import Automation, AutomationRun
from app.models.common import utcnow
from app.models.user import User
from app.schemas.v2 import AutomationCreateRequest, AutomationUpdateRequest
from app.services.automation_service import execute_automation, sync_automation_job


router = APIRouter(prefix="/automations", tags=["automations"])


def _format_automation(auto: Automation, runs: list[AutomationRun]) -> dict[str, Any]:
    return {
        "id": auto.id,
        "name": auto.name,
        "description": auto.description,
        "prompt_template": auto.prompt_template,
        "trigger_type": auto.trigger_type,
        "cron_expression": auto.cron_expression,
        "enabled": auto.enabled,
        "steps_template": auto.steps_template or [],
        "required_connectors": auto.required_connectors or [],
        "last_run_at": auto.last_run_at.isoformat() if auto.last_run_at else None,
        "created_at": auto.created_at.isoformat(),
        "updated_at": auto.updated_at.isoformat(),
        "recent_runs": [
            {
                "id": r.id,
                "task_id": r.task_id,
                "triggered_by": r.triggered_by,
                "status": r.status,
                "created_at": r.created_at.isoformat(),
            }
            for r in runs
        ],
    }


def _serialize_automation(db: Session, auto: Automation) -> dict[str, Any]:
    runs = (
        db.query(AutomationRun)
        .filter(AutomationRun.automation_id == auto.id)
        .order_by(AutomationRun.created_at.desc())
        .limit(10)
        .all()
    )
    return _format_automation(auto, runs)


def _get_owned_automation(db: Session, auto_id: str, user: User) -> Automation:
    auto = db.get(Automation, auto_id)
    if auto is None or auto.owner_user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Automation not found")
    return auto


@router.get("")
def list_automations(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    from collections import defaultdict

    rows = (
        db.query(Automation)
        .filter(Automation.owner_user_id == current_user.id)
        .order_by(Automation.updated_at.desc())
        .all()
    )
    if not rows:
        return []
    auto_ids = [a.id for a in rows]
    runs_by_auto: dict[str, list[AutomationRun]] = defaultdict(list)
    for r in (
        db.query(AutomationRun)
        .filter(AutomationRun.automation_id.in_(auto_ids))
        .order_by(AutomationRun.created_at.desc())
        .all()
    ):
        bucket = runs_by_auto[r.automation_id]
        if len(bucket) < 10:
            bucket.append(r)
    return [_format_automation(a, runs_by_auto[a.id]) for a in rows]


@router.post("", status_code=status.HTTP_201_CREATED)
def create_automation(
    payload: AutomationCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    auto = Automation(
        owner_user_id=current_user.id,
        name=payload.name.strip(),
        description=payload.description.strip(),
        prompt_template=payload.prompt_template.strip(),
        trigger_type=payload.trigger_type,
        cron_expression=payload.cron_expression.strip() if payload.cron_expression else None,
        enabled=payload.enabled,
        steps_template=payload.steps_template,
        required_connectors=payload.required_connectors or ["google"],
    )
    db.add(auto)
    db.commit()
    db.refresh(auto)
    sync_automation_job(auto)
    return _serialize_automation(db, auto)


@router.patch("/{automation_id}")
def update_automation(
    automation_id: str,
    payload: AutomationUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    auto = _get_owned_automation(db, automation_id, current_user)
    if payload.name is not None:
        auto.name = payload.name.strip()
    if payload.description is not None:
        auto.description = payload.description.strip()
    if payload.prompt_template is not None:
        auto.prompt_template = payload.prompt_template.strip()
    if payload.trigger_type is not None:
        auto.trigger_type = payload.trigger_type
    if payload.cron_expression is not None:
        auto.cron_expression = payload.cron_expression.strip() or None
    if payload.enabled is not None:
        auto.enabled = payload.enabled
    if payload.steps_template is not None:
        auto.steps_template = payload.steps_template
    auto.updated_at = utcnow()
    db.commit()
    db.refresh(auto)
    sync_automation_job(auto)
    return _serialize_automation(db, auto)


@router.delete("/{automation_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_automation(
    automation_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    auto = _get_owned_automation(db, automation_id, current_user)
    auto.enabled = False
    sync_automation_job(auto)
    db.delete(auto)
    db.commit()


@router.post("/{automation_id}/run")
async def run_automation_now(
    automation_id: str,
    run_sync: bool = False,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    auto = _get_owned_automation(db, automation_id, current_user)
    run_rec = await execute_automation(db, automation=auto, user=current_user, triggered_by="manual", run_sync=run_sync)
    return {
        "run_id": run_rec.id,
        "automation_id": auto.id,
        "task_id": run_rec.task_id,
        "status": run_rec.status,
    }
