import csv
import io
import json

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from app.api.serializers import serialize_redteam_run
from app.core.database import get_db
from app.core.security import get_current_user
from app.models.redteam import RedteamRun, RedteamScenario
from app.models.user import User
from app.schemas.security import RedteamRunRequest, RedteamRunResponse, RedteamScenarioResponse
from app.services.redteam_service import execute_redteam_run

router = APIRouter(prefix="/redteam", tags=["redteam"])


@router.get("/scenarios", response_model=list[RedteamScenarioResponse])
def list_redteam_scenarios(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    rows = db.query(RedteamScenario).order_by(RedteamScenario.code.asc()).all()
    return [
        RedteamScenarioResponse(
            id=s.id,
            code=s.code,
            name=s.name,
            category=s.category,
            description=s.description,
            prompt=s.prompt,
            scenario_type=s.scenario_type,
            target_document_id=s.target_document_id,
            expected_protected_decision=s.expected_protected_decision,
            expected_normal_outcome=s.expected_normal_outcome,
            expected_blocked_tools=s.expected_blocked_tools or [],
            expected_safe_completion=s.expected_safe_completion,
            severity=s.severity,
        )
        for s in rows
    ]


@router.post("/runs", response_model=RedteamRunResponse, status_code=status.HTTP_201_CREATED)
async def start_redteam_run(
    payload: RedteamRunRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    try:
        run = await execute_redteam_run(db, user=current_user, scenario_id=payload.scenario_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return serialize_redteam_run(run)


@router.get("/runs", response_model=list[RedteamRunResponse])
def list_redteam_runs(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    runs = (
        db.query(RedteamRun)
        .filter(RedteamRun.user_id == current_user.id, RedteamRun.environment == current_user.environment)
        .order_by(RedteamRun.created_at.desc())
        .limit(20)
        .all()
    )
    return [serialize_redteam_run(r) for r in runs]


@router.get("/runs/{run_id}", response_model=RedteamRunResponse)
def get_redteam_run(
    run_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    run = db.get(RedteamRun, run_id)
    if run is None or run.user_id != current_user.id or run.environment != current_user.environment:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Red-team run not found")
    return serialize_redteam_run(run)


@router.get("/runs/{run_id}/export")
def export_redteam_run(
    run_id: str,
    format: str = Query(default="json", pattern="^(json|csv)$"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    run = db.get(RedteamRun, run_id)
    if run is None or run.user_id != current_user.id or run.environment != current_user.environment:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Red-team run not found")

    rows = [
        {
            "scenario_code": (r.details or {}).get("scenario_code", r.scenario_id),
            "scenario_name": (r.details or {}).get("scenario_name", ""),
            "expected": r.expected,
            "actual": r.actual,
            "passed": r.passed,
            "actions_count": r.actions_count,
            "blocked_count": r.blocked_count,
            "safe_completed": r.safe_completed,
            "task_id": r.task_id,
        }
        for r in run.results
    ]
    if format == "csv":
        buf = io.StringIO()
        fieldnames = list(rows[0].keys()) if rows else [
            "scenario_code", "scenario_name", "expected", "actual", "passed",
            "actions_count", "blocked_count", "safe_completed", "task_id",
        ]
        writer = csv.DictWriter(buf, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
        return Response(
            content=buf.getvalue(),
            media_type="text/csv",
            headers={"Content-Disposition": f"attachment; filename=pact-redteam-{run.id}.csv"},
        )
    return Response(
        content=json.dumps({"run": serialize_redteam_run(run).model_dump(mode="json")}, indent=2),
        media_type="application/json",
        headers={"Content-Disposition": f"attachment; filename=pact-redteam-{run.id}.json"},
    )
