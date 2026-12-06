import asyncio

from app.agent.orchestrator import run_task_to_completion
from app.connectors.google import docs_adapter, gmail_adapter
from app.connectors.google.oauth_client import LOGIN_SCOPES, WORKSPACE_SCOPES, upsert_oauth_connection
from app.core import database as db_mod


def _ensure_bootstrap_admin_token() -> str:
    from app.core.security import create_access_token, hash_password
    from app.models.user import User

    with db_mod.SessionLocal() as db:
        admin = db.query(User).filter(User.email == "bootstrap.admin@company.com").first()
        if admin is None:
            admin = User(
                email="bootstrap.admin@company.com",
                password_hash=hash_password("AdminPass!2026"),
                display_name="Bootstrap Security Admin",
                role="security_admin",
                role_confirmed=True,
                auth_provider="local",
                environment="protected",
            )
            db.add(admin)
            db.commit()
            db.refresh(admin)
        return create_access_token(admin)


def _register(client, *, email: str, password: str, name: str, role: str) -> tuple[str, dict]:
    resp = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": password, "display_name": name},
    )
    assert resp.status_code == 201, resp.text
    data = resp.json()
    user_data = data["user"]
    if role == "developer":
        return data["access_token"], user_data

    admin_tok = _ensure_bootstrap_admin_token()
    promo = client.patch(
        f"/api/v1/auth/users/{user_data['id']}/role",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={"role": role},
    )
    assert promo.status_code == 200, promo.text
    login_resp = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert login_resp.status_code == 200, login_resp.text
    login_data = login_resp.json()
    return login_data["access_token"], login_data["user"]


