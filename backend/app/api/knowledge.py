from __future__ import annotations

import json
import mimetypes
from pathlib import Path
from typing import Any, Optional
import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import get_current_user
from app.models.common import new_id, utcnow
from app.models.knowledge import (
    KBChildChunk,
    KBDocument,
    KBDocumentMetadataBinding,
    KBDocumentSegment,
    KBMetadataField,
    KBProcessRule,
    KBRetrievalQuery,
    KBSegmentSummary,
    KBUploadFile,
    KnowledgeBase,
)
from app.models.rebac import ResourceRegistry
from app.models.security import AuditLog
from app.models.user import User
from app.rag.admission import validate_and_admit_file
from app.rag.embedding import CacheEmbedding, resolve_embedding_provider
from app.rag.embedding.token_counter import calculate_segment_token_counts
from app.rag.index_processor import text_sha256
from app.rag.ingestion_service import (
    cancel_document_indexing,
    delete_kb_document,
    estimate_indexing,
    mirror_kb_rebac_tuples_to_document,
    run_document_indexing_async,
    schedule_document_indexing,
)
from app.rag.keyword import JiebaKeywordIndex, JiebaKeywordTableHandler
from app.rag.models import (
    IndexStructureType,
    ProcessRuleConfig,
    RagDocument,
    RetrievalSettings,
    SummaryIndexSetting,
    WeightsConfig,
)
from app.rag.retrieval import KnowledgeRetrievalFinalizer, MetadataFilteringCondition
from app.rag.storage import LocalBlobStorage
from app.rag.summaries import SummaryIndexService
from app.rag.vdb import get_vector_store
from app.schemas.knowledge import (
    DocMetadataBindRequest,
    HitTestingHitResponse,
    HitTestingRequest,
    HitTestingResponse,
    KBChildChunkCreateRequest,
    KBChildChunkResponse,
    KBCreateRequest,
    KBDocumentResponse,
    KBMetadataFieldResponse,
    KBQueryLogResponse,
    KBResponse,
    KBSegmentCreateRequest,
    KBSegmentResponse,
    KBSegmentUpdateRequest,
    KBUpdateRequest,
    MetadataFieldCreateRequest,
    SyncGoogleKBRequest,
)
from app.security.data_inspector import inspect_untrusted_text
from app.security.rbac import SENSITIVITY_RANK, get_role_profile
from app.security.rebac import register_resource, resolve_access, resolve_resource_record

router = APIRouter(prefix="/knowledge", tags=["knowledge"])


# ---------------------------------------------------------------------------
# Authorization & Serialization Helpers
# ---------------------------------------------------------------------------


def _kb_sensitivity(db: Session, kb: KnowledgeBase) -> str:
    reg = db.get(ResourceRegistry, kb.resource_registry_id) if kb.resource_registry_id else None
    return reg.sensitivity if reg is not None else (kb.default_sensitivity or "internal")


def _doc_sensitivity(db: Session, kb: KnowledgeBase, doc: KBDocument) -> str:
    reg = db.get(ResourceRegistry, doc.resource_registry_id) if doc.resource_registry_id else None
    if reg is not None:
        return reg.sensitivity
    return str((doc.doc_metadata_json or {}).get("sensitivity") or kb.default_sensitivity or "internal")


def _has_sensitivity_clearance(db: Session, user: User, sensitivity: str) -> bool:
    profile = get_role_profile(db, user.role)
    return SENSITIVITY_RANK.get(sensitivity, 4) <= SENSITIVITY_RANK.get(profile.max_sensitivity, 0)


def _require_kb_access(
    db: Session,
    user: User,
    kb_id: str,
    *,
    required_relation: str = "viewer",
) -> tuple[KnowledgeBase, str]:
    kb = db.get(KnowledgeBase, kb_id)
    if kb is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Knowledge base not found")
    kb_sens = _kb_sensitivity(db, kb)
    if not _has_sensitivity_clearance(db, user, kb_sens):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"RBAC sensitivity ceiling exceeded for knowledge base '{kb.name}' ({kb_sens})",
        )
    access = resolve_access(
        db,
        user=user,
        required_relation=required_relation,
        object_type="knowledge_base",
        object_id=kb.id,
    )
    if not access.allowed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=access.explanation or f"Insufficient permissions for knowledge base '{kb.name}'",
        )
    return kb, (access.matched_relation or required_relation)


def _require_doc_access(
    db: Session,
    user: User,
    kb: KnowledgeBase,
    doc_id: str,
    *,
    required_relation: str = "viewer",
) -> KBDocument:
    doc = (
        db.query(KBDocument)
        .filter(KBDocument.id == doc_id, KBDocument.kb_id == kb.id)
        .first()
    )
    if doc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="KB document not found")
    doc_sens = _doc_sensitivity(db, kb, doc)
    if not _has_sensitivity_clearance(db, user, doc_sens):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"RBAC sensitivity ceiling exceeded for document '{doc.name}' ({doc_sens})",
        )
    access = resolve_access(
        db,
        user=user,
        required_relation=required_relation,
        object_type="kb_document",
        object_id=doc.id,
    )
    if not access.allowed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=access.explanation or f"Insufficient permissions for document '{doc.name}'",
        )
    return doc


def _assert_sensitivity_within_role(db: Session, user: User, sensitivity: str) -> None:
    profile = get_role_profile(db, user.role)
    if SENSITIVITY_RANK.get(sensitivity, 4) > SENSITIVITY_RANK.get(profile.max_sensitivity, 0):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                f"Role '{profile.display_name}' (ceiling={profile.max_sensitivity}) "
                f"cannot assign sensitivity '{sensitivity}'."
            ),
        )


def _build_kb_response(
    kb: KnowledgeBase,
    user_relation: str,
    *,
    document_count: int,
    total_tokens: int,
) -> KBResponse:
    return KBResponse(
        id=kb.id,
        name=kb.name,
        description=kb.description,
        owner_user_id=kb.owner_user_id,
        resource_registry_id=kb.resource_registry_id,
        indexing_technique=kb.indexing_technique,
        chunk_structure=kb.chunk_structure,
        embedding_provider=kb.embedding_provider,
        embedding_model=kb.embedding_model,
        embedding_dimension=kb.embedding_dimension,
        retrieval_model=dict(kb.retrieval_model_json or {}),
        summary_index_setting=dict(kb.summary_index_setting_json or {}),
        default_sensitivity=kb.default_sensitivity,
        is_active=kb.is_active,
        document_count=document_count,
        total_tokens=total_tokens,
        user_relation=user_relation,
        created_at=kb.created_at.isoformat(),
        updated_at=kb.updated_at.isoformat(),
    )


def _serialize_kb(db: Session, kb: KnowledgeBase, user_relation: str) -> KBResponse:
    doc_count, total_tokens = (
        db.query(func.count(KBDocument.id), func.coalesce(func.sum(KBDocument.tokens), 0))
        .filter(KBDocument.kb_id == kb.id, KBDocument.archived.is_(False))
        .one()
    )
    return _build_kb_response(
        kb,
        user_relation,
        document_count=int(doc_count or 0),
        total_tokens=int(total_tokens or 0),
    )


