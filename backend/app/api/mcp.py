from __future__ import annotations

import json
import urllib.parse
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.enterprise.tools_registry import TOOL_CATALOG, ProtectedToolExecutor
from app.models.security import AuditLog, SecurityDecision
from app.security.contracts import SecurityBypassError, canonical_arguments_hash
from app.security.data_inspector import inspect_outbound_payload, inspect_untrusted_text
from app.security.delegated_agent import (
    AgentAuthenticationError,
    AuthenticatedDelegatedAgent,
    authenticate_mcp_agent,
    authorize_delegated_operation,
)
from app.security.provenance import record_provenance
from app.security.rbac import SENSITIVITY_RANK
from app.security.rebac import list_accessible_resources

router = APIRouter(tags=["mcp"])

# Strict MCP JSON-RPC Error Taxonomy
ERR_AUTH_FAILED = -32001
ERR_INVALID_REQUEST = -32600
ERR_METHOD_NOT_FOUND = -32601
ERR_INVALID_PARAMS = -32602
ERR_POLICY_DENIED = -32003
ERR_APPROVAL_REQUIRED = -32004
ERR_UPSTREAM_FAILURE = -32005
ERR_INTERNAL_SECURITY_FAILURE = -32006


def _jsonrpc_error(
    req_id: Any,
    code: int,
    message: str,
    *,
    data: Optional[dict[str, Any]] = None,
    http_status: int = status.HTTP_200_OK,
) -> JSONResponse:
    err: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return JSONResponse(
        status_code=http_status,
        content={"jsonrpc": "2.0", "id": req_id, "error": err},
    )


def _jsonrpc_result(req_id: Any, result: dict[str, Any]) -> JSONResponse:
    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content={"jsonrpc": "2.0", "id": req_id, "result": result},
    )


def _validate_transport_headers(request: Request) -> None:
    """Enforce Origin allowlist and Host DNS-rebinding protection for Streamable HTTP MCP."""
    settings = get_settings()

    host_hdr = (request.headers.get("host") or "").split(":")[0].strip().lower()
    allowed_hosts = {"localhost", "127.0.0.1", "testserver", "::1"}
    frontend_host = urllib.parse.urlparse(settings.FRONTEND_URL).hostname
    if frontend_host:
        allowed_hosts.add(frontend_host.lower())
    for origin in settings.cors_origin_list:
        h = urllib.parse.urlparse(origin).hostname
        if h:
            allowed_hosts.add(h.lower())
    if host_hdr and host_hdr not in allowed_hosts:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Untrusted Host header '{host_hdr}' rejected by DNS-rebinding guard.",
        )

    origin_hdr = (request.headers.get("origin") or "").strip()
    if origin_hdr:
        allowed_origins = {o.rstrip("/").lower() for o in settings.cors_origin_list}
        allowed_origins.update({"http://localhost", "http://127.0.0.1", "https://localhost"})
        parsed = urllib.parse.urlparse(origin_hdr)
        norm_origin = f"{parsed.scheme}://{parsed.netloc}".lower()
        if norm_origin not in allowed_origins and (parsed.hostname or "").lower() not in ("localhost", "127.0.0.1"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Untrusted Origin '{origin_hdr}' rejected by MCP gateway.",
            )


def _extract_bearer_token(request: Request) -> str:
    auth = (request.headers.get("authorization") or "").strip()
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return ""


