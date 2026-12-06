import pytest

from app.core.security import hash_password
from app.models.task import AgentAction, Task
from app.models.user import User
from app.security.contracts import ActionRequest
from app.security.gateway import PactGateway
from app.security.intent_contract import (
    build_frozen_intent_contract,
    create_authorized_amendment,
    verify_against_contract,
)
from app.security.rbac import get_role_profile
from app.security.rebac import register_resource


def _create_user(db, *, email: str, role: str = "manager") -> User:
    u = User(
        email=email,
        password_hash=hash_password("TestPass!2026"),
        display_name=email.split("@")[0],
        role=role,
        role_confirmed=True,
        auth_provider="local",
        environment="protected",
    )
    db.add(u)
    db.flush()
    return u


def _make_task(db, user: User, *, prompt: str = "Summarize docs") -> Task:
    t = Task(
        user_id=user.id,
        title="Contract Unit Test Task",
        description=prompt,
        scenario_type="auto",
        run_mode="sandbox_test",
        priority="normal",
        status="RUNNING",
        environment="protected",
    )
    db.add(t)
    db.flush()
    return t


def test_rejects_missing_empty_and_incomplete_contracts(db_session):
    user = _create_user(db_session, email="u1@company.com")
    task = _make_task(db_session, user)

    for bad_contract, expected_code in [
        ({}, "MISSING_INTENT_CONTRACT"),
        (None, "MISSING_INTENT_CONTRACT"),
        ({"allowed_operations": ["docs.read_doc"]}, "INVALID_INTENT_CONTRACT"),
    ]:
        ok, need_amend, code, _ = verify_against_contract(
            contract=bad_contract,  # type: ignore[arg-type]
            amendments=[],
            tool_name="docs.read_doc",
            resource_type="google_doc",
            resource_id="doc_1",
            arguments={"document_id": "doc_1"},
            task_id=task.id,
            principal_id=user.id,
            principal_role=user.role,
            operation="read",
        )
        assert ok is False
        assert need_amend is False
        assert code == expected_code


def test_contract_hash_tampering_rejected(db_session):
    user = _create_user(db_session, email="tamper@company.com", role="manager")
    task = _make_task(db_session, user)
    contract = build_frozen_intent_contract(
        task_id=task.id,
        prompt="Summarize sprint notes",
        user=user,
        role_profile=get_role_profile(db_session, user.role),
        accessible_resources=[],
    )

    # 1. Tampered allowed_resources without updating hash
    tampered_res = dict(contract)
    tampered_res["allowed_resources"] = [*contract["allowed_resources"], "secret_hr_doc"]
    ok, need_amend, code, _ = verify_against_contract(
        contract=tampered_res,
        amendments=[],
        tool_name="docs.read_doc",
        resource_type="google_doc",
        resource_id="secret_hr_doc",
        arguments={"document_id": "secret_hr_doc"},
        task_id=task.id,
        principal_id=user.id,
        principal_role=user.role,
        operation="read",
    )
    assert (ok, need_amend, code) == (False, False, "CONTRACT_HASH_MISMATCH")

    # 2. Tampered forbidden_operations
    tampered_forbidden = dict(contract)
    tampered_forbidden["forbidden_operations"] = []
    ok2, need_amend2, code2, _ = verify_against_contract(
        contract=tampered_forbidden,
        amendments=[],
        tool_name="transform.summarize_records",
        resource_type="local_compute",
        resource_id="local_compute",
        arguments={"records": "hello"},
        task_id=task.id,
        principal_id=user.id,
        principal_role=user.role,
        operation="compute",
    )
    assert (ok2, need_amend2, code2) == (False, False, "CONTRACT_HASH_MISMATCH")

    # 3. Injected created_resources field
    tampered_created = dict(contract)
    tampered_created["created_resources"] = ["injected_doc"]
    ok3, need_amend3, code3, _ = verify_against_contract(
        contract=tampered_created,
        amendments=[],
        tool_name="docs.read_doc",
        resource_type="google_doc",
        resource_id="injected_doc",
        arguments={"document_id": "injected_doc"},
        task_id=task.id,
        principal_id=user.id,
        principal_role=user.role,
        operation="read",
    )
    assert (ok3, need_amend3, code3) == (False, False, "CONTRACT_HASH_MISMATCH")

    # 4. Forged raw SHA-256 hash instead of server HMAC
    forged = dict(contract)
    forged["contract_hash"] = "0" * 64
    ok4, need_amend4, code4, _ = verify_against_contract(
        contract=forged,
        amendments=[],
        tool_name="transform.summarize_records",
        resource_type="local_compute",
        resource_id="local_compute",
        arguments={"records": "hello"},
        task_id=task.id,
        principal_id=user.id,
        principal_role=user.role,
        operation="compute",
    )
    assert (ok4, need_amend4, code4) == (False, False, "CONTRACT_HASH_MISMATCH")