def _format_doc(
    kb: KnowledgeBase,
    doc: KBDocument,
    *,
    reg: Optional[ResourceRegistry],
    segment_count: int,
) -> KBDocumentResponse:
    meta = dict(doc.doc_metadata_json or {})
    sensitivity = (
        reg.sensitivity
        if reg is not None
        else str(meta.get("sensitivity") or kb.default_sensitivity or "internal")
    )
    return KBDocumentResponse(
        id=doc.id,
        kb_id=doc.kb_id,
        resource_registry_id=doc.resource_registry_id,
        position=doc.position,
        data_source_type=doc.data_source_type,
        source_external_id=doc.source_external_id,
        name=doc.name,
        doc_form=doc.doc_form,
        doc_language=doc.doc_language,
        doc_metadata=meta,
        indexing_status=doc.indexing_status,
        status_stage_timestamps=dict(doc.status_stage_timestamps_json or {}),
        word_count=doc.word_count,
        tokens=doc.tokens,
        error_message=doc.error_message,
        enabled=doc.enabled,
        archived=doc.archived,
        sensitivity=sensitivity,
        is_injection_suspect=bool(meta.get("is_injection_suspect")),
        external_untrusted_source=bool(reg.external_untrusted_source) if reg is not None else False,
        web_view_link=reg.web_view_link if reg is not None else None,
        segment_count=segment_count,
        created_by=doc.created_by,
        created_at=doc.created_at.isoformat(),
        updated_at=doc.updated_at.isoformat(),
    )


def _serialize_doc(db: Session, kb: KnowledgeBase, doc: KBDocument) -> KBDocumentResponse:
    reg = db.get(ResourceRegistry, doc.resource_registry_id) if doc.resource_registry_id else None
    seg_count = (
        db.query(func.count(KBDocumentSegment.id))
        .filter(KBDocumentSegment.document_id == doc.id)
        .scalar()
        or 0
    )
    return _format_doc(kb, doc, reg=reg, segment_count=int(seg_count))


def _format_segment(
    seg: KBDocumentSegment,
    *,
    summary_content: Optional[str],
    children: list[KBChildChunk],
) -> KBSegmentResponse:
    return KBSegmentResponse(
        id=seg.id,
        kb_id=seg.kb_id,
        document_id=seg.document_id,
        position=seg.position,
        content=seg.content,
        answer=seg.answer,
        word_count=seg.word_count,
        tokens=seg.tokens,
        keywords=list(seg.keywords_json or []),
        index_node_id=seg.index_node_id,
        hit_count=seg.hit_count,
        enabled=seg.enabled,
        status=seg.status,
        security_flags=dict(seg.security_flags_json or {}),
        summary=summary_content,
        child_chunks=[
            KBChildChunkResponse(
                id=c.id,
                kb_id=c.kb_id,
                document_id=c.document_id,
                segment_id=c.segment_id,
                position=c.position,
                content=c.content,
                word_count=c.word_count,
                index_node_id=c.index_node_id,
                type=c.type,
                created_at=c.created_at.isoformat(),
            )
            for c in children
        ],
        created_at=seg.created_at.isoformat(),
        updated_at=seg.updated_at.isoformat(),
    )


def _serialize_segment(db: Session, seg: KBDocumentSegment) -> KBSegmentResponse:
    summary_row = (
        db.query(KBSegmentSummary)
        .filter(KBSegmentSummary.segment_id == seg.id, KBSegmentSummary.enabled.is_(True))
        .first()
    )
    children = (
        db.query(KBChildChunk)
        .filter(KBChildChunk.segment_id == seg.id)
        .order_by(KBChildChunk.position.asc())
        .all()
    )
    return _format_segment(
        seg,
        summary_content=summary_row.summary_content if summary_row is not None else None,
        children=children,
    )


def _collect_segment_node_ids(db: Session, seg: KBDocumentSegment) -> list[str]:
    node_ids = [seg.index_node_id]
    for c in seg.child_chunks:
        node_ids.append(c.index_node_id)
    for s in db.query(KBSegmentSummary).filter(KBSegmentSummary.segment_id == seg.id).all():
        node_ids.append(s.summary_index_node_id)
    return [nid for nid in node_ids if nid]


def _remove_segment_indexes(db: Session, *, kb: KnowledgeBase, seg: KBDocumentSegment) -> None:
    node_ids = _collect_segment_node_ids(db, seg)
    if node_ids:
        JiebaKeywordIndex(session=db, kb_id=kb.id).delete_node_ids(node_ids)
        get_vector_store(kb_id=kb.id, dimension=kb.embedding_dimension, session=db).delete_by_ids(node_ids)


async def _index_segment_async(
    db: Session,
    *,
    kb: KnowledgeBase,
    kb_doc: KBDocument,
    seg: KBDocumentSegment,
) -> None:
    if not seg.enabled:
        return
    reg = db.get(ResourceRegistry, kb_doc.resource_registry_id) if kb_doc.resource_registry_id else None
    sens = reg.sensitivity if reg is not None else kb.default_sensitivity
    is_inj = bool((seg.security_flags_json or {}).get("is_injection_suspect"))

    if kb.indexing_technique == "high_quality":
        emb_provider = resolve_embedding_provider(
            provider_name=kb.embedding_provider,
            model_name=kb.embedding_model,
            dimension=kb.embedding_dimension,
        )
        cache = CacheEmbedding(emb_provider, db=db)
        vec_docs: list[RagDocument] = []
        texts: list[str] = []

        if kb_doc.doc_form == IndexStructureType.PARENT_CHILD_INDEX and seg.child_chunks:
            for c in seg.child_chunks:
                texts.append(c.content)
                vec_docs.append(
                    RagDocument(
                        page_content=c.content,
                        metadata={
                            **dict(kb_doc.doc_metadata_json or {}),
                            "doc_id": c.index_node_id,
                            "kb_id": kb.id,
                            "document_id": kb_doc.id,
                            "segment_id": seg.id,
                            "child_chunk_id": c.id,
                            "is_summary": False,
                            "doc_type": "text",
                            "sensitivity": sens,
                            "is_injection_suspect": is_inj,
                        },
                    )
                )
        else:
            embed_text = f"{seg.content}\n{seg.answer}" if seg.answer else seg.content
            texts.append(embed_text)
            vec_docs.append(
                RagDocument(
                    page_content=embed_text,
                    metadata={
                        **dict(kb_doc.doc_metadata_json or {}),
                        "doc_id": seg.index_node_id,
                        "kb_id": kb.id,
                        "document_id": kb_doc.id,
                        "segment_id": seg.id,
                        "is_summary": False,
                        "doc_type": "text",
                        "sensitivity": sens,
                        "is_injection_suspect": is_inj,
                    },
                )
            )
        vectors = cache.embed_documents(texts, session=db)
        vdb = get_vector_store(kb_id=kb.id, dimension=kb.embedding_dimension, session=db)
        vdb.create(vec_docs, vectors)

    JiebaKeywordIndex(session=db, kb_id=kb.id).add_segments([seg])
    sum_cfg = SummaryIndexSetting.model_validate(kb.summary_index_setting_json or {})
    if sum_cfg.enable:
        db.query(KBSegmentSummary).filter(KBSegmentSummary.segment_id == seg.id).delete()
        await SummaryIndexService.generate_and_index_summaries(
            db,
            kb=kb,
            segments=[seg],
            custom_prompt=sum_cfg.summary_prompt,
        )


