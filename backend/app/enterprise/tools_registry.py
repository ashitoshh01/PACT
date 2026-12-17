from dataclasses import dataclass
import threading
from typing import Any, Callable, Optional, Type

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.connectors import transforms
from app.connectors.google.oauth_client import (
    get_valid_google_access_token_async,
    get_valid_google_access_token_sync,
)
from app.models.common import utcnow
from app.models.task import AgentAction
from app.models.user import User
from app.security.contracts import (
    AuthorizedExecutionToken,
    SecurityBypassError,
    canonical_arguments_hash,
    gateway_execution_context,
)
from app.security.rebac import register_resource, resolve_access


# ---------------------------------------------------------------------------
# Tool Argument Schemas (Strict Pydantic Validation)
# ---------------------------------------------------------------------------

class DriveListFilesArgs(BaseModel):
    page_size: int = Field(default=25, ge=1, le=100)
    mime_type: Optional[str] = Field(default=None, max_length=200)


class DriveSearchFilesArgs(BaseModel):
    query: str = Field(..., min_length=1, max_length=200)
    page_size: int = Field(default=20, ge=1, le=100)


class DriveGetFileMetadataArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    file_id: str = Field(..., min_length=1, max_length=255)


class DocsReadDocArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document_id: str = Field(..., min_length=1, max_length=255)


class DocsCreateDocArgs(BaseModel):
    title: str = Field(..., min_length=1, max_length=255)
    content: str = Field(default="", max_length=50000)


class DocsAppendDocArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document_id: str = Field(..., min_length=1, max_length=255)
    text: str = Field(..., min_length=1, max_length=50000)


class SheetsCreateSpreadsheetArgs(BaseModel):
    title: str = Field(..., min_length=1, max_length=255)
    headers: list[str] = Field(default_factory=list)
    rows: list[Any] = Field(default_factory=list)


class SheetsReadRangeArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    spreadsheet_id: str = Field(..., min_length=1, max_length=255)
    range: str = Field(default="A1:Z100", min_length=1, max_length=100)


class SheetsAppendRowsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    spreadsheet_id: str = Field(..., min_length=1, max_length=255)
    range: str = Field(default="A1", min_length=1, max_length=100)
    rows: list[Any] = Field(..., min_length=1)


class SheetsUpdateRangeArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    spreadsheet_id: str = Field(..., min_length=1, max_length=255)
    range: str = Field(..., min_length=1, max_length=100)
    values: list[list[Any]] = Field(..., min_length=1)


class GmailSearchMessagesArgs(BaseModel):
    query: str = Field(..., min_length=1, max_length=300)
    max_results: int = Field(default=10, ge=1, le=25)


class GmailReadThreadArgs(BaseModel):
    thread_id: str = Field(..., min_length=1, max_length=255)


class GmailDraftArgs(BaseModel):
    to: str = Field(..., min_length=3, max_length=255)
    subject: str = Field(..., min_length=1, max_length=255)
    body: str = Field(..., min_length=1, max_length=20000)


class GmailSendArgs(BaseModel):
    to: str = Field(..., min_length=3, max_length=255)
    subject: str = Field(..., min_length=1, max_length=255)
    body: str = Field(..., min_length=1, max_length=20000)


class TransformExtractRowsArgs(BaseModel):
    records: Any
    fields: list[str] = Field(default_factory=list)
    instructions: str = Field(default="", max_length=500)


class TransformSummarizeRecordsArgs(BaseModel):
    records: Any
    title: str = Field(default="Summary", max_length=200)
    instructions: str = Field(default="", max_length=500)


class TransformFormatTableArgs(BaseModel):
    headers: list[str] = Field(default_factory=list)
    rows: list[Any] = Field(default_factory=list)
    title: str = Field(default="Report", max_length=200)


class TransformFilterRecordsArgs(BaseModel):
    records: list[dict[str, Any]]
    field: str = Field(..., min_length=1, max_length=100)
    contains: str = Field(..., min_length=1, max_length=200)


class KnowledgeListBasesArgs(BaseModel):
    include_inactive: bool = False


class KnowledgeRetrieveContextArgs(BaseModel):
    query: str = Field(..., min_length=1, max_length=2000)
    kb_ids: list[str] = Field(default_factory=list)
    kb_id: Optional[str] = Field(default=None, max_length=64)
    top_k: int = Field(default=6, ge=1, le=25)
    retrieval_method: Optional[str] = Field(default=None, max_length=32)
    metadata_filtering_mode: str = Field(default="automatic", max_length=32)