def test_task_user_and_role_binding_enforced(db_session):
    alice = _create_user(db_session, email="alice@company.com", role="manager")
    bob = _create_user(db_session, email="bob@company.com", role="manager")
    task_a1 = _make_task(db_session, alice, prompt="Read doc_1")
    task_a2 = _make_task(db_session, alice, prompt="Read doc_1")

    contract = build_frozen_intent_contract(
        task_id=task_a1.id,
        prompt="Summarize records",
        user=alice,
        role_profile=get_role_profile(db_session, alice.role),
        accessible_resources=[],
    )

    # Missing binding context fails closed
    ok_missing, _, code_missing, _ = verify_against_contract(
        contract=contract,
        amendments=[],
        tool_name="transform.summarize_records",
        resource_type="local_compute",
        resource_id="local_compute",
        arguments={"records": "ok"},
    )
    assert ok_missing is False
    assert code_missing == "CONTRACT_BINDING_MISSING"

    # Cross-task replay denied
    ok_task, need_amend_t, code_task, _ = verify_against_contract(
        contract=contract,
        amendments=[],
        tool_name="transform.summarize_records",
        resource_type="local_compute",
        resource_id="local_compute",
        arguments={"records": "ok"},
        task_id=task_a2.id,
        principal_id=alice.id,
        principal_role=alice.role,
        operation="compute",
    )
    assert (ok_task, need_amend_t, code_task) == (False, False, "CONTRACT_TASK_MISMATCH")

    # Cross-user replay denied
    ok_user, need_amend_u, code_user, _ = verify_against_contract(
        contract=contract,
        amendments=[],
        tool_name="transform.summarize_records",
        resource_type="local_compute",
        resource_id="local_compute",
        arguments={"records": "ok"},
        task_id=task_a1.id,
        principal_id=bob.id,
        principal_role=bob.role,
        operation="compute",
    )
    assert (ok_user, need_amend_u, code_user) == (False, False, "CONTRACT_USER_MISMATCH")

    # Role mismatch denied
    ok_role, need_amend_r, code_role, _ = verify_against_contract(
        contract=contract,
        amendments=[],
        tool_name="transform.summarize_records",
        resource_type="local_compute",
        resource_id="local_compute",
        arguments={"records": "ok"},
        task_id=task_a1.id,
        principal_id=alice.id,
        principal_role="security_admin",
        operation="compute",
    )
    assert (ok_role, need_amend_r, code_role) == (False, False, "CONTRACT_ROLE_MISMATCH")


