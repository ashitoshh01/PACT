from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.models.common import utcnow
from app.models.oauth import OAuthConnection
from app.models.rebac import (
    AccessShareRequest,
    RebacTuple,
    ResourceRegistry,
    Team,
    TeamMembership,
)
from app.models.security import AuditLog, Notification
from app.models.user import User
from app.security.rbac import SENSITIVITY_RANK, get_role_profile


RELATION_IMPLIED: dict[str, set[str]] = {
    "owner": {"owner", "editor", "viewer", "delegate_reader", "can_share"},
    "editor": {"editor", "viewer", "delegate_reader"},
    "viewer": {"viewer", "delegate_reader"},
    "delegate_reader": {"viewer", "delegate_reader"},
    "manager_of": {"manager_of"},
    "member": {"member"},
    "lead": {"lead", "member"},
}


@dataclass
class RebacResolution:
    allowed: bool
    resolved_path: list[str] = field(default_factory=list)
    effective_owner_user_id: Optional[str] = None
    via_delegation: bool = False
    matched_relation: Optional[str] = None
    reason_code: str = "REBAC_ACCESS_DENIED"
    explanation: str = ""


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _is_not_expired(expires_at: Optional[datetime], now: datetime) -> bool:
    exp = _as_utc(expires_at)
    return exp is None or exp > now


def _relation_satisfies(held_relation: str, required_relation: str) -> bool:
    implied = RELATION_IMPLIED.get(held_relation, {held_relation})
    return required_relation in implied


def resolve_resource_record(
    db: Session,
    *,
    object_type: str,
    object_id: str,
    user_id: Optional[str] = None,
) -> Optional[ResourceRegistry]:
    """Look up a registered resource by internal registry ID or external Google ID."""
    by_id = db.get(ResourceRegistry, object_id)
    if by_id is not None:
        return by_id
    q = db.query(ResourceRegistry).filter(ResourceRegistry.external_id == object_id)
    if object_type and object_type != "any":
        q = q.filter(ResourceRegistry.resource_type == object_type)
    candidates = q.all()
    if not candidates:
        return None
    if user_id:
        for c in candidates:
            if c.owner_user_id == user_id:
                return c
    return candidates[0]


def register_resource(
    db: Session,
    *,
    owner_user_id: str,
    external_id: str,
    resource_type: str,
    title: str,
    sensitivity: str = "internal",
    external_untrusted_source: bool = False,
    web_view_link: Optional[str] = None,
    metadata_json: Optional[dict[str, Any]] = None,
) -> ResourceRegistry:
    """Register or update a real resource and guarantee its owner ReBAC tuple exists."""
    existing = (
        db.query(ResourceRegistry)
        .filter(
            ResourceRegistry.owner_user_id == owner_user_id,
            ResourceRegistry.resource_type == resource_type,
            ResourceRegistry.external_id == external_id,
        )
        .first()
    )
    if existing is None:
        existing = ResourceRegistry(
            owner_user_id=owner_user_id,
            external_id=external_id,
            resource_type=resource_type,
            title=title[:255],
            sensitivity=sensitivity,
            external_untrusted_source=external_untrusted_source,
            web_view_link=web_view_link,
            metadata_json=metadata_json or {},
        )
        db.add(existing)
        db.flush()
    else:
        existing.title = title[:255]
        if web_view_link:
            existing.web_view_link = web_view_link
        if metadata_json:
            existing.metadata_json = {**(existing.metadata_json or {}), **metadata_json}
        existing.updated_at = utcnow()
        db.flush()

    ensure_rebac_tuple(
        db,
        subject_type="user",
        subject_id=owner_user_id,
        relation="owner",
        object_type=resource_type,
        object_id=external_id,
        granted_by_user_id=owner_user_id,
    )
    return existing


