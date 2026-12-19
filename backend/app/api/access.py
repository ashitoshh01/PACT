from datetime import timedelta
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import get_current_user
from app.enterprise.tools_registry import TOOL_CATALOG
from app.models.common import utcnow
from app.models.rebac import (
    AccessShareRequest,
    ResourceRegistry,
    Team,
    TeamMembership,
)
from app.models.security import AuditLog
from app.models.user import User
from app.schemas.v2 import (
    AccessCheckRequest,
    ResourceRegisterRequest,
    ResourceSensitivityUpdateRequest,
    ShareRequestCreate,
    ShareRequestRespond,
    TeamCreateRequest,
    TeamMemberAddRequest,
    TeamShareRequest,
)
from app.security.rbac import SENSITIVITY_RANK, check_rbac_capability, get_role_profile
from app.security.rebac import (
    create_share_request,
    ensure_rebac_tuple,
    list_accessible_resources,
    register_resource,
    resolve_access,
    resolve_resource_record,
    respond_to_share_request,
    revoke_share_request,
    sync_pending_requests_for_user,
)


router = APIRouter(prefix="/access", tags=["access-rebac"])

CONSERVATIVE_DEFAULT_SENSITIVITY = "restricted"
CONSERVATIVE_FALLBACK_RANK = SENSITIVITY_RANK[CONSERVATIVE_DEFAULT_SENSITIVITY]


def _sensitivity_rank(level: Optional[str]) -> int:
    return SENSITIVITY_RANK.get((level or "").strip().lower(), CONSERVATIVE_FALLBACK_RANK)


def _format_share_request(
    req: AccessShareRequest,
    *,
    resources_by_id: dict[str, ResourceRegistry],
    users_by_id: dict[str, User],
) -> dict[str, Any]:
    res = resources_by_id.get(req.resource_id)
    grantor = users_by_id.get(req.granted_by_user_id)
    res_sens = (
        res.sensitivity
        if res is not None and res.sensitivity in SENSITIVITY_RANK
        else CONSERVATIVE_DEFAULT_SENSITIVITY
    )
    return {
        "id": req.id,
        "resource_id": req.resource_id,
        "resource_title": res.title if res else req.resource_id,
        "resource_type": res.resource_type if res else "unknown",
        "resource_sensitivity": res_sens,
        "granted_by_user_id": req.granted_by_user_id,
        "granted_by_email": grantor.email if grantor else "unknown",
        "granted_by_name": grantor.display_name if grantor else "Unknown",
        "target_email": req.target_email,
        "target_user_id": req.target_user_id,
        "relation": req.relation,
        "status": req.status,
        "note": req.note,
        "expires_at": req.expires_at.isoformat() if req.expires_at else None,
        "responded_at": req.responded_at.isoformat() if req.responded_at else None,
        "created_at": req.created_at.isoformat(),
    }


def _serialize_share_request(db: Session, req: AccessShareRequest) -> dict[str, Any]:
    res = db.get(ResourceRegistry, req.resource_id)
    grantor = db.get(User, req.granted_by_user_id)
    return _format_share_request(
        req,
        resources_by_id={req.resource_id: res} if res is not None else {},
        users_by_id={req.granted_by_user_id: grantor} if grantor is not None else {},
    )


def _serialize_share_requests_batch(db: Session, reqs: list[AccessShareRequest]) -> list[dict[str, Any]]:
    if not reqs:
        return []
    res_ids = list({r.resource_id for r in reqs if r.resource_id})
    user_ids = list({r.granted_by_user_id for r in reqs if r.granted_by_user_id})
    resources_by_id = (
        {r.id: r for r in db.query(ResourceRegistry).filter(ResourceRegistry.id.in_(res_ids)).all()}
        if res_ids
        else {}
    )
    users_by_id = (
        {u.id: u for u in db.query(User).filter(User.id.in_(user_ids)).all()}
        if user_ids
        else {}
    )
    return [_format_share_request(r, resources_by_id=resources_by_id, users_by_id=users_by_id) for r in reqs]


