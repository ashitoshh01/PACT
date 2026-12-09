from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import json
import logging
import re
from typing import Any, Literal, Mapping, Optional, Sequence

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.agent.llm_provider import FallbackLLMRouter
from app.core.config import get_settings
from app.models.knowledge import KBDocument, KBMetadataField

logger = logging.getLogger(__name__)
MetadataFieldType = Literal["string", "number", "time"]

_OPERATOR_ALIASES: Mapping[MetadataFieldType, Mapping[str, str]] = {
    "number": {
        "=": "=", "==": "=", "is": "=",
        "≠": "≠", "!=": "≠", "is not": "≠",
        ">": ">", "<": "<",
        "≥": "≥", ">=": "≥",
        "≤": "≤", "<=": "≤",
        "empty": "empty", "not empty": "not empty",
    },
    "string": {
        "contains": "contains", "not contains": "not contains",
        "start with": "start with", "end with": "end with",
        "is": "is", "=": "is", "==": "is",
        "is not": "is not", "≠": "is not", "!=": "is not",
        "empty": "empty", "not empty": "not empty",
        "in": "in", "not in": "not in",
    },
    "time": {
        "is": "is", "=": "is", "==": "is",
        "before": "before", "<": "before", "≤": "before", "<=": "before",
        "after": "after", ">": "after", "≥": "after", ">=": "after",
        "empty": "empty", "not empty": "not empty",
    },
}