def ensure_rebac_tuple(
    db: Session,
    *,
    subject_type: str,
    subject_id: str,
    relation: str,
    object_type: str,
    object_id: str,
    granted_by_user_id: Optional[str] = None,
    share_request_id: Optional[str] = None,
    expires_at: Optional[datetime] = None,
) -> RebacTuple:
    existing = (
        db.query(RebacTuple)
        .filter(
            RebacTuple.subject_type == subject_type,
            RebacTuple.subject_id == subject_id,
            RebacTuple.relation == relation,
            RebacTuple.object_type == object_type,
            RebacTuple.object_id == object_id,
        )
        .first()
    )
    if existing is None:
        existing = RebacTuple(
            subject_type=subject_type,
            subject_id=subject_id,
            relation=relation,
            object_type=object_type,
            object_id=object_id,
            granted_by_user_id=granted_by_user_id,
            share_request_id=share_request_id,
            expires_at=expires_at,
        )
        db.add(existing)
        db.flush()
    else:
        existing.expires_at = expires_at
        existing.granted_by_user_id = granted_by_user_id
        existing.share_request_id = share_request_id
        db.flush()
    return existing


def get_user_team_ids(db: Session, user_id: str) -> dict[str, str]:
    """Return mapping of team_id -> membership role/name for teams the user belongs to or manages."""
    teams: dict[str, str] = {}
    joined = (
        db.query(TeamMembership.team_id, TeamMembership.team_role, Team.name)
        .outerjoin(Team, Team.id == TeamMembership.team_id)
        .filter(TeamMembership.user_id == user_id)
        .all()
    )
    for team_id, team_role, team_name in joined:
        label = team_name if team_name else team_id
        teams[team_id] = f"{team_role} of {label}"
    managed = db.query(Team.id, Team.name).filter(Team.manager_user_id == user_id).all()
    for t_id, t_name in managed:
        teams.setdefault(t_id, f"manager_of {t_name}")
    return teams