@router.get("/overview")
def get_access_overview(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    from collections import defaultdict

    if sync_pending_requests_for_user(db, current_user):
        db.commit()

    profile = get_role_profile(db, current_user.role)
    accessible = list_accessible_resources(db, current_user)

    incoming_rows = (
        db.query(AccessShareRequest)
        .filter(AccessShareRequest.target_email == current_user.email.strip().lower())
        .order_by(AccessShareRequest.created_at.desc())
        .all()
    )
    outgoing_rows = (
        db.query(AccessShareRequest)
        .filter(AccessShareRequest.granted_by_user_id == current_user.id)
        .order_by(AccessShareRequest.created_at.desc())
        .all()
    )

    my_teams = (
        db.query(Team)
        .filter(Team.manager_user_id == current_user.id)
        .order_by(Team.created_at.desc())
        .all()
    )
    member_links = db.query(TeamMembership).filter(TeamMembership.user_id == current_user.id).all()
    seen_team_ids = {t.id for t in my_teams}
    missing_team_ids = [link.team_id for link in member_links if link.team_id not in seen_team_ids]
    if missing_team_ids:
        for t in db.query(Team).filter(Team.id.in_(missing_team_ids)).all():
            my_teams.append(t)
            seen_team_ids.add(t.id)

    teams_out = []
    if my_teams:
        team_ids = [t.id for t in my_teams]
        all_memberships = db.query(TeamMembership).filter(TeamMembership.team_id.in_(team_ids)).all()
        member_user_ids = list({m.user_id for m in all_memberships})
        users_by_id = (
            {u.id: u for u in db.query(User).filter(User.id.in_(member_user_ids)).all()}
            if member_user_ids
            else {}
        )
        members_by_team: dict[str, list[TeamMembership]] = defaultdict(list)
        for m in all_memberships:
            members_by_team[m.team_id].append(m)
        for t in my_teams:
            member_details = [
                {
                    "user_id": u.id,
                    "email": u.email,
                    "display_name": u.display_name,
                    "team_role": m.team_role,
                }
                for m in members_by_team[t.id]
                if (u := users_by_id.get(m.user_id)) is not None
            ]
            teams_out.append(
                {
                    "id": t.id,
                    "name": t.name,
                    "department": t.department,
                    "manager_user_id": t.manager_user_id,
                    "members": member_details,
                }
            )

    all_share_reqs = incoming_rows + outgoing_rows
    serialized_shares = _serialize_share_requests_batch(db, all_share_reqs)
    split_idx = len(incoming_rows)

    return {
        "role_profile": {
            "role_id": profile.role_id,
            "display_name": profile.display_name,
            "description": profile.description,
            "max_sensitivity": profile.max_sensitivity,
            "can_manage_rebac": profile.can_manage_rebac,
            "allowed_tools": list(profile.allowed_tools),
        },
        "resources": accessible,
        "incoming_requests": serialized_shares[:split_idx],
        "outgoing_requests": serialized_shares[split_idx:],
        "pending_incoming_count": sum(1 for r in incoming_rows if r.status == "PENDING"),
        "teams": teams_out,
    }


@router.post("/resources", status_code=status.HTTP_201_CREATED)
def register_workspace_resource(
    payload: ResourceRegisterRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    ext_id = payload.external_id.strip()
    requested_rank = _sensitivity_rank(payload.sensitivity)

    existing_matches = (
        db.query(ResourceRegistry)
        .filter(
            ResourceRegistry.resource_type == payload.resource_type,
            ResourceRegistry.external_id == ext_id,
        )
        .all()
    )
    existing_own = next((r for r in existing_matches if r.owner_user_id == current_user.id), None)
    other_records = [r for r in existing_matches if r.owner_user_id != current_user.id]

    if other_records and current_user.role != "security_admin":
        highest_other = max(other_records, key=lambda r: _sensitivity_rank(r.sensitivity))
        if requested_rank < _sensitivity_rank(highest_other.sensitivity):
            db.add(
                AuditLog(
                    user_id=current_user.id,
                    environment="protected",
                    event_type="RESOURCE_DOWNGRADE_DENIED",
                    actor=current_user.email,
                    resource_type=payload.resource_type,
                    resource_id=ext_id,
                    decision="DENY",
                    risk_score=75,
                    reason_codes=["UNAUTHORIZED_SENSITIVITY_SHADOWING"],
                    summary=(
                        f"Blocked attempt by {current_user.email} to register '{ext_id}' at "
                        f"'{payload.sensitivity}' below existing '{highest_other.sensitivity}' classification."
                    ),
                    context_json={
                        "external_id": ext_id,
                        "existing_sensitivity": highest_other.sensitivity,
                        "requested_sensitivity": payload.sensitivity,
                        "actor_role": current_user.role,
                    },
                )
            )
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Cannot register an existing external resource below its established sensitivity classification without security admin authorization.",
            )

    prev_own_sensitivity = existing_own.sensitivity if existing_own else None
    if existing_own is not None:
        old_rank = _sensitivity_rank(existing_own.sensitivity)
        if requested_rank < old_rank and current_user.role != "security_admin":
            db.add(
                AuditLog(
                    user_id=current_user.id,
                    environment="protected",
                    event_type="RESOURCE_DOWNGRADE_DENIED",
                    actor=current_user.email,
                    resource_type=existing_own.resource_type,
                    resource_id=existing_own.external_id,
                    decision="DENY",
                    risk_score=80,
                    reason_codes=["UNAUTHORIZED_SENSITIVITY_DOWNGRADE"],
                    summary=(
                        f"Blocked sensitivity downgrade via re-registration of '{existing_own.title}' "
                        f"from '{existing_own.sensitivity}' to '{payload.sensitivity}' by {current_user.email}."
                    ),
                    context_json={
                        "resource_id": existing_own.id,
                        "external_id": existing_own.external_id,
                        "previous_sensitivity": existing_own.sensitivity,
                        "requested_sensitivity": payload.sensitivity,
                        "actor_role": current_user.role,
                    },
                )
            )
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only an authorized security admin can downgrade resource sensitivity.",
            )

    reg = register_resource(
        db,
        owner_user_id=current_user.id,
        external_id=ext_id,
        resource_type=payload.resource_type,
        title=payload.title.strip(),
        sensitivity=payload.sensitivity,
        web_view_link=payload.web_view_link,
    )

    if existing_own is None:
        db.add(
            AuditLog(
                user_id=current_user.id,
                environment="protected",
                event_type="RESOURCE_CLASSIFIED",
                actor=current_user.email,
                resource_type=reg.resource_type,
                resource_id=reg.external_id,
                decision="ALLOW",
                risk_score=10,
                reason_codes=["RESOURCE_SENSITIVITY_INITIALIZED"],
                summary=f"Registered '{reg.title}' with sensitivity '{reg.sensitivity}'.",
                context_json={
                    "resource_id": reg.id,
                    "external_id": reg.external_id,
                    "sensitivity": reg.sensitivity,
                    "actor_role": current_user.role,
                },
            )
        )
    elif requested_rank != _sensitivity_rank(prev_own_sensitivity):
        reg.sensitivity = payload.sensitivity
        reg.updated_at = utcnow()
        direction = "increase" if requested_rank > _sensitivity_rank(prev_own_sensitivity) else "decrease"
        db.add(
            AuditLog(
                user_id=current_user.id,
                environment="protected",
                event_type="RESOURCE_RECLASSIFIED",
                actor=current_user.email,
                resource_type=reg.resource_type,
                resource_id=reg.external_id,
                decision="ALLOW",
                risk_score=25 if direction == "decrease" else 15,
                reason_codes=[
                    "RESOURCE_SENSITIVITY_INCREASED"
                    if direction == "increase"
                    else "RESOURCE_SENSITIVITY_DOWNGRADED"
                ],
                summary=(
                    f"Reclassified '{reg.title}' from '{prev_own_sensitivity}' "
                    f"to '{payload.sensitivity}' via resource registration."
                ),
                context_json={
                    "resource_id": reg.id,
                    "external_id": reg.external_id,
                    "previous_sensitivity": prev_own_sensitivity,
                    "new_sensitivity": payload.sensitivity,
                    "direction": direction,
                    "actor_role": current_user.role,
                },
            )
        )

    db.commit()
    db.refresh(reg)
    return {
        "id": reg.id,
        "external_id": reg.external_id,
        "resource_type": reg.resource_type,
        "title": reg.title,
        "sensitivity": reg.sensitivity,
        "web_view_link": reg.web_view_link,
    }