class MetadataCondition(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    comparison_operator: str = Field(..., min_length=1, max_length=32)
    value: Any = None


class MetadataFilteringCondition(BaseModel):
    logical_operator: Literal["and", "or"] = "and"
    conditions: list[MetadataCondition] = Field(default_factory=list)


@dataclass(frozen=True)
class MetadataFilterPlan:
    document_ids_by_kb: dict[str, list[str]] | None
    condition: MetadataFilteringCondition | None
    mode: str
    applied: bool


def intersect_metadata_fields(db: Session, kb_ids: Sequence[str]) -> dict[str, MetadataFieldType]:
    """Keep fields declared across selected KBs with matching name & type (KnowledgeFS intersection)."""
    if not kb_ids:
        return {}
    per_kb: list[dict[str, MetadataFieldType]] = []
    for kb_id in kb_ids:
        rows = db.query(KBMetadataField).filter(KBMetadataField.kb_id == kb_id).all()
        per_kb.append(
            {
                r.name: r.type  # type: ignore[misc]
                for r in rows
                if r.type in ("string", "number", "time")
            }
        )
    if not per_kb:
        return {}
    first, *rest = per_kb
    out: dict[str, MetadataFieldType] = {}
    for fname, ftype in first.items():
        if all(other.get(fname) == ftype for other in rest):
            out[fname] = ftype
    return out


def _coerce_value(field_type: MetadataFieldType, operator: str, value: Any) -> Any:
    if operator in ("empty", "not empty"):
        return None
    if value is None or isinstance(value, bool):
        return None
    if operator in ("in", "not in"):
        if isinstance(value, (list, tuple)):
            return [str(v).strip() for v in value if str(v).strip()]
        return [p.strip() for p in str(value).split(",") if p.strip()]
    if field_type == "number":
        try:
            num = float(str(value).replace(",", "").strip())
            return int(num) if num.is_integer() else num
        except (TypeError, ValueError):
            return None
    if field_type == "time":
        return str(value).strip()
    return str(value).strip()


def to_custom_metadata_conditions(
    raw_items: Sequence[Mapping[str, Any]],
    *,
    allowed_fields: Mapping[str, MetadataFieldType],
) -> list[MetadataCondition]:
    """KnowledgeFS strict allowlist validator: reject unknown field names and disallowed operators."""
    validated: list[MetadataCondition] = []
    for item in raw_items or []:
        name = str(
            item.get("name")
            or item.get("metadata_name")
            or item.get("metadata_field_name")
            or ""
        ).strip()
        if not name or name not in allowed_fields:
            continue
        ftype = allowed_fields[name]
        raw_op = str(
            item.get("comparison_operator")
            or item.get("condition")
            or ""
        ).strip().lower()
        norm_op = _OPERATOR_ALIASES[ftype].get(raw_op)
        if not norm_op:
            continue
        raw_val = item.get("value") if "value" in item else item.get("metadata_field_value")
        coerced = _coerce_value(ftype, norm_op, raw_val)
        if norm_op not in ("empty", "not empty") and (coerced is None or coerced == ""):
            continue
        validated.append(MetadataCondition(name=name, comparison_operator=norm_op, value=coerced))
    return validated


def _parse_time_val(val: Any) -> Optional[datetime]:
    if val is None:
        return None
    s = str(val).strip()
    if not s:
        return None
    if re.fullmatch(r"\d{10}(\.\d+)?", s):
        return datetime.fromtimestamp(float(s))
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        m = re.search(r"(\d{4}-\d{2}-\d{2})", s)
        if m:
            try:
                return datetime.fromisoformat(m.group(1))
            except ValueError:
                return None
    return None


def _eval_single_condition(meta: dict[str, Any], cond: MetadataCondition, ftype: MetadataFieldType) -> bool:
    raw = meta.get(cond.name)
    op = cond.comparison_operator
    if op == "empty":
        return raw is None or str(raw).strip() == ""
    if op == "not empty":
        return raw is not None and str(raw).strip() != ""
    if raw is None:
        return False

    if ftype == "number":
        try:
            left = float(str(raw).replace(",", "").strip())
            right = float(cond.value)
        except (TypeError, ValueError):
            return False
        if op == "=":
            return left == right
        if op == "≠":
            return left != right
        if op == ">":
            return left > right
        if op == "<":
            return left < right
        if op == "≥":
            return left >= right
        if op == "≤":
            return left <= right
        return False

    if ftype == "time":
        left_dt = _parse_time_val(raw)
        right_dt = _parse_time_val(cond.value)
        if left_dt is None or right_dt is None:
            return False
        if op == "is":
            return left_dt.date() == right_dt.date()
        if op == "before":
            return left_dt < right_dt
        if op == "after":
            return left_dt > right_dt
        return False

    # string
    left_s = str(raw).strip().lower()
    if op in ("in", "not in"):
        targets = [str(v).strip().lower() for v in (cond.value if isinstance(cond.value, list) else [cond.value])]
        hit = left_s in targets
        return hit if op == "in" else not hit

    right_s = str(cond.value or "").strip().lower()
    if op == "is":
        return left_s == right_s
    if op == "is not":
        return left_s != right_s
    if op == "contains":
        return right_s in left_s
    if op == "not contains":
        return right_s not in left_s
    if op == "start with":
        return left_s.startswith(right_s)
    if op == "end with":
        return left_s.endswith(right_s)
    return False


def _deterministic_extract_conditions(
    query: str, allowed_fields: Mapping[str, MetadataFieldType]
) -> list[dict[str, Any]]:
    """Fallback metadata filter extractor matching well-known workspace fields safely."""
    q_lower = (query or "").lower()
    extracted: list[dict[str, Any]] = []
    if "department" in allowed_fields:
        for dept in ("Engineering", "Finance", "Security", "HR", "Operations", "Marketing", "Sales", "Support"):
            if dept.lower() in q_lower:
                extracted.append({"name": "department", "comparison_operator": "is", "value": dept})
                break
    if "quarter" in allowed_fields:
        qm = re.search(r"(20\d{2}-Q[1-4])", query or "", re.IGNORECASE)
        if qm:
            extracted.append({"name": "quarter", "comparison_operator": "is", "value": qm.group(1).upper()})
    if "status" in allowed_fields:
        for st in ("active", "pending_renewal", "draft", "expired"):
            if st.replace("_", " ") in q_lower or st in q_lower:
                extracted.append({"name": "status", "comparison_operator": "is", "value": st})
                break
    return extracted


class MetadataFilterPlanner:
    """Dify + KnowledgeFS metadata filter planner enforcing strict field & operator allowlists."""

    @classmethod
    async def plan_async(
        cls,
        db: Session,
        *,
        kb_ids: Sequence[str],
        query: str,
        mode: str = "disabled",
        manual_conditions: Optional[MetadataFilteringCondition] = None,
    ) -> MetadataFilterPlan:
        if mode == "disabled" or not kb_ids:
            return MetadataFilterPlan(None, None, mode, False)

        allowed_fields = intersect_metadata_fields(db, kb_ids)
        if not allowed_fields:
            return MetadataFilterPlan(None, None, mode, False)

        validated_conditions: list[MetadataCondition] = []
        logical_op: Literal["and", "or"] = "and"

        if mode == "manual":
            if not manual_conditions or not manual_conditions.conditions:
                return MetadataFilterPlan(None, None, mode, False)
            logical_op = manual_conditions.logical_operator
            raw_list = [c.model_dump() for c in manual_conditions.conditions]
            validated_conditions = to_custom_metadata_conditions(raw_list, allowed_fields=allowed_fields)
        elif mode == "automatic":
            raw_items: list[dict[str, Any]] = []
            settings = get_settings()
            if settings.effective_primary_llm != "deterministic":
                router = FallbackLLMRouter()
                fields_desc = json.dumps(allowed_fields)
                sys_prompt = (
                    "Extract metadata filter conditions from the user query strictly using ONLY the provided field catalog.\n"
                    f"Allowed fields and types: {fields_desc}\n"
                    'Return JSON: {"logical_operator": "and", "metadata_map": [{"name": "...", "comparison_operator": "...", "value": ...}]}.\n'
                    "If no explicit metadata constraint is present in the query, return an empty metadata_map list."
                )
                for prov in router._ordered_providers():
                    try:
                        raw_json = await prov.generate_json(system_prompt=sys_prompt, user_prompt=query)
                        parsed = json.loads(raw_json)
                        if isinstance(parsed, dict) and isinstance(parsed.get("metadata_map"), list):
                            raw_items = [x for x in parsed["metadata_map"] if isinstance(x, dict)]
                            if parsed.get("logical_operator") in ("and", "or"):
                                logical_op = parsed["logical_operator"]
                            break
                    except Exception as exc:
                        logger.warning("Automatic metadata filter extraction failed on '%s' (%s)", prov.provider_name, exc)
            if not raw_items:
                raw_items = _deterministic_extract_conditions(query, allowed_fields)
            validated_conditions = to_custom_metadata_conditions(raw_items, allowed_fields=allowed_fields)
        else:
            raise ValueError(f"Unsupported metadata_filtering_mode: {mode}")

        if not validated_conditions:
            return MetadataFilterPlan(None, None, mode, False)

        cond_obj = MetadataFilteringCondition(logical_operator=logical_op, conditions=validated_conditions)
        docs = (
            db.query(KBDocument)
            .filter(
                KBDocument.kb_id.in_(list(kb_ids)),
                KBDocument.enabled.is_(True),
                KBDocument.archived.is_(False),
                KBDocument.indexing_status == "completed",
            )
            .all()
        )
        matched_by_kb: dict[str, list[str]] = {kb_id: [] for kb_id in kb_ids}
        for doc in docs:
            meta = dict(doc.doc_metadata_json or {})
            outcomes = [
                _eval_single_condition(meta, c, allowed_fields[c.name])
                for c in validated_conditions
            ]
            passed = all(outcomes) if logical_op == "and" else any(outcomes)
            if passed:
                matched_by_kb.setdefault(doc.kb_id, []).append(doc.id)

        return MetadataFilterPlan(matched_by_kb, cond_obj, mode, True)