def resolve_access(
    db: Session,
    *,
    user: User,
    required_relation: str,
    object_type: str,
    object_id: str,
) -> RebacResolution:
    """Resolve direct or transitive team ReBAC access, returning a structured permission path."""
    now = utcnow()

    # 1. Mailbox ownership: user owns their PACT email & connected Google mailbox
    if object_type == "mailbox":
        target = object_id.strip().lower()
        owned_emails = {user.email.strip().lower()}
        conn = (
            db.query(OAuthConnection)
            .filter(
                OAuthConnection.user_id == user.id,
                OAuthConnection.provider == "google",
                OAuthConnection.status == "CONNECTED",
            )
            .first()
        )
        if conn and conn.provider_email:
            owned_emails.add(conn.provider_email.strip().lower())
        if target in owned_emails or target == "me":
            return RebacResolution(
                allowed=True,
                resolved_path=[f"user:{user.email} --[owner]--> mailbox:{target}"],
                effective_owner_user_id=user.id,
                via_delegation=False,
                matched_relation="owner",
                reason_code="REBAC_MAILBOX_OWNER",
                explanation=f"Principal owns mailbox '{target}'.",
            )

    # 2. Brand-new artifact creation placeholders, local compute transforms & multi-KB search scopes
    if object_type == "local_compute" or object_id in (
        "NEW_SHEET",
        "NEW_DOC",
        "DRIVE_ROOT",
        "DRIVE_SEARCH",
        "KB_ALL",
        "KB_LIST",
        "SLACK_ROOT",
        "SLACK_SEARCH",
        "GITHUB_ROOT",
    ):
        return RebacResolution(
            allowed=True,
            resolved_path=[f"user:{user.email} --[local_workspace]--> {object_type}:{object_id}"],
            effective_owner_user_id=user.id,
            via_delegation=False,
            matched_relation="owner",
            reason_code="REBAC_OWN_WORKSPACE_CREATION",
            explanation=f"Principal operates within their own PACT workspace ({object_id}).",
        )

    resource = resolve_resource_record(db, object_type=object_type, object_id=object_id, user_id=user.id)
    effective_obj_type = resource.resource_type if resource else object_type
    effective_obj_id = resource.external_id if resource else object_id
    owner_id = resource.owner_user_id if resource else None

    # 3. Direct ownership on ResourceRegistry
    if resource and resource.owner_user_id == user.id and _relation_satisfies("owner", required_relation):
        return RebacResolution(
            allowed=True,
            resolved_path=[f"user:{user.email} --[owner]--> {effective_obj_type}:{resource.title}"],
            effective_owner_user_id=user.id,
            via_delegation=False,
            matched_relation="owner",
            reason_code="REBAC_RESOURCE_OWNER",
            explanation=f"Principal owns '{resource.title}'.",
        )

    # 4. Direct user RebacTuple (matching external_id or resource.id)
    candidate_ids = {object_id, effective_obj_id}
    if resource:
        candidate_ids.add(resource.id)

    direct_tuples = (
        db.query(RebacTuple)
        .filter(
            RebacTuple.subject_type == "user",
            RebacTuple.subject_id == user.id,
            RebacTuple.object_type == effective_obj_type,
            RebacTuple.object_id.in_(list(candidate_ids)),
        )
        .all()
    )
    for tup in direct_tuples:
        if _is_not_expired(tup.expires_at, now) and _relation_satisfies(tup.relation, required_relation):
            via_del = owner_id is not None and owner_id != user.id
            label = resource.title if resource else effective_obj_id
            return RebacResolution(
                allowed=True,
                resolved_path=[f"user:{user.email} --[{tup.relation}]--> {effective_obj_type}:{label}"],
                effective_owner_user_id=owner_id or user.id,
                via_delegation=via_del,
                matched_relation=tup.relation,
                reason_code="REBAC_DIRECT_GRANT",
                explanation=f"Direct ReBAC '{tup.relation}' edge grants '{required_relation}' access to '{label}'.",
            )

    # 5. Transitive team RebacTuple
    user_teams = get_user_team_ids(db, user.id)
    if user_teams:
        team_tuples = (
            db.query(RebacTuple)
            .filter(
                RebacTuple.subject_type == "team",
                RebacTuple.subject_id.in_(list(user_teams.keys())),
                RebacTuple.object_type == effective_obj_type,
                RebacTuple.object_id.in_(list(candidate_ids)),
            )
            .all()
        )
        for tup in team_tuples:
            if _is_not_expired(tup.expires_at, now) and _relation_satisfies(tup.relation, required_relation):
                via_del = owner_id is not None and owner_id != user.id
                label = resource.title if resource else effective_obj_id
                team_desc = user_teams.get(tup.subject_id, tup.subject_id)
                return RebacResolution(
                    allowed=True,
                    resolved_path=[
                        f"user:{user.email} --[{team_desc}]--> team:{tup.subject_id} --[{tup.relation}]--> {effective_obj_type}:{label}"
                    ],
                    effective_owner_user_id=owner_id or user.id,
                    via_delegation=via_del,
                    matched_relation=tup.relation,
                    reason_code="REBAC_TEAM_TRANSITIVE_GRANT",
                    explanation=f"Transitive team membership grants '{tup.relation}' access to '{label}'.",
                )

    return RebacResolution(
        allowed=False,
        resolved_path=[],
        effective_owner_user_id=owner_id,
        via_delegation=False,
        matched_relation=None,
        reason_code="REBAC_ACCESS_DENIED",
        explanation=f"Principal '{user.email}' has no active '{required_relation}' ReBAC relationship to {effective_obj_type}:{object_id}.",
    )