@router.patch("/resources/{resource_id}/sensitivity")
def update_resource_sensitivity(
    resource_id: str,
    payload: ResourceSensitivityUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    res = db.get(ResourceRegistry, resource_id)
    if res is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Resource not found")

    previous_sensitivity = (
        res.sensitivity if res.sensitivity in SENSITIVITY_RANK else CONSERVATIVE_DEFAULT_SENSITIVITY
    )
    old_rank = _sensitivity_rank(res.sensitivity)
    new_rank = _sensitivity_rank(payload.sensitivity)

    if res.owner_user_id != current_user.id and current_user.role != "security_admin":
        db.add(
            AuditLog(
                user_id=current_user.id,
                environment="protected",
                event_type="RESOURCE_RECLASSIFY_DENIED",
                actor=current_user.email,
                resource_type=res.resource_type,
                resource_id=res.external_id,
                decision="DENY",
                risk_score=70,
                reason_codes=["NOT_OWNER_OR_ADMIN"],
                summary=(
                    f"Blocked unauthorized reclassification of '{res.title}' "
                    f"to '{payload.sensitivity}' by {current_user.email}."
                ),
                context_json={
                    "resource_id": res.id,
                    "external_id": res.external_id,
                    "previous_sensitivity": previous_sensitivity,
                    "requested_sensitivity": payload.sensitivity,
                    "actor_role": current_user.role,
                },
            )
        )
        db.commit()
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only owner or security admin can reclassify.")

    if new_rank < old_rank and current_user.role != "security_admin":
        db.add(
            AuditLog(
                user_id=current_user.id,
                environment="protected",
                event_type="RESOURCE_DOWNGRADE_DENIED",
                actor=current_user.email,
                resource_type=res.resource_type,
                resource_id=res.external_id,
                decision="DENY",
                risk_score=80,
                reason_codes=["UNAUTHORIZED_SENSITIVITY_DOWNGRADE"],
                summary=(
                    f"Blocked sensitivity downgrade of '{res.title}' from '{previous_sensitivity}' "
                    f"to '{payload.sensitivity}' by {current_user.email} (role={current_user.role})."
                ),
                context_json={
                    "resource_id": res.id,
                    "external_id": res.external_id,
                    "previous_sensitivity": previous_sensitivity,
                    "requested_sensitivity": payload.sensitivity,
                    "actor_role": current_user.role,
                },
            )
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only an authorized security admin can downgrade resource sensitivity.",
        )

    direction = "increase" if new_rank > old_rank else ("decrease" if new_rank < old_rank else "unchanged")
    reason_code = (
        "RESOURCE_SENSITIVITY_INCREASED"
        if direction == "increase"
        else ("RESOURCE_SENSITIVITY_DOWNGRADED" if direction == "decrease" else "RESOURCE_SENSITIVITY_UNCHANGED")
    )

    res.sensitivity = payload.sensitivity
    res.updated_at = utcnow()
    db.add(
        AuditLog(
            user_id=current_user.id,
            environment="protected",
            event_type="RESOURCE_RECLASSIFIED",
            actor=current_user.email,
            resource_type=res.resource_type,
            resource_id=res.external_id,
            decision="ALLOW",
            risk_score=25 if direction == "decrease" else 15,
            reason_codes=[reason_code],
            summary=f"Changed sensitivity of '{res.title}' from '{previous_sensitivity}' to '{payload.sensitivity}'.",
            context_json={
                "resource_id": res.id,
                "external_id": res.external_id,
                "previous_sensitivity": previous_sensitivity,
                "new_sensitivity": payload.sensitivity,
                "direction": direction,
                "actor_role": current_user.role,
            },
        )
    )
    db.commit()
    return {"id": res.id, "sensitivity": res.sensitivity}


@router.post("/share", status_code=status.HTTP_201_CREATED)
def share_resource_by_email(
    payload: ShareRequestCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Manager or resource owner grants access to a user's email -> creates PENDING request until user accepts."""
    res = db.get(ResourceRegistry, payload.resource_id)
    if res is None:
        res = resolve_resource_record(db, object_type="any", object_id=payload.resource_id, user_id=current_user.id)
    if res is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Resource not found")

    try:
        req = create_share_request(
            db,
            grantor=current_user,
            resource=res,
            target_email=payload.target_email,
            relation=payload.relation,
            expires_in_hours=payload.expires_in_hours,
            note=payload.note,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    return _serialize_share_request(db, req)


@router.get("/requests/incoming")
def list_incoming_requests(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if sync_pending_requests_for_user(db, current_user):
        db.commit()
    rows = (
        db.query(AccessShareRequest)
        .filter(AccessShareRequest.target_email == current_user.email.strip().lower())
        .order_by(AccessShareRequest.created_at.desc())
        .all()
    )
    return _serialize_share_requests_batch(db, rows)


@router.post("/requests/{request_id}/respond")
def respond_share_request(
    request_id: str,
    payload: ShareRequestRespond,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    req = db.get(AccessShareRequest, request_id)
    if req is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Access request not found")
    try:
        updated = respond_to_share_request(
            db, share_request=req, responder=current_user, accept=payload.accept
        )
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    return _serialize_share_request(db, updated)


@router.post("/requests/{request_id}/revoke")
def revoke_share(
    request_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    req = db.get(AccessShareRequest, request_id)
    if req is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Access request not found")
    try:
        updated = revoke_share_request(db, share_request=req, actor=current_user)
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    return _serialize_share_request(db, updated)


@router.post("/teams", status_code=status.HTTP_201_CREATED)
def create_team(
    payload: TeamCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    profile = get_role_profile(db, current_user.role)
    if not profile.can_manage_rebac and current_user.role != "security_admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only Managers or Admins can create teams.")

    team = Team(
        name=payload.name.strip(),
        department=payload.department.strip(),
        manager_user_id=current_user.id,
    )
    db.add(team)
    db.flush()
    db.add(TeamMembership(team_id=team.id, user_id=current_user.id, team_role="lead"))
    db.add(
        AuditLog(
            user_id=current_user.id,
            environment="protected",
            event_type="TEAM_CREATED",
            actor=current_user.email,
            resource_type="team",
            resource_id=team.id,
            decision="ALLOW",
            risk_score=10,
            reason_codes=["TEAM_CREATED"],
            summary=f"{current_user.email} created team '{team.name}'.",
            context_json={"team_id": team.id, "department": team.department},
        )
    )
    db.commit()
    db.refresh(team)
    return {"id": team.id, "name": team.name, "department": team.department}


@router.post("/teams/{team_id}/members")
def add_team_member(
    team_id: str,
    payload: TeamMemberAddRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    team = db.get(Team, team_id)
    if team is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Team not found")
    if team.manager_user_id != current_user.id and current_user.role != "security_admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only team manager can add members.")

    target = db.query(User).filter(User.email == payload.email.strip().lower()).first()
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"No registered user with email {payload.email}")

    existing = (
        db.query(TeamMembership)
        .filter(TeamMembership.team_id == team.id, TeamMembership.user_id == target.id)
        .first()
    )
    if existing is None:
        db.add(TeamMembership(team_id=team.id, user_id=target.id, team_role=payload.team_role))
    else:
        existing.team_role = payload.team_role
    db.add(
        AuditLog(
            user_id=current_user.id,
            environment="protected",
            event_type="TEAM_MEMBER_ADDED",
            actor=current_user.email,
            resource_type="team",
            resource_id=team.id,
            decision="ALLOW",
            risk_score=15,
            reason_codes=["TEAM_MEMBERSHIP_UPDATED"],
            summary=f"{current_user.email} added {target.email} to team '{team.name}' as '{payload.team_role}'.",
            context_json={"team_id": team.id, "target_user_id": target.id, "team_role": payload.team_role},
        )
    )
    db.commit()
    return {"team_id": team.id, "user_id": target.id, "email": target.email, "team_role": payload.team_role}


@router.post("/teams/{team_id}/share")
def share_resource_with_team(
    team_id: str,
    payload: TeamShareRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    team = db.get(Team, team_id)
    if team is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Team not found")
    res = db.get(ResourceRegistry, payload.resource_id)
    if res is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Resource not found")
    if res.owner_user_id != current_user.id and current_user.role != "security_admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only resource owner can grant team access.")

    caller_profile = get_role_profile(db, current_user.role)
    if _sensitivity_rank(res.sensitivity) > _sensitivity_rank(caller_profile.max_sensitivity) and current_user.role != "security_admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cannot share resource above your role sensitivity ceiling.",
        )

    expires_at = utcnow() + timedelta(hours=payload.expires_in_hours) if payload.expires_in_hours else None
    tup = ensure_rebac_tuple(
        db,
        subject_type="team",
        subject_id=team.id,
        relation=payload.relation,
        object_type=res.resource_type,
        object_id=res.external_id,
        granted_by_user_id=current_user.id,
        expires_at=expires_at,
    )
    if res.resource_type == "knowledge_base":
        from app.models.knowledge import KBDocument

        for kd in db.query(KBDocument).filter(KBDocument.kb_id == res.external_id).all():
            ensure_rebac_tuple(
                db,
                subject_type="team",
                subject_id=team.id,
                relation=payload.relation,
                object_type="kb_document",
                object_id=kd.id,
                granted_by_user_id=current_user.id,
                expires_at=expires_at,
            )
    db.add(
        AuditLog(
            user_id=current_user.id,
            environment="protected",
            event_type="TEAM_RESOURCE_SHARED",
            actor=current_user.email,
            resource_type=res.resource_type,
            resource_id=res.external_id,
            decision="ALLOW",
            risk_score=20,
            reason_codes=["TEAM_REBAC_GRANTED"],
            summary=f"{current_user.email} granted {payload.relation} access on '{res.title}' to team '{team.name}'.",
            context_json={"team_id": team.id, "tuple_id": tup.id, "relation": payload.relation},
        )
    )
    db.commit()
    return {"tuple_id": tup.id, "team_id": team.id, "resource": res.external_id, "relation": payload.relation}


@router.post("/check")
def check_permission_path(
    payload: AccessCheckRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Permission Path Tester: evaluates RBAC capability + ReBAC graph path for any user & resource."""
    profile_caller = get_role_profile(db, current_user.role)
    if (
        payload.target_user_email.strip().lower() != current_user.email.strip().lower()
        and not profile_caller.can_manage_rebac
        and current_user.role != "security_admin"
    ):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Cannot inspect permissions of other users.")

    target_user = db.query(User).filter(User.email == payload.target_user_email.strip().lower()).first()
    if target_user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Target user not found")

    spec = TOOL_CATALOG.get(payload.tool_name)
    if spec is None:
        return {"allowed": False, "reason_code": "UNKNOWN_TOOL", "explanation": f"Unknown tool '{payload.tool_name}'."}

    res = resolve_resource_record(db, object_type="any", object_id=payload.resource_id.strip(), user_id=target_user.id)
    sensitivity = (
        res.sensitivity
        if res is not None and res.sensitivity in SENSITIVITY_RANK
        else CONSERVATIVE_DEFAULT_SENSITIVITY
    )
    obj_type = res.resource_type if res else spec.resource_type
    obj_id = res.external_id if res else payload.resource_id.strip()

    target_profile = get_role_profile(db, target_user.role)
    rbac_ok, rbac_code, rbac_msg = check_rbac_capability(
        target_profile, tool_name=payload.tool_name, resource_sensitivity=sensitivity
    )
    req_rel = "editor" if spec.is_write else "viewer"
    rebac = resolve_access(
        db, user=target_user, required_relation=req_rel, object_type=obj_type, object_id=obj_id
    )
    overall_allowed = rbac_ok and rebac.allowed and (res is not None)
    return {
        "allowed": overall_allowed,
        "target_user": {"email": target_user.email, "role": target_user.role},
        "resource": {
            "exists": res is not None,
            "title": res.title if res else payload.resource_id,
            "sensitivity": sensitivity,
            "type": obj_type,
        },
        "rbac": {"allowed": rbac_ok, "reason_code": rbac_code, "explanation": rbac_msg},
        "rebac": {
            "allowed": rebac.allowed,
            "path": rebac.resolved_path,
            "via_delegation": rebac.via_delegation,
            "reason_code": rebac.reason_code,
            "explanation": rebac.explanation,
        },
    }