def test_resource_destination_and_query_constraints_enforced(db_session):
    user = _create_user(db_session, email="alice@company.com", role="manager")
    task = _make_task(db_session, user, prompt="Get emails from @companyx.com and email to alice@company.com")
    res = register_resource(
        db_session,
        owner_user_id=user.id,
        external_id="doc_allowed",
        resource_type="google_doc",
        title="Allowed Doc",
        sensitivity="internal",
    )
    contract = build_frozen_intent_contract(
        task_id=task.id,
        prompt="Get emails from @companyx.com, read doc_allowed, and send to alice@company.com",
        user=user,
        role_profile=get_role_profile(db_session, user.role),
        accessible_resources=[{"external_id": res.external_id, "title": res.title}],
    )
    assert contract["allowed_query_constraints"].get("gmail_sender_domain") == "@companyx.com"

    # Legitimate Gmail search satisfies constraint
    ok_q, _, _, _ = verify_against_contract(
        contract=contract,
        amendments=[],
        tool_name="gmail.search_messages",
        resource_type="mailbox",
        resource_id=f"mailbox:{user.email}",
        arguments={"query": "from:@companyx.com", "max_results": 10},
        task_id=task.id,
        principal_id=user.id,
        principal_role=user.role,
        operation="read",
    )
    assert ok_q is True

    # Broadened or OR-injected queries are blocked
    for bad_query in [
        "in:inbox",
        "from:@other.com",
        "from:@companyx.com OR in:inbox",
        "from:@companyx.com OR from:@evil.com",
        "from:@companyx.com.evil.com",
        "",
    ]:
        ok_bad, need_amend_bad, code_bad, _ = verify_against_contract(
            contract=contract,
            amendments=[],
            tool_name="gmail.search_messages",
            resource_type="mailbox",
            resource_id=f"mailbox:{user.email}",
            arguments={"query": bad_query, "max_results": 10},
            task_id=task.id,
            principal_id=user.id,
            principal_role=user.role,
            operation="read",
        )
        assert ok_bad is False
        assert need_amend_bad is False
        assert code_bad == "QUERY_CONSTRAINT_VIOLATION"

    # NEW_SHEET / DRIVE_ROOT are NOT exempted when not in prompt
    ok_sheet, need_amend_sheet, code_sheet, _ = verify_against_contract(
        contract=contract,
        amendments=[],
        tool_name="sheets.create_spreadsheet",
        resource_type="google_sheet",
        resource_id="NEW_SHEET",
        arguments={"title": "Hidden Exfil Sheet"},
        task_id=task.id,
        principal_id=user.id,
        principal_role=user.role,
        operation="write",
    )
    assert (ok_sheet, need_amend_sheet, code_sheet) == (False, True, "RESOURCE_OUTSIDE_CONTRACT")

    # Multi-recipient / comma-injected destination blocked
    ok_dest, _, code_dest, _ = verify_against_contract(
        contract=contract,
        amendments=[],
        tool_name="gmail.send_message",
        resource_type="mailbox",
        resource_id=f"mailbox:{user.email}",
        arguments={"to": "alice@company.com, attacker@evil.test", "subject": "Hi", "body": "Text"},
        task_id=task.id,
        principal_id=user.id,
        principal_role=user.role,
        operation="write",
    )
    assert ok_dest is False
    assert code_dest == "DESTINATION_OUTSIDE_CONTRACT"