def list_accessible_resources(db: Session, user: User) -> list[dict[str, Any]]:
    """List resources reachable by the user (filtered by active ReBAC tuples AND RBAC sensitivity ceiling).

    Uses constant batched queries instead of per-resource resolve_access() N+1 loops.
    """
    from collections import defaultdict
    from sqlalchemy import and_, or_

    now = utcnow()
    profile = get_role_profile(db, user.role)
    role_max_rank = SENSITIVITY_RANK.get(profile.max_sensitivity, 1)

    user_teams = get_user_team_ids(db, user.id)
    team_ids = list(user_teams.keys())

    # Load all active ReBAC tuples relevant to this user (direct or via team membership) in 1 query
    tuple_filters = [and_(RebacTuple.subject_type == "user", RebacTuple.subject_id == user.id)]
    if team_ids:
        tuple_filters.append(and_(RebacTuple.subject_type == "team", RebacTuple.subject_id.in_(team_ids)))
    relevant_tuples = db.query(RebacTuple).filter(or_(*tuple_filters)).all()

    direct_by_obj: dict[tuple[str, str], list[RebacTuple]] = defaultdict(list)
    team_by_obj: dict[tuple[str, str], list[RebacTuple]] = defaultdict(list)
    candidate_object_ids: set[str] = set()
    for tup in relevant_tuples:
        if not _is_not_expired(tup.expires_at, now):
            continue
        if not _relation_satisfies(tup.relation, "viewer"):
            continue
        key = (tup.object_type, tup.object_id)
        candidate_object_ids.add(tup.object_id)
        if tup.subject_type == "user":
            direct_by_obj[key].append(tup)
        else:
            team_by_obj[key].append(tup)

    # Load only resources owned by the user or referenced by active ReBAC tuples
    res_filters = [ResourceRegistry.owner_user_id == user.id]
    if candidate_object_ids:
        res_filters.append(ResourceRegistry.external_id.in_(list(candidate_object_ids)))
        res_filters.append(ResourceRegistry.id.in_(list(candidate_object_ids)))
    all_resources = (
        db.query(ResourceRegistry)
        .filter(or_(*res_filters))
        .order_by(ResourceRegistry.updated_at.desc())
        .all()
    )

    results: list[dict[str, Any]] = []
    for res in all_resources:
        matched_relation: Optional[str] = None
        resolved_path: list[str] = []
        via_delegation = False

        if res.owner_user_id == user.id and _relation_satisfies("owner", "viewer"):
            matched_relation = "owner"
            resolved_path = [f"user:{user.email} --[owner]--> {res.resource_type}:{res.title}"]
            via_delegation = False
        else:
            cand_keys = [(res.resource_type, res.external_id), (res.resource_type, res.id)]
            direct_hit = None
            for ck in cand_keys:
                hits = direct_by_obj.get(ck)
                if hits:
                    direct_hit = hits[0]
                    break
            if direct_hit is not None:
                matched_relation = direct_hit.relation
                resolved_path = [f"user:{user.email} --[{direct_hit.relation}]--> {res.resource_type}:{res.title}"]
                via_delegation = res.owner_user_id != user.id
            else:
                team_hit = None
                for ck in cand_keys:
                    hits = team_by_obj.get(ck)
                    if hits:
                        team_hit = hits[0]
                        break
                if team_hit is not None:
                    matched_relation = team_hit.relation
                    team_desc = user_teams.get(team_hit.subject_id, team_hit.subject_id)
                    resolved_path = [
                        f"user:{user.email} --[{team_desc}]--> team:{team_hit.subject_id} --[{team_hit.relation}]--> {res.resource_type}:{res.title}"
                    ]
                    via_delegation = res.owner_user_id != user.id

        if matched_relation is None:
            continue

        res_rank = SENSITIVITY_RANK.get(res.sensitivity, 1)
        results.append(
            {
                "id": res.id,
                "external_id": res.external_id,
                "resource_type": res.resource_type,
                "title": res.title,
                "owner_user_id": res.owner_user_id,
                "sensitivity": res.sensitivity,
                "web_view_link": res.web_view_link,
                "relation": matched_relation,
                "resolved_path": resolved_path,
                "via_delegation": via_delegation,
                "blocked_by_rbac_ceiling": res_rank > role_max_rank,
                "created_at": res.created_at.isoformat(),
                "updated_at": res.updated_at.isoformat(),
            }
        )

    return results


def sync_pending_requests_for_user(db: Session, user: User) -> bool:
    """Link any pending email-targeted share invitations to a newly registered or matching user."""
    email_norm = user.email.strip().lower()
    now = utcnow()
    pending = (
        db.query(AccessShareRequest)
        .filter(
            AccessShareRequest.target_email == email_norm,
            AccessShareRequest.target_user_id.is_(None),
        )
        .all()
    )
    changed = False
    for req in pending:
        req.target_user_id = user.id
        if req.status == "PENDING" and req.expires_at and _as_utc(req.expires_at) <= now:
            req.status = "EXPIRED"
        changed = True
    if changed:
        db.flush()
    return changed


