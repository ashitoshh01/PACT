from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional, Sequence

from sqlalchemy.orm import Session

from app.models.knowledge import KBDocument, KBDocumentSegment, KnowledgeBase
from app.models.rebac import ResourceRegistry
from app.models.user import User
from app.security.intent_contract import verify_amendment
from app.security.rbac import SENSITIVITY_RANK, get_role_profile
from app.security.rebac import resolve_access


@dataclass
class AllowedDocsResult:
    allowed_by_kb: dict[str, list[str]] = field(default_factory=dict)
    filtered_out_security_count: int = 0
    total_active_count: int = 0
    denied_reasons: list[str] = field(default_factory=list)


def _contract_permits_kb_or_doc(
    *,
    kb_id: str,
    doc_id: str,
    user: User,
    intent_contract: Optional[dict[str, Any]],
    contract_amendments: Optional[Sequence[dict[str, Any]]],
) -> bool:
    if not intent_contract:
        return True
    allowed_res = set(intent_contract.get("allowed_resources") or [])
    if "KB_ALL" in allowed_res or kb_id in allowed_res or f"kb:{kb_id}" in allowed_res or doc_id in allowed_res:
        return True
    for entry in contract_amendments or []:
        ok, _ = verify_amendment(
            entry,
            contract=intent_contract,
            task_id=str(intent_contract.get("task_id") or ""),
            principal_id=user.id,
        )
        if ok:
            added = entry.get("added_resource_id")
            if added in ("KB_ALL", kb_id, f"kb:{kb_id}", doc_id):
                return True
    return False


def compute_allowed_document_ids(
    db: Session,
    *,
    user: User,
    kb_ids: Sequence[str],
    intent_contract: Optional[dict[str, Any]] = None,
    contract_amendments: Optional[Sequence[dict[str, Any]]] = None,
) -> AllowedDocsResult:
    """Compute pre-retrieval deterministic allowlist: Active ∩ RBAC Ceiling ∩ ReBAC Graph ∩ TaskIntentContract."""
    profile = get_role_profile(db, user.role)
    role_max_rank = SENSITIVITY_RANK.get(profile.max_sensitivity, 0)

    result = AllowedDocsResult()
    for kb_id in kb_ids:
        result.allowed_by_kb[kb_id] = []
        kb = db.get(KnowledgeBase, kb_id)
        if kb is None or not kb.is_active:
            result.denied_reasons.append(f"KB '{kb_id}' inactive or missing")
            continue

        docs = (
            db.query(KBDocument)
            .filter(
                KBDocument.kb_id == kb_id,
                KBDocument.enabled.is_(True),
                KBDocument.archived.is_(False),
                KBDocument.indexing_status == "completed",
            )
            .all()
        )
        result.total_active_count += len(docs)

        kb_rebac = resolve_access(
            db,
            user=user,
            required_relation="viewer",
            object_type="knowledge_base",
            object_id=kb.id,
        )
        if not kb_rebac.allowed:
            result.filtered_out_security_count += len(docs)
            result.denied_reasons.append(f"ReBAC denied KB '{kb.name}': {kb_rebac.reason_code}")
            continue

        for doc in docs:
            # Dim 3: TaskIntentContract scope
            if not _contract_permits_kb_or_doc(
                kb_id=kb.id,
                doc_id=doc.id,
                user=user,
                intent_contract=intent_contract,
                contract_amendments=contract_amendments,
            ):
                result.filtered_out_security_count += 1
                result.denied_reasons.append(f"Contract excluded document '{doc.name}'")
                continue

            # Dim 1: RBAC Sensitivity Ceiling
            reg = db.get(ResourceRegistry, doc.resource_registry_id) if doc.resource_registry_id else None
            doc_sens = (
                reg.sensitivity
                if reg is not None
                else str((doc.doc_metadata_json or {}).get("sensitivity") or kb.default_sensitivity or "internal")
            )
            doc_rank = SENSITIVITY_RANK.get(doc_sens, 4)
            if doc_rank > role_max_rank:
                result.filtered_out_security_count += 1
                result.denied_reasons.append(
                    f"RBAC ceiling ({profile.max_sensitivity}) blocked '{doc.name}' ({doc_sens})"
                )
                continue

            # Dim 2: ReBAC document viewer check
            doc_rebac = resolve_access(
                db,
                user=user,
                required_relation="viewer",
                object_type="kb_document",
                object_id=doc.id,
            )
            if not doc_rebac.allowed:
                result.filtered_out_security_count += 1
                result.denied_reasons.append(f"ReBAC denied document '{doc.name}'")
                continue

            result.allowed_by_kb[kb_id].append(doc.id)

    return result


