import asyncio
import urllib.parse

from app.agent.orchestrator import run_task_to_completion
from app.connectors.google import oauth_client, sheets_adapter
from app.connectors.google.oauth_client import WORKSPACE_SCOPES, sign_oauth_state, upsert_oauth_connection
from app.core import database as db_mod
from app.core.security import create_access_token, hash_password
from app.models.rebac import ResourceRegistry
from app.models.security import AuditLog, SecurityDecision
from app.models.task import Task, TaskStep
from app.models.user import User
from app.services.task_service import create_task


def _register_public(client, *, email: str, password: str = "StrongPassword!2026", name: str = "User") -> tuple[str, dict]:
    resp = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": password, "display_name": name},
    )
    assert resp.status_code == 201, resp.text
    data = resp.json()
    return data["access_token"], data["user"]


def _create_admin_token() -> str:
    with db_mod.SessionLocal() as db:
        admin = db.query(User).filter(User.email == "secadmin@company.com").first()
        if admin is None:
            admin = User(
                email="secadmin@company.com",
                password_hash=hash_password("AdminPass!2026"),
                display_name="Sec Admin",
                role="security_admin",
                role_confirmed=True,
                auth_provider="local",
                environment="protected",
            )
            db.add(admin)
            db.commit()
            db.refresh(admin)
        return create_access_token(admin)


def test_auth_prevents_privileged_self_assignment_and_allows_admin_promotion(client, monkeypatch):
    # 1. Default registration creates developer
    dev_tok, dev_user = _register_public(client, email="pub1@company.com", name="Public Dev")
    assert dev_user["role"] == "developer"

    # Explicit developer registration also works
    resp_dev = client.post(
        "/api/v1/auth/register",
        json={"email": "pub2@company.com", "password": "StrongPassword!2026", "display_name": "Dev Two", "role": "developer"},
    )
    assert resp_dev.status_code == 201
    assert resp_dev.json()["user"]["role"] == "developer"

    # 2. Public registration with privileged roles is rejected (403)
    for priv_role in ("manager", "finance_analyst", "hr_manager", "security_admin"):
        bad_reg = client.post(
            "/api/v1/auth/register",
            json={
                "email": f"evil_{priv_role}@company.com",
                "password": "StrongPassword!2026",
                "display_name": "Attacker",
                "role": priv_role,
            },
        )
        assert bad_reg.status_code == 403

    # 3. Onboarding role endpoint rejects privileged self-promotion and writes audit log
    for priv_role in ("manager", "hr_manager", "security_admin"):
        onb = client.post(
            "/api/v1/auth/onboarding/role",
            headers={"Authorization": f"Bearer {dev_tok}"},
            json={"role": priv_role},
        )
        assert onb.status_code == 403

    me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {dev_tok}"}).json()
    assert me["role"] == "developer"

    # Onboarding confirming developer succeeds
    onb_dev = client.post(
        "/api/v1/auth/onboarding/role",
        headers={"Authorization": f"Bearer {dev_tok}"},
        json={"role": "developer"},
    )
    assert onb_dev.status_code == 200
    assert onb_dev.json()["user"]["role"] == "developer"

    # 4. Google OAuth login & callback prevent privileged role self-assignment
    from app.core.config import get_settings

    monkeypatch.setenv("GOOGLE_CLIENT_ID", "test-client-id")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "test-client-secret")
    get_settings.cache_clear()
    try:
        g_bad = client.get("/api/v1/auth/google/login?role=security_admin&mode=json")
        assert g_bad.status_code == 403

        g_ok = client.get("/api/v1/auth/google/login?mode=json")
        assert g_ok.status_code == 200

        async def mock_exchange(*, code, redirect_uri):
            return {"access_token": "google-tok"}

        async def mock_userinfo(access_token):
            return {
                "sub": "google_sub_123",
                "email": "oauth.user@company.com",
                "email_verified": True,
                "name": "OAuth User",
            }

        from app.api import auth as auth_api

        monkeypatch.setattr(auth_api, "exchange_code_for_tokens", mock_exchange)
        monkeypatch.setattr(auth_api, "fetch_google_userinfo", mock_userinfo)

        # Even if a signed state carries role=security_admin, callback MUST force developer
        forged_state = sign_oauth_state({"flow": "login", "role": "security_admin"})
        cb = client.get(
            f"/api/v1/auth/google/callback?code=abc&state={urllib.parse.quote(forged_state)}",
            follow_redirects=False,
        )
        assert cb.status_code == 302
        with db_mod.SessionLocal() as db:
            oauth_user = db.query(User).filter(User.email == "oauth.user@company.com").one()
            assert oauth_user.role == "developer"
            assert oauth_user.role_confirmed is True

        # Cross-flow state (connect_workspace) is rejected
        wrong_flow_state = sign_oauth_state({"flow": "connect_workspace", "user_id": dev_user["id"]})
        cb_bad = client.get(
            f"/api/v1/auth/google/callback?code=abc&state={urllib.parse.quote(wrong_flow_state)}",
            follow_redirects=False,
        )
        assert cb_bad.status_code == 302
        assert "oauth_error=" in cb_bad.headers["location"]
    finally:
        monkeypatch.delenv("GOOGLE_CLIENT_ID", raising=False)
        monkeypatch.delenv("GOOGLE_CLIENT_SECRET", raising=False)
        get_settings.cache_clear()

    # 5. Non-admin cannot promote roles; authorized security_admin CAN promote roles
    non_admin_promo = client.patch(
        f"/api/v1/auth/users/{dev_user['id']}/role",
        headers={"Authorization": f"Bearer {dev_tok}"},
        json={"role": "security_admin"},
    )
    assert non_admin_promo.status_code == 403

    admin_tok = _create_admin_token()
    admin_promo = client.patch(
        f"/api/v1/auth/users/{dev_user['id']}/role",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={"role": "manager"},
    )
    assert admin_promo.status_code == 200
    assert admin_promo.json()["role"] == "manager"

    # Manager still cannot promote anyone
    mgr_login = client.post(
        "/api/v1/auth/login",
        json={"email": "pub1@company.com", "password": "StrongPassword!2026"},
    ).json()
    mgr_tok = mgr_login["access_token"]
    mgr_promo = client.patch(
        f"/api/v1/auth/users/{dev_user['id']}/role",
        headers={"Authorization": f"Bearer {mgr_tok}"},
        json={"role": "security_admin"},
    )
    assert mgr_promo.status_code == 403

    # Verify audit trail recorded escalation blocks and admin promotion
    with db_mod.SessionLocal() as db:
        events = [a.event_type for a in db.query(AuditLog).all()]
        assert "ROLE_ESCALATION_BLOCKED" in events
        assert "ROLE_PROMOTION_DENIED" in events
        assert "USER_ROLE_UPDATED" in events


