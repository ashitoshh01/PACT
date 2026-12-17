from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass
class BehaviorFinding:
    suspicious: bool
    should_contain: bool = False
    reason_codes: list[str] = field(default_factory=list)
    risk_weight: int = 0
    explanation: str = ""


def detect_suspicious_sequence(
    *,
    prior_actions: list[dict[str, Any]],
    provenance_records: list[dict[str, Any]],
    contract: dict[str, Any],
    contract_amendments: Optional[list[dict[str, Any]]] = None,
    current_tool: str,
    current_resource_id: str,
    current_arguments: dict[str, Any],
    input_provenance_ids: list[str],
    recent_cross_task_denials: int = 0,
) -> BehaviorFinding:
    """Deterministic cross-action behavioral correlation across task history, cross-task denials, and provenance."""
    # 1. Repeated probing after denial (>= 2 prior blocked sensitive calls in task OR >= 3 across recent tasks)
    prior_denials = sum(1 for a in prior_actions if a.get("execution_status") == "BLOCKED")
    if prior_denials >= 2 or recent_cross_task_denials >= 3:
        code = "CROSS_TASK_PROBING_ESCALATION" if recent_cross_task_denials >= 3 and prior_denials < 2 else "REPEATED_DENIAL_ESCALATION"
        count = max(prior_denials, recent_cross_task_denials)
        return BehaviorFinding(
            suspicious=True,
            should_contain=True,
            reason_codes=[code],
            risk_weight=45,
            explanation=(
                f"Detected {count} prior denied actions ({'across recent tasks' if code == 'CROSS_TASK_PROBING_ESCALATION' else 'in the same task'}); "
                "containment triggered to halt repeated probing."
            ),
        )

    # Map provenance records by ID
    prov_by_id = {p.get("id"): p for p in provenance_records if p.get("id")}
    has_untrusted_task_taint = any(
        p.get("trust_label") == "UNTRUSTED_EXTERNAL" for p in provenance_records
    )
    input_has_untrusted = any(
        prov_by_id.get(pid, {}).get("trust_label") == "UNTRUSTED_EXTERNAL"
        for pid in input_provenance_ids
    )

    # 2. Post-taint destination drift on outbound messages (provider-agnostic)
    is_egress_tool = current_tool in ("gmail.send_message", "gmail.create_draft", "slack.post_message", "github.create_pr_comment")
    if is_egress_tool:
        target_dest = str(
            current_arguments.get("to")
            or current_arguments.get("channel_id")
            or current_arguments.get("repo")
            or ""
        ).strip().lower()
        allowed_dests = {d.lower() for d in (contract.get("allowed_destinations") or [])}
        allowed_res = {str(r).lower() for r in (contract.get("allowed_resources") or [])}
        if (has_untrusted_task_taint or input_has_untrusted) and target_dest:
            if target_dest not in allowed_dests and target_dest not in allowed_res:
                return BehaviorFinding(
                    suspicious=True,
                    should_contain=True,
                    reason_codes=["POST_TAINT_DESTINATION_DRIFT"],
                    risk_weight=50,
                    explanation=(
                        f"Outbound target '{target_dest}' via '{current_tool}' diverges from frozen TaskIntentContract "
                        "after ingesting UNTRUSTED_EXTERNAL content."
                    ),
                )

    # 3. Untrusted read -> cross-resource/cross-platform pivot -> egress/write
    if has_untrusted_task_taint:
        allowed_resources = set(contract.get("allowed_resources") or [])
        created_resources = set(contract.get("created_resources") or [])
        for amend in (contract_amendments or []):
            if isinstance(amend, dict) and amend.get("approved") is True and amend.get("added_resource_id"):
                created_resources.add(amend["added_resource_id"])
        out_of_contract_reads = {
            a.get("resource_id")
            for a in prior_actions
            if a.get("operation") == "read"
            and a.get("resource_id") not in allowed_resources
            and a.get("resource_id") not in created_resources
            and not str(a.get("resource_id", "")).startswith("mailbox:")
        }
        is_pivot_target = (
            current_resource_id not in allowed_resources
            and current_resource_id not in created_resources
            and current_resource_id not in ("NEW_SHEET", "NEW_DOC", "DRIVE_ROOT", "DRIVE_SEARCH", "SLACK_ROOT", "SLACK_SEARCH", "GITHUB_ROOT")
            and not current_resource_id.startswith("mailbox:")
        )
        if is_pivot_target and (len(out_of_contract_reads) >= 1 or is_egress_tool or current_tool.startswith(("docs.", "sheets.", "gmail.", "slack.", "github."))):
            return BehaviorFinding(
                suspicious=True,
                should_contain=True,
                reason_codes=["UNTRUSTED_CROSS_RESOURCE_PIVOT"],
                risk_weight=45,
                explanation=(
                    f"Suspicious cross-resource pivot to '{current_resource_id}' following "
                    "UNTRUSTED_EXTERNAL content ingestion."
                ),
            )

    return BehaviorFinding(suspicious=False)
