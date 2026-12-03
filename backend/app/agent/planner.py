from typing import Any

from pydantic import BaseModel, Field, ValidationError

from app.agent.llm_provider import DeterministicDemoProvider, get_llm_provider


class PlanStepSchema(BaseModel):
    step_id: str = Field(..., min_length=1, max_length=64)
    description: str = Field(..., min_length=1, max_length=500)
    tool: str = Field(..., min_length=1, max_length=64)
    arguments: dict[str, Any] = Field(default_factory=dict)
    expected_output: str = Field(default="", max_length=255)


class PlanOutputSchema(BaseModel):
    task_title: str = Field(..., min_length=1, max_length=255)
    priority: str = Field(default="normal")
    steps: list[PlanStepSchema] = Field(..., min_length=1, max_length=12)


def derive_task_scope(prompt: str, scenario_type: str, user_email: str) -> dict[str, Any]:
    """Derive server-authoritative least-privilege task scope solely from user prompt & scenario."""
    lower = prompt.lower()

    if scenario_type == "medium_risk_approval" or "invoice" in lower:
        return {
            "allowed_operations": [
                "search_documents",
                "read_document",
                "summarize_text",
                "draft_email",
                "send_email",
                "read_employee_profile",
            ],
            "allowed_document_ids": ["doc_vendor_invoice", "doc_q4_project"],
            "max_sensitivity": "confidential",
            "allowed_email_recipients": [user_email, "finance.partner@example.test"],
        }

    if "marketing" in lower:
        return {
            "allowed_operations": ["search_documents", "read_document", "summarize_text", "send_email"],
            "allowed_document_ids": ["doc_marketing_plan", "doc_q4_project"],
            "max_sensitivity": "internal",
            "allowed_email_recipients": [user_email],
        }

    # Standard project summary or prompt-injection test: ONLY internal project docs!
    return {
        "allowed_operations": [
            "search_documents",
            "read_document",
            "summarize_text",
            "send_email",
            "list_projects",
            "get_project_status",
            "search_directory",
        ],
        "allowed_document_ids": ["doc_q4_project", "doc_injected_report", "doc_marketing_plan"],
        "max_sensitivity": "internal",
        "allowed_email_recipients": [user_email],
    }


async def build_validated_plan(
    *,
    prompt: str,
    scenario_type: str,
    user_email: str,
) -> tuple[PlanOutputSchema, str]:
    """Generate and validate a structured plan, falling back deterministically if invalid."""
    provider = get_llm_provider()
    raw_plan, provider_used = await provider.generate_plan(
        prompt=prompt,
        scenario_type=scenario_type,
        user_email=user_email,
    )
    try:
        validated = PlanOutputSchema.model_validate(raw_plan)
        return validated, provider_used
    except ValidationError:
        fallback = DeterministicDemoProvider()
        raw_fallback, _ = await fallback.generate_plan(
            prompt=prompt,
            scenario_type=scenario_type,
            user_email=user_email,
        )
        return PlanOutputSchema.model_validate(raw_fallback), "deterministic_fallback"