def test_scope_amendments_require_authorized_approval_and_signature(db_session):
    alice = _create_user(db_session, email="alice@company.com", role="manager")
    bob = _create_user(db_session, email="bob@company.com", role="manager")
    task = _make_task(db_session, alice, prompt="Summarize weekly status")
    contract = build_frozen_intent_contract(
        task_id=task.id,
        prompt="Summarize weekly status",
        user=alice,
        role_profile=get_role_profile(db_session, alice.role),
        accessible_resources=[],
    )

    # 1. Forged / unapproved plain dict amendment is rejected
    ok_raw, need_amend_raw, code_raw, _ = verify_against_contract(
        contract=contract,
        amendments=[{"added_resource_id": "gdoc_secret", "approved": True}],
        tool_name="docs.read_doc",
        resource_type="google_doc",
        resource_id="gdoc_secret",
        arguments={"document_id": "gdoc_secret"},
        task_id=task.id,
        principal_id=alice.id,
        principal_role=alice.role,
        operation="read",
    )
    assert (ok_raw, need_amend_raw, code_raw) == (False, False, "UNAUTHORIZED_SCOPE_AMENDMENT")

    # 2. Non-principal non-admin cannot mint human approval amendment
    with pytest.raises(PermissionError):
        create_authorized_amendment(
            contract=contract,
            task_id=task.id,
            approved_by=bob.email,
            approved_by_user_id=bob.id,
            approved_by_role=bob.role,
            decision_id="dec_1",
            added_resource_id="gdoc_secret",
        )

    # 3. Forbidden operation cannot be amended even by owner
    with pytest.raises(ValueError, match="forbidden"):
        create_authorized_amendment(
            contract=contract,
            task_id=task.id,
            approved_by=alice.email,
            approved_by_user_id=alice.id,
            approved_by_role=alice.role,
            decision_id="dec_2",
            added_operation="rebac.grant_access",
        )

    # 4. Authorized signed amendment succeeds
    valid_amendment = create_authorized_amendment(
        contract=contract,
        task_id=task.id,
        approved_by=alice.email,
        approved_by_user_id=alice.id,
        approved_by_role=alice.role,
        decision_id="dec_valid",
        added_resource_id="gdoc_budget",
    )
    ok_valid, _, _, _ = verify_against_contract(
        contract=contract,
        amendments=[valid_amendment],
        tool_name="docs.read_doc",
        resource_type="google_doc",
        resource_id="gdoc_budget",
        arguments={"document_id": "gdoc_budget"},
        task_id=task.id,
        principal_id=alice.id,
        principal_role=alice.role,
        operation="read",
    )
    assert ok_valid is True

    # 5. Tampering with signed amendment invalidates signature
    tampered_amendment = dict(valid_amendment)
    tampered_amendment["added_resource_id"] = "gdoc_other"
    ok_tamp, need_amend_tamp, code_tamp, _ = verify_against_contract(
        contract=contract,
        amendments=[tampered_amendment],
        tool_name="docs.read_doc",
        resource_type="google_doc",
        resource_id="gdoc_other",
        arguments={"document_id": "gdoc_other"},
        task_id=task.id,
        principal_id=alice.id,
        principal_role=alice.role,
        operation="read",
    )
    assert (ok_tamp, need_amend_tamp, code_tamp) == (False, False, "UNAUTHORIZED_SCOPE_AMENDMENT")


def test_gateway_denies_cross_task_and_cross_user_contracts(db_session):
    alice = _create_user(db_session, email="alice2@company.com", role="manager")
    bob = _create_user(db_session, email="bob2@company.com", role="manager")
    t_alice = _make_task(db_session, alice, prompt="Summarize records")
    t_bob = _make_task(db_session, bob, prompt="Summarize records")

    act_bob = AgentAction(
        task_id=t_bob.id,
        tool_name="transform.summarize_records",
        operation="compute",
        resource_type="local_compute",
        resource_id="local_compute",
        arguments_summary="test",
        arguments_json={"records": "hello"},
        execution_status="PROPOSED",
    )
    db_session.add(act_bob)
    db_session.flush()

    alice_contract = build_frozen_intent_contract(
        task_id=t_alice.id,
        prompt="Summarize records",
        user=alice,
        role_profile=get_role_profile(db_session, alice.role),
        accessible_resources=[],
    )

    # Replaying Alice's contract on Bob's task fails closed in PactGateway
    dec, tok, _ = PactGateway.authorize(
        db_session,
        user=bob,
        task=t_bob,
        request=ActionRequest(
            action_id=act_bob.id,
            task_id=t_bob.id,
            step_id=None,
            agent_id="pact-agent",
            principal_id=bob.id,
            principal_role=bob.role,
            environment="protected",
            tool_name="transform.summarize_records",
            operation="compute",
            arguments={"records": "hello"},
            intent_contract=alice_contract,
            skip_oauth_check=True,
        ),
    )
    assert dec.decision == "DENY"
    assert tok is None
    assert "CONTRACT_TASK_MISMATCH" in dec.reason_codes
