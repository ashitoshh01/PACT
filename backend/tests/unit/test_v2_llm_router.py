import asyncio
import json

from app.agent.llm_provider import FallbackLLMRouter, check_llm_status
from app.core.config import get_settings
from app.security.rbac import get_role_profile


def test_fallback_llm_router_ollama_to_gemini_failover(monkeypatch):
    monkeypatch.setenv("PRIMARY_LLM_PROVIDER", "ollama")
    monkeypatch.setenv("FALLBACK_LLM_PROVIDER", "gemini")
    monkeypatch.setenv("LLM_PROVIDER", "")
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")
    monkeypatch.setenv("OPENAI_API_KEY", "")
    get_settings.cache_clear()

    async def failing_ollama(self, *, system_prompt, user_prompt):
        raise RuntimeError("Ollama connection refused")

    async def working_gemini(self, *, system_prompt, user_prompt):
        return json.dumps(
            {
                "task_title": "Company X Email Summary",
                "priority": "normal",
                "steps": [
                    {
                        "step_id": "step_1",
                        "description": "Search Gmail from @companyx.com",
                        "tool": "gmail.search_messages",
                        "arguments": {"query": "from:@companyx.com", "max_results": 10},
                        "input_bindings": {},
                        "expected_output": "Emails",
                    }
                ],
            }
        )

    from app.agent import llm_provider

    monkeypatch.setattr(llm_provider.OllamaProvider, "generate_json", failing_ollama)
    monkeypatch.setattr(llm_provider.GeminiProvider, "generate_json", working_gemini)

    try:
        router = FallbackLLMRouter()
        plan, used = asyncio.run(
            router.generate_plan(
                prompt="Get all emails from @companyx.com",
                user_email="alice@company.com",
                role_profile=get_role_profile(None, "manager"),
                accessible_resources=[],
            )
        )
        assert used == "gemini"
        assert plan["steps"][0]["tool"] == "gmail.search_messages"

        status = asyncio.run(check_llm_status())
        assert status["gemini_configured"] is True
        assert status["configured_provider"] == "ollama"
        assert status["fallback_provider"] == "gemini"
    finally:
        monkeypatch.setenv("PRIMARY_LLM_PROVIDER", "deterministic")
        monkeypatch.setenv("LLM_PROVIDER", "deterministic")
        monkeypatch.setenv("GEMINI_API_KEY", "")
        get_settings.cache_clear()


def test_deterministic_intent_planner_uses_zero_hardcoded_demo_data():
    router = FallbackLLMRouter()
    plan, used = asyncio.run(
        router.generate_plan(
            prompt="Retrieve emails from @acme.org, summarize into a Google Sheet, and send to me",
            user_email="manager@company.com",
            role_profile=get_role_profile(None, "manager"),
            accessible_resources=[],
            force_deterministic=True,
        )
    )
    assert used == "deterministic_intent"
    tools = [s["tool"] for s in plan["steps"]]
    assert tools == [
        "gmail.search_messages",
        "transform.extract_rows",
        "sheets.create_spreadsheet",
        "gmail.send_message",
    ]
    assert plan["steps"][0]["arguments"]["query"] == "from:@acme.org"
    assert plan["steps"][3]["arguments"]["to"] == "manager@company.com"