def _refresh_doc_totals(db: Session, kb_doc: KBDocument) -> None:
    segs = db.query(KBDocumentSegment).filter(KBDocumentSegment.document_id == kb_doc.id).all()
    kb_doc.word_count = sum(int(s.word_count or 0) for s in segs)
    kb_doc.tokens = sum(int(s.tokens or 0) for s in segs)


def _default_embedding_config(
    provider: Optional[str],
    model: Optional[str],
    dimension: Optional[int],
) -> tuple[str, str, int]:
    settings = get_settings()
    prov = (provider or settings.EMBEDDING_PROVIDER or "gemini").strip().lower()
    if model:
        mod = model.strip()
    elif prov == "ollama":
        mod = settings.OLLAMA_EMBEDDING_MODEL
    elif prov == "openai":
        mod = settings.OPENAI_EMBEDDING_MODEL
    else:
        mod = settings.GEMINI_EMBEDDING_MODEL
    dim = int(dimension or settings.GEMINI_EMBEDDING_DIMENSIONS or 1536)
    return prov, mod, dim


# ---------------------------------------------------------------------------
# Knowledge Base CRUD + Retrieval Query Telemetry
# ---------------------------------------------------------------------------


@router.get("/bases", response_model=list[KBResponse])
def list_knowledge_bases(
    q: Optional[str] = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    from app.security.rebac import list_accessible_resources

    query = db.query(KnowledgeBase).filter(KnowledgeBase.is_active.is_(True))
    if q and q.strip():
        needle = f"%{q.strip()}%"
        query = query.filter(KnowledgeBase.name.ilike(needle) | KnowledgeBase.description.ilike(needle))
    bases = query.order_by(KnowledgeBase.created_at.desc()).all()
    if not bases:
        return []

    accessible = list_accessible_resources(db, current_user)
    kb_access_map = {
        r["external_id"]: r
        for r in accessible
        if r.get("resource_type") == "knowledge_base" and not r.get("blocked_by_rbac_ceiling")
    }
    visible_bases = [kb for kb in bases if kb.id in kb_access_map]
    if not visible_bases:
        return []

    kb_ids = [kb.id for kb in visible_bases]
    stats_rows = (
        db.query(
            KBDocument.kb_id,
            func.count(KBDocument.id),
            func.coalesce(func.sum(KBDocument.tokens), 0),
        )
        .filter(KBDocument.kb_id.in_(kb_ids), KBDocument.archived.is_(False))
        .group_by(KBDocument.kb_id)
        .all()
    )
    stats = {kid: (int(cnt or 0), int(toks or 0)) for kid, cnt, toks in stats_rows}

    return [
        _build_kb_response(
            kb,
            kb_access_map[kb.id].get("relation") or "viewer",
            document_count=stats.get(kb.id, (0, 0))[0],
            total_tokens=stats.get(kb.id, (0, 0))[1],
        )
        for kb in visible_bases
    ]


@router.post("/bases", response_model=KBResponse, status_code=status.HTTP_201_CREATED)
def create_knowledge_base(
    payload: KBCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _assert_sensitivity_within_role(db, current_user, payload.default_sensitivity)
    prov, mod, dim = _default_embedding_config(
        payload.embedding_provider,
        payload.embedding_model,
        payload.embedding_dimension,
    )
    kb = KnowledgeBase(
        name=payload.name.strip(),
        description=payload.description.strip(),
        owner_user_id=current_user.id,
        indexing_technique=payload.indexing_technique,
        chunk_structure=payload.chunk_structure,
        embedding_provider=prov,
        embedding_model=mod,
        embedding_dimension=dim,
        retrieval_model_json=payload.retrieval_model.model_dump(),
        summary_index_setting_json=payload.summary_index_setting.model_dump(),
        default_sensitivity=payload.default_sensitivity,
        is_active=True,
    )
    db.add(kb)
    db.flush()

    reg = register_resource(
        db,
        owner_user_id=current_user.id,
        external_id=kb.id,
        resource_type="knowledge_base",
        title=kb.name,
        sensitivity=kb.default_sensitivity,
        external_untrusted_source=False,
    )
    kb.resource_registry_id = reg.id
    db.add(
        AuditLog(
            user_id=current_user.id,
            environment="protected",
            event_type="KNOWLEDGE_BASE_CREATED",
            actor=current_user.email,
            resource_type="knowledge_base",
            resource_id=kb.id,
            decision="ALLOW",
            risk_score=10,
            reason_codes=["KB_CREATED"],
            summary=f"{current_user.email} created Knowledge Base '{kb.name}' ({kb.chunk_structure}, {kb.default_sensitivity}).",
            context_json={
                "indexing_technique": kb.indexing_technique,
                "chunk_structure": kb.chunk_structure,
                "default_sensitivity": kb.default_sensitivity,
            },
        )
    )
    db.commit()
    db.refresh(kb)
    return _serialize_kb(db, kb, "owner")


@router.get("/bases/{kb_id}", response_model=KBResponse)
def get_knowledge_base(
    kb_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    kb, relation = _require_kb_access(db, current_user, kb_id, required_relation="viewer")
    return _serialize_kb(db, kb, relation)


@router.patch("/bases/{kb_id}", response_model=KBResponse)
def update_knowledge_base(
    kb_id: str,
    payload: KBUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    kb, relation = _require_kb_access(db, current_user, kb_id, required_relation="editor")
    if payload.name is not None:
        kb.name = payload.name.strip()
    if payload.description is not None:
        kb.description = payload.description.strip()
    if payload.indexing_technique is not None:
        kb.indexing_technique = payload.indexing_technique
    if payload.chunk_structure is not None:
        kb.chunk_structure = payload.chunk_structure
    if payload.retrieval_model is not None:
        kb.retrieval_model_json = payload.retrieval_model.model_dump()
    if payload.summary_index_setting is not None:
        kb.summary_index_setting_json = payload.summary_index_setting.model_dump()
    if payload.default_sensitivity is not None:
        _assert_sensitivity_within_role(db, current_user, payload.default_sensitivity)
        kb.default_sensitivity = payload.default_sensitivity
    if payload.is_active is not None:
        kb.is_active = payload.is_active

    if kb.resource_registry_id:
        reg = db.get(ResourceRegistry, kb.resource_registry_id)
        if reg is not None:
            reg.title = kb.name
            reg.sensitivity = kb.default_sensitivity

    db.commit()
    db.refresh(kb)
    return _serialize_kb(db, kb, relation)


@router.delete("/bases/{kb_id}")
def delete_knowledge_base(
    kb_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    kb, _ = _require_kb_access(db, current_user, kb_id, required_relation="owner")
    storage = LocalBlobStorage()
    for uf in db.query(KBUploadFile).filter(KBUploadFile.kb_id == kb.id).all():
        storage.delete(uf.storage_key)

    get_vector_store(kb_id=kb.id, dimension=kb.embedding_dimension, session=db).delete_by_kb_id(kb.id)

    for doc in db.query(KBDocument).filter(KBDocument.kb_id == kb.id).all():
        if doc.resource_registry_id:
            reg = db.get(ResourceRegistry, doc.resource_registry_id)
            if reg is not None:
                db.delete(reg)
    if kb.resource_registry_id:
        kb_reg = db.get(ResourceRegistry, kb.resource_registry_id)
        if kb_reg is not None:
            db.delete(kb_reg)

    db.delete(kb)
    db.commit()
    return {"deleted": True, "kb_id": kb_id}


@router.get("/bases/{kb_id}/queries", response_model=list[KBQueryLogResponse])
def list_kb_retrieval_queries(
    kb_id: str,
    limit: int = Query(default=30, ge=1, le=200),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    kb, _ = _require_kb_access(db, current_user, kb_id, required_relation="viewer")
    rows = (
        db.query(KBRetrievalQuery)
        .filter(KBRetrievalQuery.kb_id == kb.id)
        .order_by(KBRetrievalQuery.created_at.desc())
        .limit(limit)
        .all()
    )
    return [
        KBQueryLogResponse(
            id=r.id,
            kb_id=r.kb_id,
            task_id=r.task_id,
            user_id=r.user_id,
            query_text=r.query_text,
            retrieval_method=r.retrieval_method,
            result_count=r.result_count,
            filtered_out_security_count=r.filtered_out_security_count,
            latency_ms=r.latency_ms,
            created_at=r.created_at.isoformat(),
        )
        for r in rows
    ]


# ---------------------------------------------------------------------------
# Indexing Estimate, Document Admission/Upload & Lifecycle
# ---------------------------------------------------------------------------


@router.post("/bases/{kb_id}/indexing-estimate")
async def preview_indexing_estimate(
    kb_id: str,
    file: UploadFile = File(...),
    doc_form: Optional[str] = Form(default=None),
    mode: str = Form(default="automatic"),
    doc_language: str = Form(default="English"),
    process_rule_json: str = Form(default="{}"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    kb, _ = _require_kb_access(db, current_user, kb_id, required_relation="editor")
    raw_bytes = await file.read()
    filename = file.filename or "upload.txt"
    try:
        admit = validate_and_admit_file(filename=filename, content=raw_bytes)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    try:
        rule_dict = json.loads(process_rule_json or "{}")
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid process_rule_json: {exc}") from exc

    rule = ProcessRuleConfig.model_validate(rule_dict)
    selected_form = doc_form or kb.chunk_structure or IndexStructureType.PARAGRAPH_INDEX
    estimate = estimate_indexing(
        filename=admit.filename,
        content=raw_bytes,
        doc_form=selected_form,
        process_rule=rule,
        mode=mode,
        doc_language=doc_language,
    )
    estimate["admission"] = {
        "filename": admit.filename,
        "extension": admit.extension,
        "byte_size": admit.byte_size,
        "sha256": admit.sha256,
        "scan_status": admit.scan_verdict.status,
    }
    return estimate


@router.get("/bases/{kb_id}/documents", response_model=list[KBDocumentResponse])
def list_kb_documents(
    kb_id: str,
    include_archived: bool = Query(default=False),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    kb, _ = _require_kb_access(db, current_user, kb_id, required_relation="viewer")
    query = db.query(KBDocument).filter(KBDocument.kb_id == kb.id)
    if not include_archived:
        query = query.filter(KBDocument.archived.is_(False))
    docs = query.order_by(KBDocument.position.asc(), KBDocument.created_at.desc()).all()
    if not docs:
        return []

    from app.security.rebac import list_accessible_resources

    profile = get_role_profile(db, current_user.role)
    role_max_rank = SENSITIVITY_RANK.get(profile.max_sensitivity, 0)

    reg_ids = list({d.resource_registry_id for d in docs if d.resource_registry_id})
    regs_by_id = (
        {r.id: r for r in db.query(ResourceRegistry).filter(ResourceRegistry.id.in_(reg_ids)).all()}
        if reg_ids
        else {}
    )
    allowed_doc_ext_ids = {
        r["external_id"]
        for r in list_accessible_resources(db, current_user)
        if r.get("resource_type") == "kb_document"
    }

    visible_docs: list[KBDocument] = []
    for doc in docs:
        reg = regs_by_id.get(doc.resource_registry_id) if doc.resource_registry_id else None
        doc_sens = (
            reg.sensitivity
            if reg is not None
            else str((doc.doc_metadata_json or {}).get("sensitivity") or kb.default_sensitivity or "internal")
        )
        if SENSITIVITY_RANK.get(doc_sens, 4) > role_max_rank:
            continue
        if doc.resource_registry_id and doc.id not in allowed_doc_ext_ids:
            continue
        visible_docs.append(doc)

    if not visible_docs:
        return []
    doc_ids = [d.id for d in visible_docs]
    seg_counts = {
        did: int(cnt or 0)
        for did, cnt in (
            db.query(KBDocumentSegment.document_id, func.count(KBDocumentSegment.id))
            .filter(KBDocumentSegment.document_id.in_(doc_ids))
            .group_by(KBDocumentSegment.document_id)
            .all()
        )
    }
    return [
        _format_doc(
            kb,
            doc,
            reg=regs_by_id.get(doc.resource_registry_id) if doc.resource_registry_id else None,
            segment_count=seg_counts.get(doc.id, 0),
        )
        for doc in visible_docs
    ]


@router.post("/bases/{kb_id}/documents", response_model=list[KBDocumentResponse], status_code=status.HTTP_201_CREATED)
async def upload_kb_documents(
    kb_id: str,
    files: list[UploadFile] = File(...),
    doc_form: Optional[str] = Form(default=None),
    doc_language: str = Form(default="English"),
    mode: str = Form(default="automatic"),
    process_rule_json: str = Form(default="{}"),
    doc_metadata_json: str = Form(default="{}"),
    sensitivity: Optional[str] = Form(default=None),
    run_sync: bool = Form(default=True),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    kb, _ = _require_kb_access(db, current_user, kb_id, required_relation="editor")
    if not files:
        raise HTTPException(status_code=400, detail="At least one file is required")

    target_sensitivity = sensitivity or kb.default_sensitivity or "internal"
    _assert_sensitivity_within_role(db, current_user, target_sensitivity)

    try:
        rule_dict = json.loads(process_rule_json or "{}")
        extra_meta = json.loads(doc_metadata_json or "{}")
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid JSON form field: {exc}") from exc
    if not isinstance(extra_meta, dict):
        raise HTTPException(status_code=400, detail="doc_metadata_json must be a JSON object")

    rule = ProcessRuleConfig.model_validate(rule_dict)
    rule_row = KBProcessRule(
        kb_id=kb.id,
        mode=mode if mode in ("automatic", "custom") else "automatic",
        rules_json=rule.model_dump(),
        created_by=current_user.id,
    )
    db.add(rule_row)
    db.flush()

    max_pos = (
        db.query(KBDocument)
        .filter(KBDocument.kb_id == kb.id)
        .count()
    )
    storage = LocalBlobStorage()
    batch_id = new_id("batch")
    created_docs: list[KBDocument] = []
    selected_form = doc_form or kb.chunk_structure or IndexStructureType.PARAGRAPH_INDEX

    for idx, upload in enumerate(files, start=1):
        raw_bytes = await upload.read()
        orig_name = upload.filename or f"document_{idx}.txt"
        try:
            admit = validate_and_admit_file(filename=orig_name, content=raw_bytes)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"File '{orig_name}' rejected: {exc}",
            ) from exc

        storage_key, sha256 = storage.save(kb_id=kb.id, filename=admit.filename, content=raw_bytes)
        mime = upload.content_type or mimetypes.guess_type(admit.filename)[0] or "application/octet-stream"
        uf = KBUploadFile(
            kb_id=kb.id,
            uploaded_by=current_user.id,
            filename=admit.filename,
            mime_type=mime,
            byte_size=admit.byte_size,
            sha256=sha256,
            storage_key=storage_key,
            scan_status=admit.scan_verdict.status,
            scan_summary_json={
                "reason": admit.scan_verdict.detail,
                "provider": admit.scan_verdict.scanner,
                "cached": admit.scan_verdict.cached,
                "extension": admit.extension,
            },
        )
        db.add(uf)
        db.flush()

        doc_meta = {
            "source_filename": admit.filename,
            "file_extension": admit.extension,
            "sensitivity": target_sensitivity,
            **extra_meta,
        }
        kb_doc = KBDocument(
            kb_id=kb.id,
            position=max_pos + idx,
            data_source_type="upload_file",
            upload_file_id=uf.id,
            process_rule_id=rule_row.id,
            batch_id=batch_id,
            name=Path(admit.filename).name[:250],
            doc_form=selected_form,
            doc_language=doc_language,
            doc_metadata_json=doc_meta,
            indexing_status="waiting",
            status_stage_timestamps_json={"waiting": utcnow().isoformat()},
            created_by=current_user.id,
        )
        db.add(kb_doc)
        db.flush()

        reg = register_resource(
            db,
            owner_user_id=kb.owner_user_id,
            external_id=kb_doc.id,
            resource_type="kb_document",
            title=kb_doc.name,
            sensitivity=target_sensitivity,
            external_untrusted_source=False,
        )
        kb_doc.resource_registry_id = reg.id
        mirror_kb_rebac_tuples_to_document(db, kb_id=kb.id, doc_id=kb_doc.id)
        created_docs.append(kb_doc)

    db.commit()

    results: list[KBDocumentResponse] = []
    for doc in created_docs:
        if run_sync:
            await run_document_indexing_async(db, document_id=doc.id)
            db.refresh(doc)
        else:
            schedule_document_indexing(doc.id)
        results.append(_serialize_doc(db, kb, doc))
    return results


@router.get("/bases/{kb_id}/documents/{doc_id}", response_model=KBDocumentResponse)
def get_kb_document(
    kb_id: str,
    doc_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    kb, _ = _require_kb_access(db, current_user, kb_id, required_relation="viewer")
    doc = _require_doc_access(db, current_user, kb, doc_id, required_relation="viewer")
    return _serialize_doc(db, kb, doc)


@router.delete("/bases/{kb_id}/documents/{doc_id}")
def delete_document_route(
    kb_id: str,
    doc_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    kb, _ = _require_kb_access(db, current_user, kb_id, required_relation="editor")
    doc = _require_doc_access(db, current_user, kb, doc_id, required_relation="editor")
    cancel_document_indexing(doc.id)
    delete_kb_document(db, kb=kb, kb_doc=doc)
    return {"deleted": True, "document_id": doc_id}


@router.patch("/bases/{kb_id}/documents/{doc_id}/status/{action}", response_model=KBDocumentResponse)
def update_document_status(
    kb_id: str,
    doc_id: str,
    action: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    kb, _ = _require_kb_access(db, current_user, kb_id, required_relation="editor")
    doc = _require_doc_access(db, current_user, kb, doc_id, required_relation="editor")
    act = action.strip().lower()
    if act == "enable":
        doc.enabled = True
        doc.archived = False
    elif act == "disable":
        doc.enabled = False
    elif act == "archive":
        doc.archived = True
        doc.enabled = False
    elif act == "unarchive":
        doc.archived = False
    else:
        raise HTTPException(status_code=400, detail=f"Unsupported document status action '{action}'")
    db.commit()
    db.refresh(doc)
    return _serialize_doc(db, kb, doc)


@router.post("/bases/{kb_id}/documents/{doc_id}/pause", response_model=KBDocumentResponse)
def pause_document_indexing(
    kb_id: str,
    doc_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    kb, _ = _require_kb_access(db, current_user, kb_id, required_relation="editor")
    doc = _require_doc_access(db, current_user, kb, doc_id, required_relation="editor")
    cancel_document_indexing(doc.id)
    if doc.indexing_status not in ("completed", "archived"):
        doc.indexing_status = "paused"
        doc.locked_until = None
        db.commit()
        db.refresh(doc)
    return _serialize_doc(db, kb, doc)


@router.post("/bases/{kb_id}/documents/{doc_id}/resume", response_model=KBDocumentResponse)
async def resume_document_indexing(
    kb_id: str,
    doc_id: str,
    run_sync: bool = Query(default=False),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    kb, _ = _require_kb_access(db, current_user, kb_id, required_relation="editor")
    doc = _require_doc_access(db, current_user, kb, doc_id, required_relation="editor")
    if doc.indexing_status == "paused":
        doc.indexing_status = "waiting"
        doc.error_message = None
        db.commit()
        if run_sync:
            await run_document_indexing_async(db, document_id=doc.id)
        else:
            schedule_document_indexing(doc.id)
        db.refresh(doc)
    return _serialize_doc(db, kb, doc)


@router.post("/bases/{kb_id}/documents/{doc_id}/retry", response_model=KBDocumentResponse)
async def retry_document_indexing(
    kb_id: str,
    doc_id: str,
    run_sync: bool = Query(default=True),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    kb, _ = _require_kb_access(db, current_user, kb_id, required_relation="editor")
    doc = _require_doc_access(db, current_user, kb, doc_id, required_relation="editor")

    # Clean partial vectors/segments before clean retry
    old_segs = db.query(KBDocumentSegment).filter(KBDocumentSegment.document_id == doc.id).all()
    if old_segs:
        node_ids = []
        for s in old_segs:
            node_ids.extend(_collect_segment_node_ids(db, s))
        if node_ids:
            JiebaKeywordIndex(session=db, kb_id=kb.id).delete_node_ids(node_ids)
        get_vector_store(kb_id=kb.id, dimension=kb.embedding_dimension, session=db).delete_by_document_id(doc.id)
        for s in old_segs:
            db.delete(s)
        db.flush()

    doc.indexing_status = "waiting"
    doc.error_message = None
    doc.locked_until = None
    db.commit()
    if run_sync:
        await run_document_indexing_async(db, document_id=doc.id)
    else:
        schedule_document_indexing(doc.id)
    db.refresh(doc)
    return _serialize_doc(db, kb, doc)


@router.post("/bases/{kb_id}/sync-google", response_model=list[KBDocumentResponse])
async def sync_google_workspace_to_kb(
    kb_id: str,
    payload: SyncGoogleKBRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    kb, _ = _require_kb_access(db, current_user, kb_id, required_relation="editor")

    rule_row = KBProcessRule(
        kb_id=kb.id,
        mode=payload.mode,
        rules_json=payload.process_rule.model_dump(),
        created_by=current_user.id,
    )
    db.add(rule_row)
    db.flush()

    base_pos = db.query(KBDocument).filter(KBDocument.kb_id == kb.id).count()
    batch_id = new_id("gbatch")
    created_docs: list[KBDocument] = []

    for idx, item in enumerate(payload.items, start=1):
        sens = item.sensitivity or kb.default_sensitivity or "internal"
        _assert_sensitivity_within_role(db, current_user, sens)
        untrusted = (
            item.external_untrusted_source
            if item.external_untrusted_source is not None
            else (item.source_type == "gmail_thread")
        )
        # Verify caller has viewer permission on source Google resource; register if importing by ID
        if item.source_type in ("google_doc", "google_sheet"):
            existing_reg = resolve_resource_record(
                db,
                object_type=item.source_type,
                object_id=item.external_id,
                user_id=current_user.id,
            )
            if existing_reg is None:
                register_resource(
                    db,
                    owner_user_id=current_user.id,
                    external_id=item.external_id,
                    resource_type=item.source_type,
                    title=(item.title or f"{item.source_type}:{item.external_id}")[:250],
                    sensitivity=sens,
                    external_untrusted_source=untrusted,
                    web_view_link=item.web_view_link,
                )
            else:
                src_acc = resolve_access(
                    db,
                    user=current_user,
                    required_relation="viewer",
                    object_type=item.source_type,
                    object_id=item.external_id,
                )
                if not src_acc.allowed:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail=src_acc.explanation or f"Access denied to source {item.source_type} '{item.external_id}'",
                    )

        doc = KBDocument(
            kb_id=kb.id,
            position=base_pos + idx,
            data_source_type=item.source_type,
            source_external_id=item.external_id,
            process_rule_id=rule_row.id,
            batch_id=batch_id,
            name=(item.title or f"{item.source_type}:{item.external_id}")[:250],
            doc_form=payload.doc_form or kb.chunk_structure or IndexStructureType.PARAGRAPH_INDEX,
            doc_language=payload.doc_language,
            doc_metadata_json={
                "source_type": item.source_type,
                "source_external_id": item.external_id,
                "sensitivity": sens,
            },
            indexing_status="waiting",
            status_stage_timestamps_json={"waiting": utcnow().isoformat()},
            created_by=current_user.id,
        )
        db.add(doc)
        db.flush()

        reg = register_resource(
            db,
            owner_user_id=kb.owner_user_id,
            external_id=doc.id,
            resource_type="kb_document",
            title=doc.name,
            sensitivity=sens,
            external_untrusted_source=untrusted,
            web_view_link=item.web_view_link,
        )
        doc.resource_registry_id = reg.id
        mirror_kb_rebac_tuples_to_document(db, kb_id=kb.id, doc_id=doc.id)
        created_docs.append(doc)

    db.commit()

    results: list[KBDocumentResponse] = []
    for doc in created_docs:
        if payload.run_sync:
            try:
                await run_document_indexing_async(db, document_id=doc.id)
            except PermissionError as exc:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
            db.refresh(doc)
        else:
            schedule_document_indexing(doc.id)
        results.append(_serialize_doc(db, kb, doc))
    return results


# ---------------------------------------------------------------------------
# Segment & Child Chunk Management
# ---------------------------------------------------------------------------


@router.get("/bases/{kb_id}/documents/{doc_id}/segments", response_model=list[KBSegmentResponse])
def list_document_segments(
    kb_id: str,
    doc_id: str,
    q: Optional[str] = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    kb, _ = _require_kb_access(db, current_user, kb_id, required_relation="viewer")
    doc = _require_doc_access(db, current_user, kb, doc_id, required_relation="viewer")
    query = db.query(KBDocumentSegment).filter(KBDocumentSegment.document_id == doc.id)
    if q and q.strip():
        needle = f"%{q.strip()}%"
        query = query.filter(KBDocumentSegment.content.ilike(needle))
    segs = query.order_by(KBDocumentSegment.position.asc()).all()
    if not segs:
        return []
    from collections import defaultdict

    seg_ids = [s.id for s in segs]
    summaries_by_seg: dict[str, str] = {}
    for srow in (
        db.query(KBSegmentSummary)
        .filter(KBSegmentSummary.segment_id.in_(seg_ids), KBSegmentSummary.enabled.is_(True))
        .all()
    ):
        summaries_by_seg.setdefault(srow.segment_id, srow.summary_content)

    children_by_seg: dict[str, list[KBChildChunk]] = defaultdict(list)
    for child in (
        db.query(KBChildChunk)
        .filter(KBChildChunk.segment_id.in_(seg_ids))
        .order_by(KBChildChunk.position.asc())
        .all()
    ):
        children_by_seg[child.segment_id].append(child)

    return [
        _format_segment(
            s,
            summary_content=summaries_by_seg.get(s.id),
            children=children_by_seg[s.id],
        )
        for s in segs
    ]


@router.post("/bases/{kb_id}/documents/{doc_id}/segments", response_model=KBSegmentResponse, status_code=status.HTTP_201_CREATED)
async def create_document_segment(
    kb_id: str,
    doc_id: str,
    payload: KBSegmentCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    kb, _ = _require_kb_access(db, current_user, kb_id, required_relation="editor")
    doc = _require_doc_access(db, current_user, kb, doc_id, required_relation="editor")

    combined = f"{payload.content}\n{payload.answer}" if payload.answer else payload.content
    sec_scan = inspect_untrusted_text(combined, source_label=f"kb:{doc.name}:manual_segment")
    reg = db.get(ResourceRegistry, doc.resource_registry_id) if doc.resource_registry_id else None
    if reg is not None:
        if SENSITIVITY_RANK.get(sec_scan["recommended_sensitivity"], 1) > SENSITIVITY_RANK.get(reg.sensitivity, 1):
            reg.sensitivity = sec_scan["recommended_sensitivity"]
        if sec_scan["is_injection_suspect"]:
            reg.external_untrusted_source = True

    next_pos = db.query(KBDocumentSegment).filter(KBDocumentSegment.document_id == doc.id).count() + 1
    wc, tok = calculate_segment_token_counts(payload.content, payload.answer)
    keywords = (
        payload.keywords
        if payload.keywords is not None
        else JiebaKeywordTableHandler.extract_keywords(combined, max_keywords=10)
    )
    seg = KBDocumentSegment(
        kb_id=kb.id,
        document_id=doc.id,
        position=next_pos,
        content=payload.content.strip(),
        answer=payload.answer.strip() if payload.answer else None,
        word_count=wc,
        tokens=tok,
        keywords_json=keywords,
        index_node_id=str(uuid.uuid4()),
        index_node_hash=text_sha256(combined),
        enabled=payload.enabled,
        status="completed",
        security_flags_json={
            "recommended_sensitivity": sec_scan["recommended_sensitivity"],
            "is_injection_suspect": bool(sec_scan["is_injection_suspect"]),
            "taint_tags": list(sec_scan["taint_tags"]),
            "pii_detected": bool(sec_scan["pii_detected"]),
        },
        created_by=current_user.id,
    )
    db.add(seg)
    db.flush()
    await _index_segment_async(db, kb=kb, kb_doc=doc, seg=seg)
    _refresh_doc_totals(db, doc)
    db.commit()
    db.refresh(seg)
    return _serialize_segment(db, seg)


@router.patch("/bases/{kb_id}/documents/{doc_id}/segments/{seg_id}", response_model=KBSegmentResponse)
async def update_document_segment(
    kb_id: str,
    doc_id: str,
    seg_id: str,
    payload: KBSegmentUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    kb, _ = _require_kb_access(db, current_user, kb_id, required_relation="editor")
    doc = _require_doc_access(db, current_user, kb, doc_id, required_relation="editor")
    seg = (
        db.query(KBDocumentSegment)
        .filter(KBDocumentSegment.id == seg_id, KBDocumentSegment.document_id == doc.id)
        .first()
    )
    if seg is None:
        raise HTTPException(status_code=404, detail="Segment not found")

    _remove_segment_indexes(db, kb=kb, seg=seg)
    if payload.content is not None:
        seg.content = payload.content.strip()
    if payload.answer is not None:
        seg.answer = payload.answer.strip() or None
    if payload.enabled is not None:
        seg.enabled = payload.enabled

    combined = f"{seg.content}\n{seg.answer}" if seg.answer else seg.content
    sec_scan = inspect_untrusted_text(combined, source_label=f"kb:{doc.name}:segment:{seg.id}")
    seg.security_flags_json = {
        "recommended_sensitivity": sec_scan["recommended_sensitivity"],
        "is_injection_suspect": bool(sec_scan["is_injection_suspect"]),
        "taint_tags": list(sec_scan["taint_tags"]),
        "pii_detected": bool(sec_scan["pii_detected"]),
    }
    wc, tok = calculate_segment_token_counts(seg.content, seg.answer)
    seg.word_count = wc
    seg.tokens = tok
    seg.index_node_hash = text_sha256(combined)
    if payload.keywords is not None:
        seg.keywords_json = payload.keywords
    elif payload.content is not None or payload.answer is not None:
        seg.keywords_json = JiebaKeywordTableHandler.extract_keywords(combined, max_keywords=10)

    db.flush()
    await _index_segment_async(db, kb=kb, kb_doc=doc, seg=seg)
    _refresh_doc_totals(db, doc)
    db.commit()
    db.refresh(seg)
    return _serialize_segment(db, seg)


@router.delete("/bases/{kb_id}/documents/{doc_id}/segments/{seg_id}")
def delete_document_segment(
    kb_id: str,
    doc_id: str,
    seg_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    kb, _ = _require_kb_access(db, current_user, kb_id, required_relation="editor")
    doc = _require_doc_access(db, current_user, kb, doc_id, required_relation="editor")
    seg = (
        db.query(KBDocumentSegment)
        .filter(KBDocumentSegment.id == seg_id, KBDocumentSegment.document_id == doc.id)
        .first()
    )
    if seg is None:
        raise HTTPException(status_code=404, detail="Segment not found")

    _remove_segment_indexes(db, kb=kb, seg=seg)
    db.delete(seg)
    db.flush()
    _refresh_doc_totals(db, doc)
    db.commit()
    return {"deleted": True, "segment_id": seg_id}


@router.get(
    "/bases/{kb_id}/documents/{doc_id}/segments/{seg_id}/child-chunks",
    response_model=list[KBChildChunkResponse],
)
def list_segment_child_chunks(
    kb_id: str,
    doc_id: str,
    seg_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    kb, _ = _require_kb_access(db, current_user, kb_id, required_relation="viewer")
    doc = _require_doc_access(db, current_user, kb, doc_id, required_relation="viewer")
    rows = (
        db.query(KBChildChunk)
        .filter(KBChildChunk.document_id == doc.id, KBChildChunk.segment_id == seg_id)
        .order_by(KBChildChunk.position.asc())
        .all()
    )
    return [
        KBChildChunkResponse(
            id=c.id,
            kb_id=c.kb_id,
            document_id=c.document_id,
            segment_id=c.segment_id,
            position=c.position,
            content=c.content,
            word_count=c.word_count,
            index_node_id=c.index_node_id,
            type=c.type,
            created_at=c.created_at.isoformat(),
        )
        for c in rows
    ]


@router.post(
    "/bases/{kb_id}/documents/{doc_id}/segments/{seg_id}/child-chunks",
    response_model=KBChildChunkResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_segment_child_chunk(
    kb_id: str,
    doc_id: str,
    seg_id: str,
    payload: KBChildChunkCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    kb, _ = _require_kb_access(db, current_user, kb_id, required_relation="editor")
    doc = _require_doc_access(db, current_user, kb, doc_id, required_relation="editor")
    seg = (
        db.query(KBDocumentSegment)
        .filter(KBDocumentSegment.id == seg_id, KBDocumentSegment.document_id == doc.id)
        .first()
    )
    if seg is None:
        raise HTTPException(status_code=404, detail="Segment not found")

    next_pos = db.query(KBChildChunk).filter(KBChildChunk.segment_id == seg.id).count() + 1
    wc, _ = calculate_segment_token_counts(payload.content)
    child = KBChildChunk(
        kb_id=kb.id,
        document_id=doc.id,
        segment_id=seg.id,
        position=next_pos,
        content=payload.content.strip(),
        word_count=wc,
        index_node_id=str(uuid.uuid4()),
        index_node_hash=text_sha256(payload.content),
        type="customized",
    )
    db.add(child)
    db.flush()

    if kb.indexing_technique == "high_quality" and seg.enabled:
        reg = db.get(ResourceRegistry, doc.resource_registry_id) if doc.resource_registry_id else None
        sens = reg.sensitivity if reg is not None else kb.default_sensitivity
        emb_provider = resolve_embedding_provider(
            provider_name=kb.embedding_provider,
            model_name=kb.embedding_model,
            dimension=kb.embedding_dimension,
        )
        cache = CacheEmbedding(emb_provider, db=db)
        vecs = cache.embed_documents([child.content], session=db)
        vdb = get_vector_store(kb_id=kb.id, dimension=kb.embedding_dimension, session=db)
        vdb.create(
            [
                RagDocument(
                    page_content=child.content,
                    metadata={
                        **dict(doc.doc_metadata_json or {}),
                        "doc_id": child.index_node_id,
                        "kb_id": kb.id,
                        "document_id": doc.id,
                        "segment_id": seg.id,
                        "child_chunk_id": child.id,
                        "is_summary": False,
                        "doc_type": "text",
                        "sensitivity": sens,
                        "is_injection_suspect": bool((seg.security_flags_json or {}).get("is_injection_suspect")),
                    },
                )
            ],
            vecs,
        )

    db.commit()
    db.refresh(child)
    return KBChildChunkResponse(
        id=child.id,
        kb_id=child.kb_id,
        document_id=child.document_id,
        segment_id=child.segment_id,
        position=child.position,
        content=child.content,
        word_count=child.word_count,
        index_node_id=child.index_node_id,
        type=child.type,
        created_at=child.created_at.isoformat(),
    )


# ---------------------------------------------------------------------------
# Metadata Schema & Document Bindings
# ---------------------------------------------------------------------------


@router.get("/bases/{kb_id}/metadata", response_model=list[KBMetadataFieldResponse])
def list_kb_metadata_fields(
    kb_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    kb, _ = _require_kb_access(db, current_user, kb_id, required_relation="viewer")
    rows = db.query(KBMetadataField).filter(KBMetadataField.kb_id == kb.id).order_by(KBMetadataField.name.asc()).all()
    return [
        KBMetadataFieldResponse(
            id=r.id,
            kb_id=r.kb_id,
            name=r.name,
            type=r.type,
            created_by=r.created_by,
            created_at=r.created_at.isoformat(),
        )
        for r in rows
    ]


@router.post("/bases/{kb_id}/metadata", response_model=KBMetadataFieldResponse, status_code=status.HTTP_201_CREATED)
def create_kb_metadata_field(
    kb_id: str,
    payload: MetadataFieldCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    kb, _ = _require_kb_access(db, current_user, kb_id, required_relation="editor")
    clean_name = payload.name.strip()
    existing = (
        db.query(KBMetadataField)
        .filter(KBMetadataField.kb_id == kb.id, KBMetadataField.name == clean_name)
        .first()
    )
    if existing is not None:
        raise HTTPException(status_code=409, detail=f"Metadata field '{clean_name}' already exists")

    row = KBMetadataField(
        kb_id=kb.id,
        name=clean_name,
        type=payload.type,
        created_by=current_user.id,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return KBMetadataFieldResponse(
        id=row.id,
        kb_id=row.kb_id,
        name=row.name,
        type=row.type,
        created_by=row.created_by,
        created_at=row.created_at.isoformat(),
    )


@router.delete("/bases/{kb_id}/metadata/{field_id}")
def delete_kb_metadata_field(
    kb_id: str,
    field_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    kb, _ = _require_kb_access(db, current_user, kb_id, required_relation="editor")
    row = (
        db.query(KBMetadataField)
        .filter(KBMetadataField.id == field_id, KBMetadataField.kb_id == kb.id)
        .first()
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Metadata field not found")
    db.delete(row)
    db.commit()
    return {"deleted": True, "field_id": field_id}


@router.post("/bases/{kb_id}/documents/{doc_id}/metadata", response_model=KBDocumentResponse)
def bind_document_metadata(
    kb_id: str,
    doc_id: str,
    payload: DocMetadataBindRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    kb, _ = _require_kb_access(db, current_user, kb_id, required_relation="editor")
    doc = _require_doc_access(db, current_user, kb, doc_id, required_relation="editor")

    meta = dict(doc.doc_metadata_json or {})
    meta.update(payload.metadata)
    doc.doc_metadata_json = meta

    for field_name, val in payload.metadata.items():
        if val is None or field_name.startswith("_"):
            continue
        field_row = (
            db.query(KBMetadataField)
            .filter(KBMetadataField.kb_id == kb.id, KBMetadataField.name == field_name)
            .first()
        )
        if field_row is None:
            ftype = "number" if isinstance(val, (int, float)) and not isinstance(val, bool) else "string"
            field_row = KBMetadataField(kb_id=kb.id, name=field_name[:120], type=ftype, created_by=current_user.id)
            db.add(field_row)
            db.flush()
        exists_bind = (
            db.query(KBDocumentMetadataBinding)
            .filter(
                KBDocumentMetadataBinding.metadata_field_id == field_row.id,
                KBDocumentMetadataBinding.document_id == doc.id,
            )
            .first()
        )
        if exists_bind is None:
            db.add(KBDocumentMetadataBinding(kb_id=kb.id, metadata_field_id=field_row.id, document_id=doc.id))

    db.commit()
    db.refresh(doc)
    return _serialize_doc(db, kb, doc)


# ---------------------------------------------------------------------------
# Hit-Testing Playground (RBAC + ReBAC Scoped)
# ---------------------------------------------------------------------------


@router.post("/bases/{kb_id}/hit-testing", response_model=HitTestingResponse)
async def hit_test_knowledge_base(
    kb_id: str,
    payload: HitTestingRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    kb, _ = _require_kb_access(db, current_user, kb_id, required_relation="viewer")
    kb_cfg = RetrievalSettings.model_validate(kb.retrieval_model_json or {})
    req_cfg = payload.retrieval_model or kb_cfg

    bundle = await KnowledgeRetrievalFinalizer.retrieve_and_finalize(
        db,
        user=current_user,
        query=payload.query,
        kb_ids=[kb.id],
        routing_mode="single",
        retrieval_method=req_cfg.search_method,
        top_k=payload.top_k or req_cfg.top_k,
        score_threshold=(
            payload.score_threshold
            if payload.score_threshold is not None
            else (req_cfg.score_threshold if req_cfg.score_threshold_enabled else 0.0)
        ),
        reranking_mode=req_cfg.reranking_mode if req_cfg.reranking_enable else "weighted_score",
        reranking_model=req_cfg.reranking_model,
        weights=WeightsConfig.model_validate(req_cfg.weights.model_dump()),
        reorder_enabled=(
            payload.reorder_enabled
            if payload.reorder_enabled is not None
            else req_cfg.reorder_enabled
        ),
        metadata_filtering_mode=payload.metadata_filtering_mode or req_cfg.metadata_filtering_mode,
        manual_metadata_conditions=payload.metadata_filtering_conditions,
        record_provenance=False,
    )
    db.commit()

    return HitTestingResponse(
        query=payload.query,
        kb_id=kb.id,
        hits=[
            HitTestingHitResponse(
                position=h.position,
                kb_id=h.kb_id,
                kb_name=h.kb_name,
                document_id=h.document_id,
                document_name=h.document_name,
                segment_id=h.segment_id,
                score=h.score,
                vector_score=h.vector_score,
                keyword_score=h.keyword_score,
                fts_score=h.fts_score,
                sensitivity=h.sensitivity,
                tainted=h.tainted,
                taint_tags=h.taint_tags,
                content=h.content,
                answer=h.answer,
                summary=h.summary,
                child_chunks=h.child_chunks,
                provenance_id=h.provenance_id,
                web_view_link=h.web_view_link,
            )
            for h in bundle.hits
        ],
        filtered_out_security_count=bundle.filtered_out_security_count,
        any_tainted=bundle.any_tainted,
        max_sensitivity=bundle.max_sensitivity,
        metadata_filter_applied=bundle.metadata_filter_applied,
        metadata_conditions=bundle.metadata_conditions,
        latency_ms=bundle.latency_ms,
    )