def test_resource_sensitivity_downgrade_blocked_increases_allowed_and_audited(client):
    owner_tok, owner = _register_public(client, email="owner@company.com", name="Owner")
    other_tok, _ = _register_public(client, email="other@company.com", name="Other")
    admin_tok = _create_admin_token()

    # 1. Omitting sensitivity uses conservative default ('confidential')
    reg_default = client.post(
        "/api/v1/access/resources",
        headers={"Authorization": f"Bearer {owner_tok}"},
        json={
            "external_id": "doc_default_sens",
            "resource_type": "google_doc",
            "title": "Default Sensitivity Doc",
        },
    )
    assert reg_default.status_code == 201
    assert reg_default.json()["sensitivity"] == "confidential"

    # 2. Explicit internal resource can be increased by owner -> confidential -> highly_confidential
    reg_int = client.post(
        "/api/v1/access/resources",
        headers={"Authorization": f"Bearer {owner_tok}"},
        json={
            "external_id": "doc_reclass",
            "resource_type": "google_doc",
            "title": "Reclassification Doc",
            "sensitivity": "internal",
        },
    )
    assert reg_int.status_code == 201
    res_id = reg_int.json()["id"]

    up1 = client.patch(
        f"/api/v1/access/resources/{res_id}/sensitivity",
        headers={"Authorization": f"Bearer {owner_tok}"},
        json={"sensitivity": "confidential"},
    )
    assert up1.status_code == 200
    assert up1.json()["sensitivity"] == "confidential"

    up2 = client.patch(
        f"/api/v1/access/resources/{res_id}/sensitivity",
        headers={"Authorization": f"Bearer {owner_tok}"},
        json={"sensitivity": "highly_confidential"},
    )
    assert up2.status_code == 200
    assert up2.json()["sensitivity"] == "highly_confidential"

    # 3. Owner CANNOT downgrade via PATCH or via re-registration
    down_patch = client.patch(
        f"/api/v1/access/resources/{res_id}/sensitivity",
        headers={"Authorization": f"Bearer {owner_tok}"},
        json={"sensitivity": "internal"},
    )
    assert down_patch.status_code == 403

    down_rereg = client.post(
        "/api/v1/access/resources",
        headers={"Authorization": f"Bearer {owner_tok}"},
        json={
            "external_id": "doc_reclass",
            "resource_type": "google_doc",
            "title": "Reclassification Doc",
            "sensitivity": "public",
        },
    )
    assert down_rereg.status_code == 403

    # 4. Another user cannot reclassify or shadow-register lower sensitivity
    other_reclass = client.patch(
        f"/api/v1/access/resources/{res_id}/sensitivity",
        headers={"Authorization": f"Bearer {other_tok}"},
        json={"sensitivity": "restricted"},
    )
    assert other_reclass.status_code == 403

    shadow_reg = client.post(
        "/api/v1/access/resources",
        headers={"Authorization": f"Bearer {other_tok}"},
        json={
            "external_id": "doc_reclass",
            "resource_type": "google_doc",
            "title": "Shadow Doc",
            "sensitivity": "public",
        },
    )
    assert shadow_reg.status_code == 403

    # 5. Authorized security_admin CAN downgrade sensitivity
    admin_down = client.patch(
        f"/api/v1/access/resources/{res_id}/sensitivity",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={"sensitivity": "internal"},
    )
    assert admin_down.status_code == 200
    assert admin_down.json()["sensitivity"] == "internal"

    # 6. Unknown resource in /access/check uses conservative 'restricted' default
    chk_unknown = client.post(
        "/api/v1/access/check",
        headers={"Authorization": f"Bearer {owner_tok}"},
        json={
            "target_user_email": "owner@company.com",
            "tool_name": "docs.read_doc",
            "resource_id": "nonexistent_doc_999",
        },
    )
    assert chk_unknown.status_code == 200
    assert chk_unknown.json()["allowed"] is False
    assert chk_unknown.json()["resource"]["sensitivity"] == "restricted"

    # 7. Audit logs record increases, denied downgrades, and admin decrease
    with db_mod.SessionLocal() as db:
        reclass_logs = db.query(AuditLog).filter(AuditLog.event_type == "RESOURCE_RECLASSIFIED").all()
        assert any(
            l.context_json.get("previous_sensitivity") == "internal"
            and l.context_json.get("new_sensitivity") == "confidential"
            and l.context_json.get("direction") == "increase"
            for l in reclass_logs
        )
        assert any(
            l.context_json.get("previous_sensitivity") == "highly_confidential"
            and l.context_json.get("new_sensitivity") == "internal"
            and l.context_json.get("direction") == "decrease"
            for l in reclass_logs
        )
        denied_logs = db.query(AuditLog).filter(AuditLog.event_type == "RESOURCE_DOWNGRADE_DENIED").all()
        assert len(denied_logs) >= 3