def create_share_request(
    db: Session,
    *,
    grantor: User,
    resource: ResourceRegistry,
    target_email: str,
    relation: str = "viewer",
    expires_in_hours: Optional[int] = None,
    note: Optional[str] = None,
) -> AccessShareRequest:
    """Manager or resource owner creates a PENDING email share request requiring recipient acceptance."""
    email_norm = target_email.strip().lower()
    if email_norm == grantor.email.strip().lower():
        raise ValueError("Cannot send a share request to yourself.")

    if relation not in ("viewer", "editor"):
        raise ValueError("Relation must be 'viewer' or 'editor'.")

    profile = get_role_profile(db, grantor.role)
    is_owner = resource.owner_user_id == grantor.id
    if not is_owner and not profile.can_manage_rebac and grantor.role != "security_admin":
        raise PermissionError("Only the resource owner, a Manager, or Security Admin can share resources.")

    grantor_max_rank = SENSITIVITY_RANK.get(profile.max_sensitivity, 1)
    res_sens_rank = SENSITIVITY_RANK.get(resource.sensitivity, 4)
    if res_sens_rank > grantor_max_rank and grantor.role != "security_admin":
        raise PermissionError(
            f"Cannot share resource with sensitivity '{resource.sensitivity}' above your role ceiling ('{profile.max_sensitivity}')."
        )

    if not is_owner and grantor.role != "security_admin":
        res = resolve_access(
            db,
            user=grantor,
            required_relation="owner",
            object_type=resource.resource_type,
            object_id=resource.external_id,
        )
        if not res.allowed:
            raise PermissionError("You do not hold ownership rights to share this resource.")

    target_user = db.query(User).filter(User.email == email_norm).first()
    expires_at = utcnow() + timedelta(hours=expires_in_hours) if expires_in_hours else None

    existing_pending = (
        db.query(AccessShareRequest)
        .filter(
            AccessShareRequest.resource_id == resource.id,
            AccessShareRequest.target_email == email_norm,
            AccessShareRequest.status == "PENDING",
        )
        .first()
    )
    if existing_pending:
        existing_pending.relation = relation
        existing_pending.note = note
        existing_pending.expires_at = expires_at
        existing_pending.target_user_id = target_user.id if target_user else None
        db.flush()
        req = existing_pending
    else:
        req = AccessShareRequest(
            resource_id=resource.id,
            granted_by_user_id=grantor.id,
            target_email=email_norm,
            target_user_id=target_user.id if target_user else None,
            relation=relation,
            status="PENDING",
            note=note,
            expires_at=expires_at,
        )
        db.add(req)
        db.flush()

    if target_user is not None:
        db.add(
            Notification(
                user_id=target_user.id,
                title=f"Resource access request from {grantor.display_name}",
                message=f"{grantor.email} offered {relation} access to '{resource.title}'. Accept in Access & Sharing to enable agent access.",
                severity="info",
            )
        )

    db.add(
        AuditLog(
            user_id=grantor.id,
            environment="protected",
            event_type="ACCESS_SHARE_REQUESTED",
            actor=grantor.email,
            resource_type=resource.resource_type,
            resource_id=resource.external_id,
            decision="ALLOW",
            risk_score=15,
            reason_codes=["REBAC_SHARE_INVITE_CREATED"],
            summary=f"{grantor.email} sent a {relation} access request for '{resource.title}' to {email_norm} (awaiting acceptance).",
            context_json={
                "share_request_id": req.id,
                "target_email": email_norm,
                "relation": relation,
                "expires_at": expires_at.isoformat() if expires_at else None,
            },
        )
    )
    db.commit()
    db.refresh(req)
    return req