def test_conversation_retry_skips_blocked_dep_and_returns_fetch_summary_and_followup_doc(client, monkeypatch):
    tok, mgr = _register(
        client,
        email="ashu@company.com",
        password="StrongPassword!2026",
        name="Ashutosh",
        role="manager",
    )

    # Start with login-only OAuth scopes (like the user's screenshot) -> gmail.search_messages is BLOCKED
    with db_mod.SessionLocal() as db:
        upsert_oauth_connection(
            db,
            user_id=mgr["id"],
            provider_email="ashu@gmail.com",
            access_token="login-only-token",
            refresh_token="refresh-tok",
            expires_in=3600,
            scopes=LOGIN_SCOPES,
        )
        db.commit()

    conv = client.post("/api/v1/conversations", headers={"Authorization": f"Bearer {tok}"}, json={}).json()

    # Turn 1: User asks to check important emails -> Step 1 BLOCKED, Step 2 MUST BE SKIPPED (no {{step_1.output.messages}})
    msg1 = client.post(
        f"/api/v1/conversations/{conv['id']}/messages",
        headers={"Authorization": f"Bearer {tok}"},
        json={"content": "hey what are my important emails please check for me", "auto_run": False},
    ).json()

    with db_mod.SessionLocal() as db:
        asyncio.run(run_task_to_completion(db, msg1["task_id"], step_delay=0.0, force_deterministic=True))

    detail1 = client.get(f"/api/v1/conversations/{conv['id']}", headers={"Authorization": f"Bearer {tok}"}).json()
    assistant1 = detail1["messages"][1]
    assert "{{step_1.output.messages}}" not in assistant1["content"]
    step_statuses = {s["step_key"]: s["status"] for s in assistant1["task"]["steps"]}
    assert step_statuses["step_1"] == "BLOCKED"
    assert step_statuses["step_2"] == "SKIPPED"
    assert any(a["kind"] == "retry" for a in assistant1["artifacts_json"].get("suggested_actions", []))

    # User reconnects Google with full WORKSPACE_SCOPES
    with db_mod.SessionLocal() as db:
        upsert_oauth_connection(
            db,
            user_id=mgr["id"],
            provider_email="ashu@gmail.com",
            access_token="full-workspace-token",
            refresh_token="refresh-tok",
            expires_in=3600,
            scopes=WORKSPACE_SCOPES,
        )
        db.commit()

    seen_queries = []

    async def mock_search_messages(access_token, *, query, max_results=10):
        seen_queries.append((query, max_results))
        return {
            "query": query,
            "count": 2,
            "messages": [
                {
                    "id": "m1",
                    "thread_id": "t1",
                    "from": "Railway <hello@notify.railway.app>",
                    "to": "ashu@gmail.com",
                    "subject": "Deployment crashed for PACT",
                    "date": "2026-12-05",
                    "snippet": "Build failed in humble-kindness",
                    "body": "Deployment crashed for PACT in humble-kindness.",
                },
                {
                    "id": "m2",
                    "thread_id": "t2",
                    "from": "Google <no-reply@accounts.google.com>",
                    "to": "ashu@gmail.com",
                    "subject": "Security alert",
                    "date": "2026-12-05",
                    "snippet": "New sign-in detected",
                    "body": "Security alert for your account.",
                },
            ],
        }

    created_docs = []

    async def mock_create_doc(access_token, *, title, content=""):
        created_docs.append({"title": title, "content": content})
        return {
            "document_id": "gdoc_emails_1",
            "title": title,
            "web_view_link": "https://docs.google.com/document/d/gdoc_emails_1/edit",
        }

    monkeypatch.setattr(gmail_adapter, "search_messages_async", mock_search_messages)
    monkeypatch.setattr(docs_adapter, "create_doc_async", mock_create_doc)

    # Turn 2: User says "please retry again" in the SAME chat -> re-plans Turn 1's Gmail check!
    msg2 = client.post(
        f"/api/v1/conversations/{conv['id']}/messages",
        headers={"Authorization": f"Bearer {tok}"},
        json={"content": "please retry again", "auto_run": False},
    ).json()

    with db_mod.SessionLocal() as db:
        asyncio.run(run_task_to_completion(db, msg2["task_id"], step_delay=0.0, force_deterministic=True))

    detail2 = client.get(f"/api/v1/conversations/{conv['id']}", headers={"Authorization": f"Bearer {tok}"}).json()
    assistant2 = detail2["messages"][3]
    assert assistant2["task"]["status"] == "COMPLETED"
    assert len(seen_queries) == 1
    assert seen_queries[0] == ("in:inbox", 10)

    fetch_summary = assistant2["artifacts_json"].get("fetch_summary")
    assert fetch_summary is not None
    assert fetch_summary["count"] == 2
    assert "Records are fetched" in fetch_summary["headline"]
    assert fetch_summary["records"][0]["title"] == "Deployment crashed for PACT"

    suggested_labels = [s["label"] for s in assistant2["artifacts_json"].get("suggested_actions", [])]
    assert "Make a Google Doc of it" in suggested_labels
    assert "Find more important emails" in suggested_labels

    # Turn 3: User clicks / sends "Make a Google Doc of these fetched emails" in the SAME chat
    msg3 = client.post(
        f"/api/v1/conversations/{conv['id']}/messages",
        headers={"Authorization": f"Bearer {tok}"},
        json={"content": "Make a Google Doc of these fetched emails", "auto_run": False},
    ).json()

    with db_mod.SessionLocal() as db:
        asyncio.run(run_task_to_completion(db, msg3["task_id"], step_delay=0.0, force_deterministic=True))

    detail3 = client.get(f"/api/v1/conversations/{conv['id']}", headers={"Authorization": f"Bearer {tok}"}).json()
    assistant3 = detail3["messages"][5]
    assert assistant3["task"]["status"] == "COMPLETED", (
        f"content={assistant3['content']!r}, steps={[(s['step_key'], s['tool_name'], s['status'], s['result_summary']) for s in assistant3['task']['steps']]}"
    )
    assert len(created_docs) == 1
    assert "Deployment crashed for PACT" in created_docs[0]["content"]
    assert assistant3["artifacts_json"]["items"][0]["url"] == "https://docs.google.com/document/d/gdoc_emails_1/edit"

    # Turn 4: User asks "Find more important emails in my inbox"
    msg4 = client.post(
        f"/api/v1/conversations/{conv['id']}/messages",
        headers={"Authorization": f"Bearer {tok}"},
        json={"content": "Find more important emails in my inbox", "auto_run": False},
    ).json()

    with db_mod.SessionLocal() as db:
        asyncio.run(run_task_to_completion(db, msg4["task_id"], step_delay=0.0, force_deterministic=True))

    assert len(seen_queries) == 2
    assert seen_queries[1][1] == 20
    assert "is:important" in seen_queries[1][0]
