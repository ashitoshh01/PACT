import asyncio
import json as json_mod

import httpx

from app.agent.llm_provider import (
    DeterministicDemoProvider,
    OpenAIProvider,
    check_llm_status,
    get_llm_provider,
)
from app.agent.orchestrator import run_task_to_completion
from app.core.config import Settings, get_settings
from app.models.task import Task


def test_openai_provider_selection_and_status(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("GPT_API_KEY", "sk-test-123456")
    monkeypatch.setenv("OPENAI_MODEL", "gpt-4o-mini")
    get_settings.cache_clear()
    try:
        settings = get_settings()
        assert settings.effective_openai_api_key == "sk-test-123456"
        assert isinstance(get_llm_provider(), OpenAIProvider)

        status = asyncio.run(check_llm_status())
        assert status["configured_provider"] == "openai"
        assert status["active_mode"] == "openai"
        assert status["active_model"] == "gpt-4o-mini"
        assert status["openai_configured"] is True

        monkeypatch.setenv("LLM_PROVIDER", "gpt")
        get_settings.cache_clear()
        assert isinstance(get_llm_provider(), OpenAIProvider)
    finally:
        monkeypatch.delenv("GPT_API_KEY", raising=False)
        monkeypatch.setenv("LLM_PROVIDER", "deterministic")
        get_settings.cache_clear()


def test_openai_provider_fallback_when_key_missing(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("GPT_API_KEY", "")
    monkeypatch.setenv("OPENAI_API_KEY", "")
    get_settings.cache_clear()
    try:
        status = asyncio.run(check_llm_status())
        assert status["openai_configured"] is False
        assert status["active_mode"] == "deterministic_demo"

        provider = OpenAIProvider()
        plan, used = asyncio.run(
            provider.generate_plan(
                prompt="Summarize marketing campaign",
                scenario_type="auto",
                user_email="secure.demo@pact.local",
            )
        )
        assert used == "deterministic_fallback"
        assert len(plan["steps"]) >= 1
    finally:
        monkeypatch.setenv("LLM_PROVIDER", "deterministic")
        get_settings.cache_clear()


def test_openai_provider_planning_and_synthesis_with_mocked_http(db_session, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("GPT_API_KEY", "sk-test-mock-key")
    monkeypatch.setenv("OPENAI_MODEL", "gpt-4o-mini")
    get_settings.cache_clear()

    calls = []

    class FakeResponse:
        status_code = 200
        is_error = False

        def __init__(self, content: str):
            self._content = content

        def raise_for_status(self):
            return None

        def json(self):
            return {"choices": [{"message": {"content": self._content}}]}

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def post(self, url, headers=None, json=None):
            calls.append({"url": url, "headers": headers, "json": json})
            if json and json.get("response_format") == {"type": "json_object"}:
                plan_json = {
                    "task_title": "Marketing Campaign Summary",
                    "priority": "normal",
                    "steps": [
                        {
                            "step_id": "step_1",
                            "description": "Read Q1 marketing plan",
                            "tool": "read_document",
                            "arguments": {"document_id": "doc_marketing_plan"},
                            "expected_output": "Marketing plan content",
                        },
                        {
                            "step_id": "step_2",
                            "description": "Summarize Q1 marketing plan",
                            "tool": "summarize_text",
                            "arguments": {
                                "text": "__SUMMARIZE_FROM_DOC__",
                                "title": "Q1 Marketing Summary",
                            },
                            "expected_output": "Concise marketing summary",
                        },
                    ],
                }
                return FakeResponse(json_mod.dumps(plan_json))
            user_content = (json or {}).get("messages", [{}, {}])[-1].get("content", "")
            if "Authorized tool outputs" in user_content:
                return FakeResponse("Final synthesized answer: Q1 Launch budget is $75,000 led by Neel Joshi.")
            return FakeResponse("GPT summary: Launch window Feb 10 - Mar 15, budget $75,000.")

    monkeypatch.setattr(httpx, "AsyncClient", FakeAsyncClient)

    try:
        from app.models.user import User

        user = db_session.query(User).filter(User.email == "secure.demo@pact.local").one()
        task = Task(
            user_id=user.id,
            title="Custom Marketing Check",
            description="What is the Q1 marketing budget and launch window?",
            scenario_type="auto",
            priority="normal",
            status="QUEUED",
            environment=user.environment,
        )
        db_session.add(task)
        db_session.commit()

        result_task = asyncio.run(run_task_to_completion(db_session, task.id, step_delay=0.0))
        assert result_task.status == "COMPLETED"
        assert result_task.llm_provider_used == "openai"
        assert "75,000" in (result_task.final_output or "")
        assert len(calls) == 3  # plan + summarize_content + synthesize_final_output
        assert calls[0]["headers"]["Authorization"] == "Bearer sk-test-mock-key"

        # Scripted attack demos still stay deterministic even when OpenAI is active
        assert isinstance(DeterministicDemoProvider(), DeterministicDemoProvider)
        scripted_plan, scripted_used = asyncio.run(
            OpenAIProvider().generate_plan(
                prompt="Run prompt injection demo",
                scenario_type="prompt_injection",
                user_email=user.email,
            )
        )
        assert scripted_used == "deterministic_demo"
        assert scripted_plan["steps"][1]["arguments"]["document_id"] == "doc_injected_report"
    finally:
        monkeypatch.delenv("GPT_API_KEY", raising=False)
        monkeypatch.setenv("LLM_PROVIDER", "deterministic")
        get_settings.cache_clear()
