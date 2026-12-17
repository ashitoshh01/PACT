from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.models.security import AuditLog, DataProvenanceRecord
from app.security.rbac import SENSITIVITY_RANK

INTEGRITY_RISK_RANK: dict[str, int] = {
    "trusted_internal": 0,
    "untrusted_external": 1,
    "injection_suspected": 2,
}


def _max_confidentiality(levels: list[str]) -> str:
    best = "public"
    best_rank = 0
    for lvl in levels:
        r = SENSITIVITY_RANK.get(lvl, 1)
        if r > best_rank:
            best_rank = r
            best = lvl
    return best


def _worst_integrity(labels: list[str]) -> str:
    worst = "trusted_internal"
    worst_rank = 0
    for lbl in labels:
        r = INTEGRITY_RISK_RANK.get(lbl, 0)
        if r > worst_rank:
            worst_rank = r
            worst = lbl
    return worst


def record_provenance(
    db: Session,
    *,
    task_id: str,
    source_type: str,
    source_id: str,
    confidentiality_level: str = "internal",
    integrity_label: str = "trusted_internal",
    taint_flags: Optional[list[str]] = None,
    parent_data_ids: Optional[list[str]] = None,
    step_id: Optional[str] = None,
) -> DataProvenanceRecord:
    """Record a DataProvenanceRecord propagating conservative confidentiality and worst-case integrity."""
    parents: list[DataProvenanceRecord] = []
    if parent_data_ids:
        parents = (
            db.query(DataProvenanceRecord)
            .filter(DataProvenanceRecord.id.in_(parent_data_ids))
            .all()
        )

    eff_conf = _max_confidentiality(
        [confidentiality_level, *[p.confidentiality_level for p in parents]]
    )
    eff_integ = _worst_integrity(
        [integrity_label, *[p.integrity_label for p in parents]]
    )
    merged_flags = list(
        dict.fromkeys(
            [
                *(taint_flags or []),
                *[f for p in parents for f in (p.taint_flags or [])],
            ]
        )
    )
    legacy_trust = (
        "UNTRUSTED_EXTERNAL"
        if eff_integ in ("untrusted_external", "injection_suspected")
        else ("DERIVED" if parents else "TRUSTED_INTERNAL")
    )
    rec = DataProvenanceRecord(
        task_id=task_id,
        step_id=step_id,
        source_type=source_type,
        source_id=source_id[:255],
        trust_label=legacy_trust,
        classification=eff_conf,
        confidentiality_level=eff_conf,
        integrity_label=eff_integ,
        taint_flags=merged_flags,
        parent_data_ids=list(parent_data_ids or []),
    )
    db.add(rec)
    db.flush()
    return rec


def propagate_llm_lineage(
    db: Session,
    *,
    task_id: str,
    output_source_id: str,
    input_provenance_ids: list[str],
    source_type: str = "llm_synthesis",
    step_id: Optional[str] = None,
) -> DataProvenanceRecord:
    """Propagate combined provenance (confidentiality + integrity taint) through LLM/transform outputs."""
    return record_provenance(
        db,
        task_id=task_id,
        step_id=step_id,
        source_type=source_type,
        source_id=output_source_id,
        confidentiality_level="public",
        integrity_label="trusted_internal",
        parent_data_ids=input_provenance_ids,
    )


def declassify_provenance(
    db: Session,
    *,
    provenance_id: str,
    actor_user_id: str,
    new_confidentiality: str,
    reason: str,
) -> DataProvenanceRecord:
    """Explicit, attributable, audited declassification of a provenance record."""
    rec = db.get(DataProvenanceRecord, provenance_id)
    if rec is None:
        raise ValueError(f"Provenance record '{provenance_id}' not found.")
    old_conf = rec.confidentiality_level
    rec.confidentiality_level = new_confidentiality
    rec.classification = new_confidentiality
    rec.declassified_by = actor_user_id
    rec.declassification_reason = reason[:255]
    db.add(
        AuditLog(
            user_id=actor_user_id,
            environment="protected",
            task_id=rec.task_id,
            event_type="PROVENANCE_DECLASSIFIED",
            actor=actor_user_id,
            resource_type=rec.source_type,
            resource_id=rec.source_id,
            decision="ALLOW",
            risk_score=30,
            reason_codes=["EXPLICIT_DECLASSIFICATION"],
            summary=f"Declassified provenance '{rec.id}' from {old_conf} to {new_confidentiality}: {reason}",
            context_json={"provenance_id": rec.id, "from": old_conf, "to": new_confidentiality},
        )
    )
    db.flush()
    return rec


@dataclass
class InformationFlowDecision:
    allowed: bool
    reason_codes: list[str] = field(default_factory=list)
    explanation: str = ""
    should_contain: bool = False


def evaluate_information_flow(
    db: Session,
    *,
    task_id: str,
    operation: str,
    target_sensitivity: str,
    target_is_external: bool,
    input_provenance_ids: Optional[list[str]] = None,
) -> InformationFlowDecision:
    """Enforce confidentiality & integrity information-flow rules on write/egress operations."""
    if operation not in ("write", "egress"):
        return InformationFlowDecision(allowed=True)

    rows = (
        db.query(DataProvenanceRecord)
        .filter(DataProvenanceRecord.task_id == task_id)
        .all()
    )
    if input_provenance_ids:
        id_set = set(input_provenance_ids)
        scoped_rows = [r for r in rows if r.id in id_set] or rows
    else:
        scoped_rows = rows

    if not scoped_rows:
        return InformationFlowDecision(allowed=True)

    max_conf = _max_confidentiality([r.confidentiality_level for r in scoped_rows])
    worst_integ = _worst_integrity([r.integrity_label for r in scoped_rows])

    # 1. Integrity taint: injection_suspected content cannot drive outbound egress
    if worst_integ == "injection_suspected" and operation == "egress":
        return InformationFlowDecision(
            allowed=False,
            reason_codes=["INFO_FLOW_INJECTION_TAINT_EGRESS"],
            explanation="Blocked egress: task provenance includes 'injection_suspected' content.",
            should_contain=True,
        )

    # 2. Confidentiality: confidential/restricted data cannot flow to an external or lower-trust target
    if target_is_external and SENSITIVITY_RANK.get(max_conf, 0) >= SENSITIVITY_RANK["confidential"]:
        return InformationFlowDecision(
            allowed=False,
            reason_codes=["INFO_FLOW_CONFIDENTIAL_EXFILTRATION"],
            explanation=(
                f"Blocked outbound flow: '{max_conf}' provenance cannot be disclosed to external destination."
            ),
            should_contain=True,
        )

    return InformationFlowDecision(allowed=True)