@router.post("/mcp/v1")
async def mcp_streamable_http_endpoint(
    request: Request,
    db: Session = Depends(get_db),
):
    """MCP Streamable HTTP (JSON-RPC 2.0) security gateway endpoint."""
    _validate_transport_headers(request)

    raw_key = _extract_bearer_token(request)
    try:
        agent: AuthenticatedDelegatedAgent = authenticate_mcp_agent(db, raw_api_key=raw_key)
    except AgentAuthenticationError as exc:
        return _jsonrpc_error(
            None,
            ERR_AUTH_FAILED,
            str(exc),
            http_status=status.HTTP_401_UNAUTHORIZED,
        )

    try:
        payload = await request.json()
    except Exception:
        return _jsonrpc_error(None, ERR_INVALID_REQUEST, "Malformed JSON-RPC request body.")

    if not isinstance(payload, dict) or payload.get("jsonrpc") != "2.0" or not payload.get("method"):
        return _jsonrpc_error(
            payload.get("id") if isinstance(payload, dict) else None,
            ERR_INVALID_REQUEST,
            "Invalid JSON-RPC 2.0 envelope.",
        )

    req_id = payload.get("id")
    method = str(payload["method"])
    params = payload.get("params") or {}
    if not isinstance(params, dict):
        return _jsonrpc_error(req_id, ERR_INVALID_PARAMS, "JSON-RPC 'params' must be an object.")

    settings = get_settings()

    if method == "initialize":
        return _jsonrpc_result(
            req_id,
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {
                    "tools": {"listChanged": False},
                    "resources": {"listChanged": False},
                },
                "serverInfo": {
                    "name": "pact-mcp-security-gateway",
                    "version": settings.APP_VERSION,
                },
            },
        )

    if method == "notifications/initialized":
        return Response(status_code=status.HTTP_202_ACCEPTED)

    if method == "tools/list":
        tools_out = []
        for tname in sorted(agent.allowed_tools):
            spec = TOOL_CATALOG.get(tname)
            if spec is None:
                continue
            tools_out.append(
                {
                    "name": spec.name,
                    "description": spec.description,
                    "inputSchema": spec.args_schema.model_json_schema(),
                }
            )
        return _jsonrpc_result(req_id, {"tools": tools_out})

    if method == "resources/list":
        accessible = list_accessible_resources(db, user=agent.user)
        resources_out = [
            {
                "uri": f"pact://{r['resource_type']}/{r['external_id']}",
                "name": r["title"],
                "mimeType": "text/plain",
                "annotations": {"sensitivity": r["sensitivity"]},
            }
            for r in accessible
            if not r.get("blocked_by_rbac_ceiling")
        ]
        return _jsonrpc_result(req_id, {"resources": resources_out})

    if method == "tools/call":
        tool_name = str(params.get("name") or "").strip()
        raw_args = params.get("arguments")
        if raw_args is None:
            raw_args = {}
        if not tool_name or not isinstance(raw_args, dict):
            return _jsonrpc_error(req_id, ERR_INVALID_PARAMS, "tools/call requires 'name' and object 'arguments'.")

        spec = TOOL_CATALOG.get(tool_name)
        if spec is None:
            return _jsonrpc_error(req_id, ERR_INVALID_PARAMS, f"Unknown tool '{tool_name}'.")

        # Validate argument schema strictly before authorization
        try:
            validated_args = spec.args_schema.model_validate(raw_args).model_dump()
        except ValidationError as exc:
            return _jsonrpc_error(
                req_id,
                ERR_INVALID_PARAMS,
                f"Invalid arguments for '{tool_name}': {exc.errors()[0].get('msg', 'validation error')}",
            )

        # Optional user-established pact_task_id (never accept untrusted intent_summary)
        meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
        pact_task_id = str(meta.get("pact_task_id") or "").strip() or None

        # Inbound argument inspection for prompt injection
        inbound_scan = inspect_untrusted_text(validated_args)
        if inbound_scan.get("injection_detected"):
            db.add(
                AuditLog(
                    user_id=agent.user.id,
                    environment="protected",
                    task_id=pact_task_id,
                    event_type="MCP_INBOUND_INJECTION_BLOCKED",
                    actor=f"mcp:{agent.client.id}",
                    resource_type=spec.resource_type,
                    resource_id=tool_name,
                    decision="DENY",
                    risk_score=90,
                    reason_codes=["MCP_INBOUND_PROMPT_INJECTION"],
                    summary=f"Blocked MCP tool call '{tool_name}' due to suspected prompt injection in arguments.",
                    context_json={"tool": tool_name, "matched_rules": inbound_scan.get("matched_rules", [])},
                )
            )
            db.commit()
            return _jsonrpc_error(
                req_id,
                ERR_POLICY_DENIED,
                "Blocked by PACT inbound inspection: suspected prompt-injection payload in tool arguments.",
                data={"reason_codes": ["MCP_INBOUND_PROMPT_INJECTION"]},
            )

        try:
            task, action, dec, tok, evaluation = authorize_delegated_operation(
                db,
                agent=agent,
                tool_name=tool_name,
                operation=spec.operation,
                arguments=validated_args,
                pact_task_id=pact_task_id,
            )
        except PermissionError as exc:
            db.commit()
            return _jsonrpc_error(req_id, ERR_POLICY_DENIED, str(exc))
        except Exception as exc:
            db.rollback()
            return _jsonrpc_error(
                req_id,
                ERR_INTERNAL_SECURITY_FAILURE,
                f"PACT internal security evaluation failed closed: {type(exc).__name__}",
            )

        if evaluation.decision == "DENY":
            db.commit()
            return _jsonrpc_error(
                req_id,
                ERR_POLICY_DENIED,
                evaluation.explanation,
                data={
                    "decision_id": dec.id,
                    "task_id": task.id,
                    "reason_codes": evaluation.reason_codes,
                },
            )

        if evaluation.decision in ("REQUIRE_APPROVAL", "REQUIRE_SCOPE_AMENDMENT"):
            db.commit()
            return _jsonrpc_error(
                req_id,
                ERR_APPROVAL_REQUIRED,
                evaluation.explanation,
                data={
                    "decision_id": dec.id,
                    "task_id": task.id,
                    "action_id": action.id,
                    "arguments_hash": evaluation.arguments_hash,
                    "reason_codes": evaluation.reason_codes,
                },
            )

        if tok is None:
            db.commit()
            return _jsonrpc_error(
                req_id,
                ERR_INTERNAL_SECURITY_FAILURE,
                "PACT gateway did not mint an execution token.",
            )

        try:
            result = await ProtectedToolExecutor.execute_async(
                db,
                token=tok,
                action_id=action.id,
                tool_name=tool_name,
                resource_id=evaluation.resource_id,
                arguments=validated_args,
                user_id=agent.user.id,
                environment="protected",
                task_id=task.id,
                intent_contract=task.intent_contract_json or {},
                contract_amendments=task.contract_amendments_json or [],
            )
            action.execution_status = "EXECUTED"
            action.result_summary = f"Executed {tool_name} via MCP gateway."
            task.status = "COMPLETED"
        except SecurityBypassError as exc:
            db.rollback()
            return _jsonrpc_error(
                req_id,
                ERR_INTERNAL_SECURITY_FAILURE,
                f"Execution blocked by security boundary: {exc}",
            )
        except Exception as exc:
            db.rollback()
            return _jsonrpc_error(
                req_id,
                ERR_UPSTREAM_FAILURE,
                f"Upstream tool execution failed: {exc}",
            )

        # Outbound response inspection (DLP + injection taint detection)
        serialized = json.dumps(result, default=str)
        outbound_scan = inspect_outbound_payload(tool_name, serialized)
        outbound_taint = inspect_untrusted_text(serialized)
        detected_sens = outbound_scan.get("detected_sensitivity", "internal")

        # Record provenance with separate confidentiality and integrity taint
        integ_label = (
            "injection_suspected"
            if outbound_taint.get("injection_detected")
            else ("untrusted_external" if spec.provider_id else "trusted_internal")
        )
        prov = record_provenance(
            db,
            task_id=task.id,
            source_type=evaluation.resource_type,
            source_id=evaluation.resource_id,
            confidentiality_level=detected_sens if outbound_scan.get("has_sensitive_data") else spec.base_sensitivity,
            integrity_label=integ_label,
            taint_flags=list(outbound_taint.get("matched_rules", [])),
        )
        exceeds_agent_ceiling = (
            outbound_scan.get("has_sensitive_data")
            and SENSITIVITY_RANK.get(detected_sens, 1) > SENSITIVITY_RANK.get(agent.max_sensitivity, 1)
        )
        if outbound_scan.get("obfuscation_detected") or exceeds_agent_ceiling:
            db.add(
                AuditLog(
                    user_id=agent.user.id,
                    environment="protected",
                    task_id=task.id,
                    action_id=action.id,
                    decision_id=dec.id,
                    event_type="MCP_OUTBOUND_DLP_BLOCKED",
                    actor=f"mcp:{agent.client.id}",
                    resource_type=evaluation.resource_type,
                    resource_id=evaluation.resource_id,
                    decision="DENY",
                    risk_score=95,
                    reason_codes=["DLP_SENSITIVE_EGRESS", *outbound_scan.get("findings", [])],
                    summary="Blocked sensitive outbound tool response exceeding agent sensitivity ceiling.",
                    context_json={"tool": tool_name, "findings": outbound_scan.get("findings", []), "detected_sensitivity": detected_sens},
                )
            )
            db.commit()
            return _jsonrpc_error(
                req_id,
                ERR_POLICY_DENIED,
                "Response blocked by PACT outbound DLP inspection.",
                data={"reason_codes": outbound_scan.get("findings", [])},
            )

        db.commit()
        return _jsonrpc_result(
            req_id,
            {
                "content": [{"type": "text", "text": serialized}],
                "isError": False,
                "_meta": {
                    "decision_id": dec.id,
                    "task_id": task.id,
                    "provenance_id": prov.id,
                    "confidentiality_level": prov.confidentiality_level,
                    "integrity_label": prov.integrity_label,
                    "untrusted_taint_detected": bool(outbound_taint.get("injection_detected")),
                },
            },
        )

    return _jsonrpc_error(req_id, ERR_METHOD_NOT_FOUND, f"Unsupported MCP method '{method}'.")