def test_cross_user_task_tampering_and_created_resource_integration(client, monkeypatch):
    alice_tok, alice = _register_public(client, email="alice.int@company.com", name="Alice")
    bob_tok, bob = _register_public(client, email="bob.int@company.com", name="Bob")
    admin_tok = _create_admin_token()

    # Promote Alice to manager via authorized admin
    promo = client.patch(
        f"/api/v1/auth/users/{alice['id']}/role",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={"role": "manager"},
    )
    assert promo.status_code == 200
    alice_tok = client.post(
        "/api/v1/auth/login",
        json={"email": "alice.int@company.com", "password": "StrongPassword!2026"},
    ).json()["access_token"]

    with db_mod.SessionLocal() as db:
        upsert_oauth_connection(
            db,
            user_id=alice["id"],
            provider_email="alice@gmail.com",
            access_token="alice-oauth-tok",
            refresh_token="alice-ref-tok",
            expires_in=3600,
            scopes=WORKSPACE_SCOPES,
        )
        db.commit()

    # 1. Legitimate multi-step create spreadsheet -> append rows keeps intent_contract immutable
    created_appends = []

    async def mock_create_sheet(access_token, *, title, headers=None, rows=None):
        return {
            "spreadsheet_id": "sheet_created_99",
            "title": title,
            "spreadsheet_url": "https://docs.google.com/spreadsheets/d/sheet_created_99/edit",
            "web_view_link": "https://docs.google.com/spreadsheets/d/sheet_created_99/edit",
            "written_rows": 1,
        }

    async def mock_append_rows(access_token, *, spreadsheet_id, range="A1", rows=None):
        created_appends.append((spreadsheet_id, rows))
        return {"spreadsheet_id": spreadsheet_id, "updated_rows": len(rows or [])}

    monkeypatch.setattr(sheets_adapter, "create_spreadsheet_async", mock_create_sheet)
    monkeypatch.setattr(sheets_adapter, "append_rows_async", mock_append_rows)

    with db_mod.SessionLocal() as db:
        alice_obj = db.get(User, alice["id"])
        t_legit = create_task(
            db,
            user=alice_obj,
            title="Create and populate sheet",
            description="Create a Google Sheet tracker for Q1 milestones",
            run_mode="live_google",
        )
        orig_hash = t_legit.intent_contract_json["contract_hash"]
        db.add(
            TaskStep(
                task_id=t_legit.id,
                step_order=1,
                step_key="step_1",
                description="Create Q1 Sheet",
                tool_name="sheets.create_spreadsheet",
                connector_name="google_sheets",
                arguments={"title": "Q1 Milestones", "headers": ["Item"], "rows": [["Kickoff"]]},
                status="PENDING",
            )
        )
        db.add(
            TaskStep(
                task_id=t_legit.id,
                step_order=2,
                step_key="step_2",
                description="Append second milestone",
                tool_name="sheets.append_rows",
                connector_name="google_sheets",
                arguments={"spreadsheet_id": "sheet_created_99", "range": "A2", "rows": [["Launch"]]},
                status="PENDING",
            )
        )
        db.commit()
        asyncio.run(run_task_to_completion(db, t_legit.id, step_delay=0.0, force_deterministic=True))
        db.refresh(t_legit)
        assert t_legit.status == "COMPLETED"
        assert t_legit.intent_contract_json["contract_hash"] == orig_hash
        assert "created_resources" not in t_legit.intent_contract_json
        assert len(created_appends) == 1

    # 2. Tampering with task's frozen intent_contract_json causes hard DENY
    with db_mod.SessionLocal() as db:
        alice_obj = db.get(User, alice["id"])
        t_tamper = create_task(
            db,
            user=alice_obj,
            title="Tamper Check",
            description="Summarize records: alpha, beta",
            run_mode="sandbox_test",
        )
        bad_contract = dict(t_tamper.intent_contract_json)
        bad_contract["allowed_resources"] = ["stolen_doc_123"]
        t_tamper.intent_contract_json = bad_contract
        db.add(
            TaskStep(
                task_id=t_tamper.id,
                step_order=1,
                step_key="step_1",
                description="Summarize",
                tool_name="transform.summarize_records",
                connector_name="pact",
                arguments={"records": "alpha, beta", "title": "Summary"},
                status="PENDING",
            )
        )
        db.commit()
        asyncio.run(run_task_to_completion(db, t_tamper.id, step_delay=0.0, force_deterministic=True))
        db.refresh(t_tamper)
        assert t_tamper.status == "PARTIALLY_COMPLETED"
        decs = db.query(SecurityDecision).filter(SecurityDecision.task_id == t_tamper.id).all()
        assert any(d.decision == "DENY" and "CONTRACT_HASH_MISMATCH" in (d.reason_codes or []) for d in decs)

    # 3. Cross-user access to Alice's task and scope amendment endpoint is rejected (404)
    cross_get = client.get(f"/api/v1/tasks/{t_legit.id}", headers={"Authorization": f"Bearer {bob_tok}"})
    assert cross_get.status_code == 404

    cross_amend = client.post(
        f"/api/v1/tasks/{t_legit.id}/amend-scope/dec_fake",
        headers={"Authorization": f"Bearer {bob_tok}"},
        json={"approved": True},
    )
    assert cross_amend.status_code == 404

    # 4. Last security_admin cannot self-demote (409)
    with db_mod.SessionLocal() as db:
        admin_row = db.query(User).filter(User.email == "secadmin@company.com").one()
        admin_id = admin_row.id
    self_demote = client.patch(
        f"/api/v1/auth/users/{admin_id}/role",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={"role": "developer"},
    )
    assert self_demote.status_code == 409

    # 5. Contained task cannot be scope-amended (409)
    with db_mod.SessionLocal() as db:
        alice_obj = db.get(User, alice["id"])
        t_cont = create_task(
            db,
            user=alice_obj,
            title="Contained Scope Amendment Test",
            description="Summarize my weekly status",
            run_mode="sandbox_test",
        )
        t_cont.is_contained = True
        dec_cont = SecurityDecision(
            action_id="act_fake",
            task_id=t_cont.id,
            user_id=alice_obj.id,
            environment="protected",
            decision="REQUIRE_SCOPE_AMENDMENT",
            risk_score=50,
            risk_factors=[],
            reason_codes=["RESOURCE_OUTSIDE_CONTRACT"],
            explanation="Needs scope amendment",
            policy_ids=["POLICY_TASK_SCOPE"],
            decision_receipt_json={"amendment_suggestion": {"added_resource_id": "gdoc_1"}},
        )
        # Ensure FK integrity for AgentAction
        from app.models.task import AgentAction

        act_cont = AgentAction(
            task_id=t_cont.id,
            tool_name="docs.read_doc",
            operation="read",
            resource_type="google_doc",
            resource_id="gdoc_1",
            arguments_summary="gdoc_1",
            arguments_json={"document_id": "gdoc_1"},
            execution_status="WAITING_SCOPE_AMENDMENT",
        )
        db.add(act_cont)
        db.flush()
        dec_cont.action_id = act_cont.id
        db.add(dec_cont)
        db.commit()
        cont_task_id = t_cont.id
        cont_dec_id = dec_cont.id

    cont_resp = client.post(
        f"/api/v1/tasks/{cont_task_id}/amend-scope/{cont_dec_id}",
        headers={"Authorization": f"Bearer {alice_tok}"},
        json={"approved": True},
    )
    assert cont_resp.status_code == 409