def authorize_retrieval_records(
    db: Session,
    *,
    user: User,
    segment_ids: Sequence[str],
    intent_contract: Optional[dict[str, Any]] = None,
    contract_amendments: Optional[Sequence[dict[str, Any]]] = None,
) -> tuple[set[str], int]:
    """TOCTOU canonical DB re-verification inside ProtectedToolExecutor / Finalizer before releasing chunks."""
    if not segment_ids:
        return set(), 0

    profile = get_role_profile(db, user.role)
    role_max_rank = SENSITIVITY_RANK.get(profile.max_sensitivity, 0)

    segments = db.query(KBDocumentSegment).filter(KBDocumentSegment.id.in_(list(segment_ids))).all()
    authorized: set[str] = set()
    blocked = 0

    kb_cache: dict[str, tuple[Optional[KnowledgeBase], bool]] = {}
    doc_cache: dict[str, tuple[Optional[KBDocument], Optional[ResourceRegistry], bool]] = {}

    for seg in segments:
        if not seg.enabled or seg.status != "completed":
            blocked += 1
            continue

        if seg.kb_id not in kb_cache:
            kb = db.get(KnowledgeBase, seg.kb_id)
            if kb is None or not kb.is_active:
                kb_cache[seg.kb_id] = (kb, False)
            else:
                kb_rebac = resolve_access(
                    db, user=user, required_relation="viewer", object_type="knowledge_base", object_id=kb.id
                )
                kb_cache[seg.kb_id] = (kb, kb_rebac.allowed)

        kb_obj, kb_allowed = kb_cache[seg.kb_id]
        if not kb_allowed or kb_obj is None:
            blocked += 1
            continue

        if seg.document_id not in doc_cache:
            doc = db.get(KBDocument, seg.document_id)
            if doc is None or not doc.enabled or doc.archived or doc.indexing_status != "completed":
                doc_cache[seg.document_id] = (doc, None, False)
            else:
                reg = db.get(ResourceRegistry, doc.resource_registry_id) if doc.resource_registry_id else None
                doc_sens = (
                    reg.sensitivity
                    if reg is not None
                    else str((doc.doc_metadata_json or {}).get("sensitivity") or kb_obj.default_sensitivity or "internal")
                )
                rbac_ok = SENSITIVITY_RANK.get(doc_sens, 4) <= role_max_rank
                contract_ok = _contract_permits_kb_or_doc(
                    kb_id=kb_obj.id,
                    doc_id=doc.id,
                    user=user,
                    intent_contract=intent_contract,
                    contract_amendments=contract_amendments,
                )
                rebac_ok = (
                    resolve_access(
                        db,
                        user=user,
                        required_relation="viewer",
                        object_type="kb_document",
                        object_id=doc.id,
                    ).allowed
                    if (rbac_ok and contract_ok)
                    else False
                )
                doc_cache[seg.document_id] = (doc, reg, bool(rbac_ok and contract_ok and rebac_ok))

        _, _, doc_allowed = doc_cache[seg.document_id]
        if not doc_allowed:
            blocked += 1
            continue

        authorized.add(seg.id)

    return authorized, blocked