class KnowledgeSearchDocumentsArgs(BaseModel):
    query: str = Field(..., min_length=1, max_length=2000)
    kb_id: Optional[str] = Field(default=None, max_length=64)
    document_id: Optional[str] = Field(default=None, max_length=64)
    top_k: int = Field(default=6, ge=1, le=25)


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    connector_name: str
    description: str
    args_schema: Type[BaseModel]
    operation: str
    resource_type: str
    base_sensitivity: str
    is_write: bool
    is_sensitive_capability: bool
    requires_approval_by_default: bool
    required_scopes: tuple[str, ...]
    async_adapter: Optional[Callable[..., Any]] = None
    sync_adapter: Optional[Callable[..., Any]] = None
    rebac_managed: Optional[bool] = None
    rebac_sentinel_ids: tuple[str, ...] = ()
    provider_id: Optional[str] = None
    resource_extractor: Optional[Callable[..., tuple[Any, str]]] = None


# ---------------------------------------------------------------------------
# Tool Catalog
# ---------------------------------------------------------------------------

TOOL_CATALOG: dict[str, ToolDefinition] = {
    "transform.extract_rows": ToolDefinition(
        name="transform.extract_rows",
        connector_name="pact_transform",
        description="Extract structured table rows from email threads or text.",
        args_schema=TransformExtractRowsArgs,
        operation="compute",
        resource_type="local_compute",
        base_sensitivity="public",
        is_write=False,
        is_sensitive_capability=False,
        requires_approval_by_default=False,
        required_scopes=(),
        sync_adapter=lambda _tok, a: transforms.extract_rows(
            records=a.records, fields=a.fields, instructions=a.instructions
        ),
    ),
    "transform.summarize_records": ToolDefinition(
        name="transform.summarize_records",
        connector_name="pact_transform",
        description="Summarize authorized documents, emails, or structured rows.",
        args_schema=TransformSummarizeRecordsArgs,
        operation="compute",
        resource_type="local_compute",
        base_sensitivity="public",
        is_write=False,
        is_sensitive_capability=False,
        requires_approval_by_default=False,
        required_scopes=(),
        sync_adapter=lambda _tok, a: transforms.summarize_records(
            records=a.records, title=a.title, instructions=a.instructions
        ),
    ),
    "transform.format_table_report": ToolDefinition(
        name="transform.format_table_report",
        connector_name="pact_transform",
        description="Format structured rows into a Markdown table report.",
        args_schema=TransformFormatTableArgs,
        operation="compute",
        resource_type="local_compute",
        base_sensitivity="public",
        is_write=False,
        is_sensitive_capability=False,
        requires_approval_by_default=False,
        required_scopes=(),
        sync_adapter=lambda _tok, a: transforms.format_table_report(
            headers=a.headers, rows=a.rows, title=a.title
        ),
    ),
    "transform.filter_records": ToolDefinition(
        name="transform.filter_records",
        connector_name="pact_transform",
        description="Filter structured records by substring match on a field.",
        args_schema=TransformFilterRecordsArgs,
        operation="compute",
        resource_type="local_compute",
        base_sensitivity="public",
        is_write=False,
        is_sensitive_capability=False,
        requires_approval_by_default=False,
        required_scopes=(),
        sync_adapter=lambda _tok, a: transforms.filter_records(
            records=a.records, field=a.field, contains=a.contains
        ),
    ),
    "knowledge.list_bases": ToolDefinition(
        name="knowledge.list_bases",
        connector_name="pact_knowledge",
        description="List Knowledge Bases accessible to the current user under RBAC and ReBAC.",
        args_schema=KnowledgeListBasesArgs,
        operation="read",
        resource_type="knowledge_base",
        base_sensitivity="internal",
        is_write=False,
        is_sensitive_capability=False,
        requires_approval_by_default=False,
        required_scopes=(),
    ),
    "knowledge.retrieve_context": ToolDefinition(
        name="knowledge.retrieve_context",
        connector_name="pact_knowledge",
        description="Retrieve 4D-authorized hybrid RAG context chunks and citations from Knowledge Bases.",
        args_schema=KnowledgeRetrieveContextArgs,
        operation="read",
        resource_type="knowledge_base",
        base_sensitivity="internal",
        is_write=False,
        is_sensitive_capability=True,
        requires_approval_by_default=False,
        required_scopes=(),
    ),
    "knowledge.search_documents": ToolDefinition(
        name="knowledge.search_documents",
        connector_name="pact_knowledge",
        description="Search specific Knowledge Base documents with 4D authorization and metadata filtering.",
        args_schema=KnowledgeSearchDocumentsArgs,
        operation="read",
        resource_type="kb_document",
        base_sensitivity="internal",
        is_write=False,
        is_sensitive_capability=True,
        requires_approval_by_default=False,
        required_scopes=(),
    ),
}