def respond_to_share_request(
    db: Session,
    *,
    share_request: AccessShareRequest,
    responder: User,
    accept: bool,
) -> AccessShareRequest:
    """Recipient explicitly accepts or declines an incoming share request."""
    if share_request.target_email.strip().lower() != responder.email.strip().lower():
        raise PermissionError("This access request is addressed to a different email.")

    if share_request.status != "PENDING":
        raise ValueError(f"Access request is already {share_request.status}.")

    now = utcnow()
    if share_request.expires_at and _as_utc(share_request.expires_at) <= now:
        share_request.status = "EXPIRED"
        db.commit()
        raise ValueError("This access request has expired.")

    resource = db.get(ResourceRegistry, share_request.resource_id)
    if resource is None:
        raise ValueError("Underlying resource no longer exists.")

    share_request.target_user_id = responder.id
    share_request.responded_at = now

    if accept:
        share_request.status = "ACCEPTED"
        ensure_rebac_tuple(
            db,
            subject_type="user",
            subject_id=responder.id,
            relation=share_request.relation,
            object_type=resource.resource_type,
            object_id=resource.external_id,
            granted_by_user_id=share_request.granted_by_user_id,
            share_request_id=share_request.id,
            expires_at=share_request.expires_at,
        )
        if resource.resource_type == "knowledge_base":
            from app.models.knowledge import KBDocument

            kb_docs = db.query(KBDocument).filter(KBDocument.kb_id == resource.external_id).all()
            for kd in kb_docs:
                ensure_rebac_tuple(
                    db,
                    subject_type="user",
                    subject_id=responder.id,
                    relation=share_request.relation,
                    object_type="kb_document",
                    object_id=kd.id,
                    granted_by_user_id=share_request.granted_by_user_id,
                    share_request_id=share_request.id,
                    expires_at=share_request.expires_at,
                )
        event_type = "ACCESS_SHARE_ACCEPTED"
        summary = f"{responder.email} accepted {share_request.relation} access to '{resource.title}'."
    else:
        share_request.status = "DECLINED"
        event_type = "ACCESS_SHARE_DECLINED"
        summary = f"{responder.email} declined access to '{resource.title}'."

    db.add(
        Notification(
            user_id=share_request.granted_by_user_id,
            title=f"Access request {'accepted' if accept else 'declined'} by {responder.display_name}",
            message=summary,
            severity="info",
        )
    )
    db.add(
        AuditLog(
            user_id=responder.id,
            environment="protected",
            event_type=event_type,
            actor=responder.email,
            resource_type=resource.resource_type,
            resource_id=resource.external_id,
            decision="ALLOW",
            risk_score=10,
            reason_codes=[event_type],
            summary=summary,
            context_json={"share_request_id": share_request.id, "relation": share_request.relation},
        )
    )
    db.commit()
    db.refresh(share_request)
    return share_request


def revoke_share_request(
    db: Session,
    *,
    share_request: AccessShareRequest,
    actor: User,
) -> AccessShareRequest:
    """Revoke an existing share request and immediately remove its ReBAC tuple."""
    if share_request.granted_by_user_id != actor.id and actor.role != "security_admin":
        raise PermissionError("Only the grantor or a Security Admin can revoke this access grant.")

    share_request.status = "REVOKED"
    share_request.responded_at = utcnow()
    db.query(RebacTuple).filter(RebacTuple.share_request_id == share_request.id).delete()

    resource = db.get(ResourceRegistry, share_request.resource_id)
    db.add(
        AuditLog(
            user_id=actor.id,
            environment="protected",
            event_type="ACCESS_SHARE_REVOKED",
            actor=actor.email,
            resource_type=resource.resource_type if resource else "resource",
            resource_id=resource.external_id if resource else share_request.resource_id,
            decision="ALLOW",
            risk_score=15,
            reason_codes=["ACCESS_SHARE_REVOKED"],
            summary=f"{actor.email} revoked {share_request.target_email}'s access to '{resource.title if resource else share_request.resource_id}'.",
            context_json={"share_request_id": share_request.id},
        )
    )
    db.commit()
    db.refresh(share_request)
    return share_request