class ProtectedToolExecutor:
    """Enforces that NO workspace tool executes without a valid, unexpired, argument-bound, single-use gateway token."""

    _CONSUME_LOCKS_GUARD = threading.Lock()
    _ACTION_LOCKS: dict[str, threading.Lock] = {}
    _DEFAULT_REBAC_RESOURCE_TYPES = frozenset(
        {"google_doc", "google_sheet", "drive_folder", "knowledge_base", "kb_document"}
    )
    _DEFAULT_REBAC_SENTINEL_IDS = frozenset(
        {"NEW_SHEET", "NEW_DOC", "DRIVE_ROOT", "DRIVE_SEARCH", "KB_ALL", "KB_LIST"}
    )

    @classmethod
    def _get_action_lock(cls, action_id: str) -> threading.Lock:
        with cls._CONSUME_LOCKS_GUARD:
            if len(cls._ACTION_LOCKS) > 1024:
                stale_keys = [k for k, lk in cls._ACTION_LOCKS.items() if k != action_id and not lk.locked()]
                for k in stale_keys[:512]:
                    cls._ACTION_LOCKS.pop(k, None)
            lock = cls._ACTION_LOCKS.get(action_id)
            if lock is None:
                lock = threading.Lock()
                cls._ACTION_LOCKS[action_id] = lock
            return lock

    @staticmethod
    def _verify_and_consume_token(
        db: Session,
        *,
        token: AuthorizedExecutionToken | None,
        action_id: str,
        tool_name: str,
        resource_id: str,
        arguments: dict[str, Any],
        user_id: str,
        environment: str,
        task_id: Optional[str] = None,
    ) -> tuple[ToolDefinition, BaseModel, Optional[str]]:
        if environment != "protected":
            raise SecurityBypassError("ProtectedToolExecutor enforces PACT-only protected execution.")
        if token is None or not isinstance(token, AuthorizedExecutionToken):
            raise SecurityBypassError(
                f"Blocked direct tool call '{tool_name}': missing PactGateway authorization token."
            )
        if token.principal_id and token.principal_id != user_id:
            raise SecurityBypassError(
                f"Blocked tool call '{tool_name}': token principal_id does not match user_id."
            )
        if token.task_id and task_id is not None and token.task_id != task_id:
            raise SecurityBypassError(
                f"Blocked tool call '{tool_name}': token task_id does not match task_id."
            )

        args_hash = canonical_arguments_hash(arguments)
        if not token.verify(
            action_id=action_id,
            tool_name=tool_name,
            resource_id=resource_id,
            arguments_hash=args_hash,
            principal_id=user_id,
            task_id=task_id,
            environment=environment,
        ):
            raise SecurityBypassError(
                f"Blocked tool call '{tool_name}': token signature, expiry, or argument hash verification failed."
            )

        spec = TOOL_CATALOG.get(tool_name)
        if spec is None:
            raise SecurityBypassError(f"Unknown tool '{tool_name}' rejected by fail-closed catalog.")

        validated = spec.args_schema.model_validate(arguments)

        # Atomic single-use replay & concurrent duplicate execution check on AgentAction
        with ProtectedToolExecutor._get_action_lock(action_id):
            action = db.get(AgentAction, action_id)
            if action is None:
                raise SecurityBypassError(f"Unknown action '{action_id}' cannot consume execution token.")
            if task_id is not None and action.task_id != task_id:
                raise SecurityBypassError(
                    f"Blocked tool call '{tool_name}': action '{action_id}' does not belong to task '{task_id}'."
                )
            if action.token_consumed_at is not None or action.execution_status == "EXECUTED":
                raise SecurityBypassError(
                    f"Blocked replay attempt for action '{action_id}': execution token already consumed."
                )

            # TOCTOU ReBAC revalidation right before credential release
            user = db.get(User, user_id)
            if user is None:
                raise SecurityBypassError("Principal user no longer exists.")

            token_owner_id: Optional[str] = user_id
            is_rebac_managed = (
                spec.rebac_managed
                if spec.rebac_managed is not None
                else spec.resource_type in ProtectedToolExecutor._DEFAULT_REBAC_RESOURCE_TYPES
            )
            sentinel_ids = (
                frozenset(spec.rebac_sentinel_ids)
                if spec.rebac_sentinel_ids
                else ProtectedToolExecutor._DEFAULT_REBAC_SENTINEL_IDS
            )
            if is_rebac_managed and resource_id not in sentinel_ids:
                req_rel = "editor" if spec.is_write else "viewer"
                rebac = resolve_access(
                    db,
                    user=user,
                    required_relation=req_rel,
                    object_type=spec.resource_type,
                    object_id=resource_id,
                )
                if not rebac.allowed:
                    raise SecurityBypassError(f"TOCTOU ReBAC revalidation failed: {rebac.explanation}")
                if rebac.effective_owner_user_id:
                    token_owner_id = rebac.effective_owner_user_id

            updated_rows = (
                db.query(AgentAction)
                .filter(
                    AgentAction.id == action_id,
                    AgentAction.token_consumed_at.is_(None),
                    AgentAction.execution_status != "EXECUTED",
                )
                .update(
                    {
                        AgentAction.token_consumed_at: utcnow(),
                        AgentAction.arguments_hash: args_hash,
                    },
                    synchronize_session=False,
                )
            )
            db.flush()
            if updated_rows != 1:
                raise SecurityBypassError(
                    f"Blocked concurrent duplicate execution for action '{action_id}': execution token already consumed."
                )
            db.expire(action)

        return spec, validated, token_owner_id

    @staticmethod
    def _post_execute_register(
        db: Session,
        *,
        spec: ToolDefinition,
        result: dict[str, Any],
        user_id: str,
    ) -> None:
        if spec.name == "sheets.create_spreadsheet" and result.get("spreadsheet_id"):
            register_resource(
                db,
                owner_user_id=user_id,
                external_id=str(result["spreadsheet_id"]),
                resource_type="google_sheet",
                title=str(result.get("title") or "Created Google Sheet"),
                sensitivity="internal",
                web_view_link=result.get("spreadsheet_url") or result.get("web_view_link"),
                metadata_json={"created_by_agent": True},
            )
        elif spec.name == "docs.create_doc" and result.get("document_id"):
            register_resource(
                db,
                owner_user_id=user_id,
                external_id=str(result["document_id"]),
                resource_type="google_doc",
                title=str(result.get("title") or "Created Google Doc"),
                sensitivity="internal",
                web_view_link=result.get("web_view_link"),
                metadata_json={"created_by_agent": True},
            )
        elif spec.name in ("drive.list_files", "drive.search_files"):
            for f in result.get("files", []):
                rtype = f.get("resource_type")
                if f.get("file_id") and rtype in ("google_doc", "google_sheet", "drive_folder"):
                    register_resource(
                        db,
                        owner_user_id=user_id,
                        external_id=str(f["file_id"]),
                        resource_type=rtype,
                        title=str(f.get("title") or f["file_id"]),
                        sensitivity="internal",
                        web_view_link=f.get("web_view_link"),
                        metadata_json={"mime_type": f.get("mime_type")},
                    )

    @staticmethod
    async def _execute_knowledge_tool_async(
        db: Session,
        *,
        user_id: str,
        tool_name: str,
        validated: BaseModel,
        task_id: Optional[str],
        step_id: Optional[str],
        intent_contract: Optional[dict[str, Any]],
        contract_amendments: Optional[list[dict[str, Any]]],
    ) -> dict[str, Any]:
        from app.models.knowledge import KBDocument, KnowledgeBase
        from app.rag.retrieval import KnowledgeRetrievalFinalizer
        from app.security.rbac import SENSITIVITY_RANK, get_role_profile

        user = db.get(User, user_id)
        if user is None:
            raise SecurityBypassError("Principal user no longer exists.")

        if tool_name == "knowledge.list_bases":
            profile = get_role_profile(db, user.role)
            max_rank = SENSITIVITY_RANK.get(profile.max_sensitivity, 1)
            q = db.query(KnowledgeBase)
            if not getattr(validated, "include_inactive", False):
                q = q.filter(KnowledgeBase.is_active.is_(True))
            bases = []
            for kb in q.order_by(KnowledgeBase.updated_at.desc()).all():
                rebac = resolve_access(
                    db, user=user, required_relation="viewer", object_type="knowledge_base", object_id=kb.id
                )
                if not rebac.allowed:
                    continue
                if SENSITIVITY_RANK.get(kb.default_sensitivity, 1) > max_rank:
                    continue
                doc_count = (
                    db.query(KBDocument)
                    .filter(KBDocument.kb_id == kb.id, KBDocument.archived.is_(False))
                    .count()
                )
                bases.append(
                    {
                        "id": kb.id,
                        "name": kb.name,
                        "description": kb.description,
                        "chunk_structure": kb.chunk_structure,
                        "indexing_technique": kb.indexing_technique,
                        "default_sensitivity": kb.default_sensitivity,
                        "document_count": doc_count,
                    }
                )
            return {"count": len(bases), "bases": bases}

        kb_ids: list[str] = []
        if getattr(validated, "kb_ids", None):
            kb_ids.extend(str(x) for x in validated.kb_ids if x)
        if getattr(validated, "kb_id", None):
            kb_ids.append(str(validated.kb_id))
        doc_id = getattr(validated, "document_id", None)
        if doc_id and not kb_ids:
            doc_row = db.get(KBDocument, str(doc_id))
            if doc_row is not None:
                kb_ids.append(doc_row.kb_id)

        bundle = await KnowledgeRetrievalFinalizer.retrieve_and_finalize(
            db,
            user=user,
            query=str(getattr(validated, "query", "")),
            kb_ids=list(dict.fromkeys(kb_ids)) if kb_ids else None,
            task_id=task_id,
            step_id=step_id,
            retrieval_method=getattr(validated, "retrieval_method", None),
            top_k=int(getattr(validated, "top_k", 6)),
            metadata_filtering_mode=str(getattr(validated, "metadata_filtering_mode", "disabled")),
            intent_contract=intent_contract,
            contract_amendments=contract_amendments,
            record_provenance=bool(task_id),
        )
        hits = bundle.hits
        if doc_id:
            hits = [h for h in hits if h.document_id == str(doc_id)]

        citations = [
            {
                "position": h.position,
                "kb_id": h.kb_id,
                "kb_name": h.kb_name,
                "document_id": h.document_id,
                "document_name": h.document_name,
                "segment_id": h.segment_id,
                "score": h.score,
                "vector_score": h.vector_score,
                "keyword_score": h.keyword_score,
                "fts_score": h.fts_score,
                "sensitivity": h.sensitivity,
                "tainted": h.tainted,
                "taint_tags": h.taint_tags,
                "content": h.content,
                "answer": h.answer,
                "summary": h.summary,
                "child_chunks": h.child_chunks,
                "provenance_id": h.provenance_id,
                "web_view_link": h.web_view_link,
            }
            for h in hits
        ]
        return {
            "query": str(getattr(validated, "query", "")),
            "count": len(citations),
            "context": bundle.context_xml,
            "citations": citations,
            "filtered_out_security_count": bundle.filtered_out_security_count,
            "any_tainted": bundle.any_tainted,
            "max_sensitivity": bundle.max_sensitivity,
            "provenance_ids": bundle.provenance_ids,
            "metadata_filter_applied": bundle.metadata_filter_applied,
            "metadata_conditions": bundle.metadata_conditions,
            "latency_ms": bundle.latency_ms,
        }

    @classmethod
    def execute(
        cls,
        db: Session,
        *,
        token: AuthorizedExecutionToken | None,
        action_id: str,
        tool_name: str,
        resource_id: str,
        arguments: dict[str, Any],
        user_id: str,
        environment: str = "protected",
        task_id: Optional[str] = None,
        step_id: Optional[str] = None,
        intent_contract: Optional[dict[str, Any]] = None,
        contract_amendments: Optional[list[dict[str, Any]]] = None,
    ) -> dict[str, Any]:
        spec, validated, token_owner_id = cls._verify_and_consume_token(
            db,
            token=token,
            action_id=action_id,
            tool_name=tool_name,
            resource_id=resource_id,
            arguments=arguments,
            user_id=user_id,
            environment=environment,
            task_id=task_id,
        )
        args_hash = canonical_arguments_hash(arguments)
        ctx_kwargs = dict(
            action_id=action_id,
            tool_name=tool_name,
            resource_id=resource_id,
            arguments_hash=args_hash,
            principal_id=user_id,
            task_id=task_id,
            environment=environment,
        )
        if spec.connector_name == "pact_knowledge":
            import asyncio

            with gateway_execution_context(token, **ctx_kwargs):
                return asyncio.run(
                    cls._execute_knowledge_tool_async(
                        db,
                        user_id=user_id,
                        tool_name=tool_name,
                        validated=validated,
                        task_id=task_id,
                        step_id=step_id,
                        intent_contract=intent_contract,
                        contract_amendments=contract_amendments,
                    )
                )
        access_token = ""
        if spec.required_scopes:
            from app.connectors.registry import get_connector_registry

            connector = get_connector_registry().get(spec.provider_id)
            if connector is not None:
                access_token, _ = connector.resolve_access_token_sync(
                    db,
                    user_id=token_owner_id or user_id,
                    required_scopes=list(spec.required_scopes),
                )
            else:
                access_token, _ = get_valid_google_access_token_sync(
                    db,
                    user_id=token_owner_id or user_id,
                    required_scopes=list(spec.required_scopes),
                )
        if spec.sync_adapter is None:
            raise SecurityBypassError(f"Tool '{tool_name}' has no synchronous adapter.")
        with gateway_execution_context(token, **ctx_kwargs):
            result = spec.sync_adapter(access_token, validated)
        cls._post_execute_register(db, spec=spec, result=result, user_id=user_id)
        return result

    @classmethod
    async def execute_async(
        cls,
        db: Session,
        *,
        token: AuthorizedExecutionToken | None,
        action_id: str,
        tool_name: str,
        resource_id: str,
        arguments: dict[str, Any],
        user_id: str,
        environment: str = "protected",
        task_id: Optional[str] = None,
        step_id: Optional[str] = None,
        intent_contract: Optional[dict[str, Any]] = None,
        contract_amendments: Optional[list[dict[str, Any]]] = None,
    ) -> dict[str, Any]:
        spec, validated, token_owner_id = cls._verify_and_consume_token(
            db,
            token=token,
            action_id=action_id,
            tool_name=tool_name,
            resource_id=resource_id,
            arguments=arguments,
            user_id=user_id,
            environment=environment,
            task_id=task_id,
        )
        args_hash = canonical_arguments_hash(arguments)
        ctx_kwargs = dict(
            action_id=action_id,
            tool_name=tool_name,
            resource_id=resource_id,
            arguments_hash=args_hash,
            principal_id=user_id,
            task_id=task_id,
            environment=environment,
        )
        if spec.connector_name == "pact_knowledge":
            with gateway_execution_context(token, **ctx_kwargs):
                return await cls._execute_knowledge_tool_async(
                    db,
                    user_id=user_id,
                    tool_name=tool_name,
                    validated=validated,
                    task_id=task_id,
                    step_id=step_id,
                    intent_contract=intent_contract,
                    contract_amendments=contract_amendments,
                )
        access_token = ""
        if spec.required_scopes:
            from app.connectors.registry import get_connector_registry

            connector = get_connector_registry().get(spec.provider_id)
            if connector is not None:
                access_token, _ = await connector.resolve_access_token_async(
                    db,
                    user_id=token_owner_id or user_id,
                    required_scopes=list(spec.required_scopes),
                )
            else:
                access_token, _ = await get_valid_google_access_token_async(
                    db,
                    user_id=token_owner_id or user_id,
                    required_scopes=list(spec.required_scopes),
                )
        with gateway_execution_context(token, **ctx_kwargs):
            if spec.async_adapter is not None:
                result = await spec.async_adapter(access_token, validated)
            elif spec.sync_adapter is not None:
                result = spec.sync_adapter(access_token, validated)
            else:
                raise SecurityBypassError(f"Tool '{tool_name}' has no adapter registered.")
        cls._post_execute_register(db, spec=spec, result=result, user_id=user_id)
        return result


def register_connector_tools(registry=None) -> None:
    """Atomically populate TOOL_CATALOG from all connectors, rejecting duplicates without partial updates."""
    from app.connectors.registry import get_connector_registry

    reg = registry or get_connector_registry()
    staged: dict[str, ToolDefinition] = {}
    for connector in reg.list_connectors():
        for spec in connector.get_tools():
            if spec.name in TOOL_CATALOG or spec.name in staged:
                raise ValueError(
                    f"Duplicate or conflicting tool name '{spec.name}' cannot overwrite existing TOOL_CATALOG entry."
                )
            staged[spec.name] = spec
    TOOL_CATALOG.update(staged)


register_connector_tools()
