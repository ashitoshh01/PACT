from __future__ import annotations

import asyncio
from datetime import timedelta
import logging
from pathlib import Path
import tempfile
from typing import Any, Optional
import uuid

from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.models.common import utcnow
from app.models.knowledge import (
    KBChildChunk,
    KBDocument,
    KBDocumentMetadataBinding,
    KBDocumentSegment,
    KBMetadataField,
    KBProcessRule,
    KBUploadFile,
    KnowledgeBase,
)
from app.models.rebac import RebacTuple, ResourceRegistry
from app.models.security import AuditLog, Event, Notification
from app.models.user import User
from app.rag.cleaner import CleanProcessor
from app.rag.embedding import CacheEmbedding, resolve_embedding_provider
from app.rag.embedding.token_counter import calculate_segment_token_counts, calculate_tokens
from app.rag.extractor import ExtractProcessor
from app.rag.index_processor import IndexProcessorFactory, QAIndexProcessor, text_sha256
from app.rag.keyword import JiebaKeywordIndex, JiebaKeywordTableHandler
from app.rag.models import (
    IndexStructureType,
    IndexTechniqueType,
    ProcessRuleConfig,
    RagDocument,
    SummaryIndexSetting,
)
from app.rag.storage import LocalBlobStorage
from app.rag.summaries import SummaryIndexService
from app.rag.vdb import get_vector_store
from app.security.data_inspector import inspect_outbound_payload, inspect_untrusted_text
from app.security.gateway import execute_gateway_tool_async
from app.security.rbac import SENSITIVITY_RANK
from app.security.rebac import ensure_rebac_tuple, register_resource
from app.services.event_service import broadcaster

logger = logging.getLogger(__name__)
_INDEXING_TASKS: dict[str, asyncio.Task] = {}


def _emit_kb_event(
    db: Session,
    *,
    user_id: str,
    event_type: str,
    title: str,
    message: str,
    severity: str = "info",
    status: str = "OK",
    metadata: Optional[dict[str, Any]] = None,
    notify: bool = False,
) -> None:
    payload = {
        "event_id": f"evt_{uuid.uuid4().hex[:12]}",
        "task_id": "",
        "environment": "protected",
        "type": event_type,
        "severity": severity,
        "status": status,
        "title": title,
        "message": message,
        "action_id": None,
        "decision_id": None,
        "metadata": metadata or {},
        "timestamp": utcnow().isoformat(),
    }
    if notify:
        db.add(
            Notification(
                user_id=user_id,
                task_id=None,
                event_id=None,
                title=title[:200],
                message=message,
                severity=severity,
            )
        )
        db.flush()
    try:
        broadcaster.publish_user_event(user_id, payload)
    except Exception:
        pass


def _scan_text_security(
    text: str,
    *,
    raw_text: str | None = None,
    answer: str | None = None,
) -> dict[str, Any]:
    """Run PACT DataInspector over extracted/chunked text and raw unstripped text."""
    combined_clean = f"{text}\n{answer}" if answer else text
    inj_clean = inspect_untrusted_text(combined_clean)
    inj_raw = inspect_untrusted_text(raw_text) if raw_text and raw_text != combined_clean else {"tainted": False, "signals": []}
    dlp_clean = inspect_outbound_payload("", combined_clean)
    dlp_raw = inspect_outbound_payload("", raw_text) if raw_text and raw_text != combined_clean else {"has_sensitive_data": False, "findings": [], "detected_sensitivity": "internal", "obfuscation_detected": False}

    taint_tags = list(dict.fromkeys([*(inj_clean.get("signals") or []), *(inj_raw.get("signals") or [])]))
    pii_findings = list(dict.fromkeys([*(dlp_clean.get("findings") or []), *(dlp_raw.get("findings") or [])]))
    has_zw = CleanProcessor.has_zero_width(raw_text or "") or CleanProcessor.has_zero_width(combined_clean)
    if has_zw and "ZERO_WIDTH_CHARS" not in taint_tags and taint_tags:
        taint_tags.append("ZERO_WIDTH_OBFUSCATION")

    sens = dlp_clean.get("detected_sensitivity", "internal")
    raw_sens = dlp_raw.get("detected_sensitivity", "internal")
    if SENSITIVITY_RANK.get(raw_sens, 1) > SENSITIVITY_RANK.get(sens, 1):
        sens = raw_sens

    is_injection = bool(inj_clean.get("tainted") or inj_raw.get("tainted"))
    return {
        "is_injection_suspect": is_injection,
        "taint_tags": taint_tags,
        "pii_detected": pii_findings,
        "zero_width_detected": has_zw,
        "matched_rules": list(dict.fromkeys([*taint_tags, *pii_findings])),
        "detected_sensitivity": sens,
    }


def _extract_documents_for_kb_doc(
    db: Session,
    *,
    kb_doc: KBDocument,
    storage: LocalBlobStorage,
    access_token: str = "",
    preloaded_payload: dict[str, Any] | None = None,
) -> list[RagDocument]:
    if kb_doc.data_source_type == "upload_file":
        if not kb_doc.upload_file_id:
            raise ValueError(f"KBDocument '{kb_doc.id}' has no upload_file_id.")
        upload = db.get(KBUploadFile, kb_doc.upload_file_id)
        if upload is None:
            raise ValueError(f"UploadFile '{kb_doc.upload_file_id}' not found.")
        raw_bytes = storage.load(upload.storage_key)
        suffix = Path(upload.filename).suffix.lower()
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir) / f"source{suffix}"
            tmp_path.write_bytes(raw_bytes)
            return ExtractProcessor.extract_from_file(str(tmp_path))
    return ExtractProcessor.extract_from_google(
        source_type=kb_doc.data_source_type,
        external_id=kb_doc.source_external_id or kb_doc.name,
        access_token=access_token,
        preloaded_payload=preloaded_payload,
    )


def estimate_indexing(
    *,
    file_path: str | None = None,
    filename: str | None = None,
    content: bytes | None = None,
    doc_form: str = IndexStructureType.PARAGRAPH_INDEX,
    process_rule: ProcessRuleConfig | None = None,
    mode: str = "automatic",
    doc_language: str = "English",
) -> dict[str, Any]:
    """Run Dify extraction + chunking preview without persisting vectors."""
    rule = process_rule or ProcessRuleConfig()
    if file_path:
        extracted = ExtractProcessor.extract_from_file(file_path)
    elif content is not None and filename:
        suffix = Path(filename).suffix.lower()
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir) / f"preview{suffix}"
            tmp_path.write_bytes(content)
            extracted = ExtractProcessor.extract_from_file(str(tmp_path))
    else:
        raise ValueError("Either file_path or (filename, content) is required for indexing estimate.")

    processor = IndexProcessorFactory.create(doc_form)
    preview_nodes = processor.transform(
        extracted,
        process_rule=rule,
        mode=mode,
        doc_language=doc_language,
        preview=True,
    )
    all_nodes = processor.transform(
        extracted,
        process_rule=rule,
        mode=mode,
        doc_language=doc_language,
        preview=False,
    )

    total_tokens = sum(
        calculate_segment_token_counts(n.page_content, n.answer)[1] for n in all_nodes
    )
    total_words = sum(
        calculate_segment_token_counts(n.page_content, n.answer)[0] for n in all_nodes
    )
    preview_items = []
    for idx, node in enumerate(preview_nodes[:10], start=1):
        wc, tok = calculate_segment_token_counts(node.page_content, node.answer)
        preview_items.append(
            {
                "position": idx,
                "content": node.page_content,
                "answer": node.answer,
                "word_count": wc,
                "tokens": tok,
                "child_chunks": [
                    {"position": c_idx, "content": c.page_content}
                    for c_idx, c in enumerate(node.children or [], start=1)
                ],
            }
        )
    return {
        "total_segments": len(all_nodes),
        "total_words": total_words,
        "total_tokens": total_tokens,
        "chunk_structure": doc_form,
        "preview": preview_items,
    }


def _sync_document_metadata_bindings(
    db: Session,
    *,
    kb: KnowledgeBase,
    kb_doc: KBDocument,
    user_id: str,
) -> None:
    meta = dict(kb_doc.doc_metadata_json or {})
    for field_name, val in meta.items():
        if val is None or field_name.startswith("_"):
            continue
        if isinstance(val, bool):
            continue
        if isinstance(val, (int, float)):
            ftype = "number"
        elif field_name.endswith("_date") or field_name in ("effective_date", "created_date", "renewal_date"):
            ftype = "time"
        else:
            ftype = "string"

        field_row = (
            db.query(KBMetadataField)
            .filter(KBMetadataField.kb_id == kb.id, KBMetadataField.name == field_name)
            .first()
        )
        if field_row is None:
            field_row = KBMetadataField(
                kb_id=kb.id,
                name=field_name[:120],
                type=ftype,
                created_by=user_id,
            )
            db.add(field_row)
            db.flush()

        existing_bind = (
            db.query(KBDocumentMetadataBinding)
            .filter(
                KBDocumentMetadataBinding.metadata_field_id == field_row.id,
                KBDocumentMetadataBinding.document_id == kb_doc.id,
            )
            .first()
        )
        if existing_bind is None:
            db.add(
                KBDocumentMetadataBinding(
                    kb_id=kb.id,
                    metadata_field_id=field_row.id,
                    document_id=kb_doc.id,
                )
            )
    db.flush()


async def fetch_google_source_via_gateway_async(
    db: Session,
    *,
    user: User,
    source_type: str,
    external_id: str,
    actor_id: str = "system:kb_ingestion",
) -> dict[str, Any]:
    """Fetch Google Docs/Sheets/Gmail content strictly through PactGateway and ProtectedToolExecutor."""
    if source_type == "google_doc":
        tool_name, res_type, args = "docs.read_doc", "google_doc", {"document_id": external_id}
    elif source_type == "google_sheet":
        tool_name, res_type, args = (
            "sheets.read_range",
            "google_sheet",
            {"spreadsheet_id": external_id, "range": "A1:Z200"},
        )
    elif source_type == "gmail_thread":
        tool_name, res_type, args = "gmail.read_thread", "gmail_thread", {"thread_id": external_id}
    else:
        raise ValueError(f"Unsupported Google source_type '{source_type}'.")

    result, _, _ = await execute_gateway_tool_async(
        db,
        user=user,
        actor_id=actor_id,
        task_title=f"KB Google Ingestion ({source_type})",
        task_prompt=f"Ingest {source_type} {external_id} into PACT knowledge base.",
        scenario_type="kb_ingestion",
        tool_name=tool_name,
        operation="read",
        resource_type=res_type,
        resource_id=external_id,
        arguments=args,
    )
    return result


async def run_document_indexing_async(
    db: Session,
    *,
    document_id: str,
    access_token: str = "",
    preloaded_payload: dict[str, Any] | None = None,
) -> KBDocument:
    """Execute full Dify RAG extraction -> cleaning -> splitting -> DataInspector -> embedding -> VDB load."""
    kb_doc = db.get(KBDocument, document_id)
    if kb_doc is None:
        raise ValueError(f"KBDocument '{document_id}' not found.")
    kb = db.get(KnowledgeBase, kb_doc.kb_id)
    if kb is None:
        raise ValueError(f"KnowledgeBase '{kb_doc.kb_id}' not found.")

    if kb_doc.archived or kb_doc.indexing_status == "paused":
        return kb_doc

    now = utcnow()
    if kb_doc.locked_until and kb_doc.locked_until > now and kb_doc.indexing_status == "indexing":
        return kb_doc

    kb_doc.locked_until = now + timedelta(minutes=10)
    kb_doc.indexing_status = "parsing"
    kb_doc.error_message = None
    stages = dict(kb_doc.status_stage_timestamps_json or {})
    stages["parsing"] = now.isoformat()
    kb_doc.status_stage_timestamps_json = stages
    db.commit()

    _emit_kb_event(
        db,
        user_id=kb.owner_user_id,
        event_type="knowledge.indexing_progress",
        title=f"Indexing started: {kb_doc.name}",
        message=f"Parsing '{kb_doc.name}' for Knowledge Base '{kb.name}'.",
        status="PARSING",
        metadata={"kb_id": kb.id, "document_id": kb_doc.id, "stage": "parsing"},
    )

    storage = LocalBlobStorage()
    try:
        # 1. Extract raw documents (Google sources must go through PactGateway + ProtectedToolExecutor)
        if kb_doc.data_source_type != "upload_file" and preloaded_payload is None and not access_token:
            actor_user = db.get(User, kb_doc.created_by or kb.owner_user_id)
            if actor_user is None:
                raise ValueError("Cannot authorize Google KB ingestion: triggering user no longer exists.")
            preloaded_payload = await fetch_google_source_via_gateway_async(
                db,
                user=actor_user,
                source_type=kb_doc.data_source_type,
                external_id=kb_doc.source_external_id or kb_doc.name,
            )
        extracted_docs = _extract_documents_for_kb_doc(
            db,
            kb_doc=kb_doc,
            storage=storage,
            access_token=access_token,
            preloaded_payload=preloaded_payload,
        )
        if not extracted_docs:
            raise ValueError(f"No extractable text found in '{kb_doc.name}'.")

        raw_joined = "\n\n".join(d.page_content for d in extracted_docs if d.page_content)

        # 2. Clean + Split according to KBProcessRule
        kb_doc.indexing_status = "splitting"
        stages["splitting"] = utcnow().isoformat()
        kb_doc.status_stage_timestamps_json = stages
        db.commit()

        proc_rule_row = db.get(KBProcessRule, kb_doc.process_rule_id) if kb_doc.process_rule_id else None
        rule_mode = proc_rule_row.mode if proc_rule_row else "automatic"
        rule_cfg = (
            ProcessRuleConfig.model_validate(proc_rule_row.rules_json)
            if proc_rule_row and proc_rule_row.rules_json
            else ProcessRuleConfig()
        )

        processor = IndexProcessorFactory.create(kb_doc.doc_form)
        if isinstance(processor, QAIndexProcessor):
            transformed = await processor.transform_async(
                extracted_docs,
                process_rule=rule_cfg,
                mode=rule_mode,
                doc_language=kb_doc.doc_language,
                preview=False,
            )
        else:
            transformed = processor.transform(
                extracted_docs,
                process_rule=rule_cfg,
                mode=rule_mode,
                doc_language=kb_doc.doc_language,
                preview=False,
            )

        if not transformed:
            raise ValueError(f"Splitting produced zero segments for '{kb_doc.name}'.")

        # Remove prior segments/vectors if re-indexing / retrying
        existing_segs = (
            db.query(KBDocumentSegment)
            .filter(KBDocumentSegment.document_id == kb_doc.id)
            .all()
        )
        if existing_segs:
            old_node_ids = [s.index_node_id for s in existing_segs]
            JiebaKeywordIndex(session=db, kb_id=kb.id).delete_node_ids(old_node_ids)
            get_vector_store(kb_id=kb.id, dimension=kb.embedding_dimension, session=db).delete_by_document_id(
                kb_doc.id
            )
            for s in existing_segs:
                db.delete(s)
            db.flush()

        # 3. DataInspector scan on raw + every segment + every child chunk
        doc_sec = _scan_text_security(raw_joined, raw_text=raw_joined)
        highest_sensitivity = str(
            (kb_doc.doc_metadata_json or {}).get("sensitivity") or kb.default_sensitivity or "internal"
        )
        if SENSITIVITY_RANK.get(doc_sec["detected_sensitivity"], 1) > SENSITIVITY_RANK.get(highest_sensitivity, 1):
            highest_sensitivity = doc_sec["detected_sensitivity"]

        any_injection_suspect = bool(doc_sec["is_injection_suspect"])
        kw_handler = JiebaKeywordTableHandler()
        created_segments: list[KBDocumentSegment] = []
        vec_docs: list[RagDocument] = []
        vec_texts: list[str] = []
        total_words = 0
        total_tokens = 0

        doc_meta_for_vec = dict(kb_doc.doc_metadata_json or {})
        doc_meta_for_vec["kb_id"] = kb.id
        doc_meta_for_vec["document_id"] = kb_doc.id
        doc_meta_for_vec["document_name"] = kb_doc.name

        for pos, node in enumerate(transformed, start=1):
            seg_raw = node.metadata.get("raw_content_unstripped")
            seg_sec = _scan_text_security(
                node.page_content,
                raw_text=seg_raw if isinstance(seg_raw, str) else None,
                answer=node.answer,
            )
            if seg_sec["is_injection_suspect"]:
                any_injection_suspect = True
            if SENSITIVITY_RANK.get(seg_sec["detected_sensitivity"], 1) > SENSITIVITY_RANK.get(
                highest_sensitivity, 1
            ):
                highest_sensitivity = seg_sec["detected_sensitivity"]

            wc, tok = calculate_segment_token_counts(node.page_content, node.answer)
            total_words += wc
            total_tokens += tok
            kws = sorted(kw_handler.extract_keywords(node.page_content, max_keywords_per_chunk=10))
            node_id = str(node.metadata.get("doc_id") or uuid.uuid4())
            node_hash = str(node.metadata.get("doc_hash") or text_sha256(node.page_content))

            seg = KBDocumentSegment(
                kb_id=kb.id,
                document_id=kb_doc.id,
                position=pos,
                content=node.page_content,
                answer=node.answer,
                word_count=wc,
                tokens=tok,
                keywords_json=kws,
                index_node_id=node_id,
                index_node_hash=node_hash,
                enabled=True,
                status="completed",
                security_flags_json=seg_sec,
                created_by=kb_doc.created_by,
            )
            db.add(seg)
            db.flush()
            created_segments.append(seg)

            if kb_doc.doc_form == IndexStructureType.PARENT_CHILD_INDEX and node.children:
                for c_pos, child in enumerate(node.children, start=1):
                    c_sec = _scan_text_security(child.page_content)
                    if c_sec["is_injection_suspect"]:
                        any_injection_suspect = True
                    if SENSITIVITY_RANK.get(c_sec["detected_sensitivity"], 1) > SENSITIVITY_RANK.get(
                        highest_sensitivity, 1
                    ):
                        highest_sensitivity = c_sec["detected_sensitivity"]

                    c_node_id = str(child.metadata.get("doc_id") or uuid.uuid4())
                    c_hash = str(child.metadata.get("doc_hash") or text_sha256(child.page_content))
                    c_wc = calculate_segment_token_counts(child.page_content)[0]
                    db.add(
                        KBChildChunk(
                            kb_id=kb.id,
                            document_id=kb_doc.id,
                            segment_id=seg.id,
                            position=c_pos,
                            content=child.page_content,
                            word_count=c_wc,
                            index_node_id=c_node_id,
                            index_node_hash=c_hash,
                            type=rule_mode,
                        )
                    )
                    if kb.indexing_technique == IndexTechniqueType.HIGH_QUALITY:
                        vec_texts.append(child.page_content)
                        vec_docs.append(
                            RagDocument(
                                page_content=child.page_content,
                                metadata={
                                    **doc_meta_for_vec,
                                    "doc_id": c_node_id,
                                    "segment_id": seg.id,
                                    "parent_doc_id": node_id,
                                    "is_summary": False,
                                    "doc_type": "text",
                                    "sensitivity": highest_sensitivity,
                                    "is_injection_suspect": bool(seg_sec["is_injection_suspect"] or c_sec["is_injection_suspect"]),
                                },
                            )
                        )
            elif kb.indexing_technique == IndexTechniqueType.HIGH_QUALITY:
                vec_texts.append(node.page_content)
                vec_docs.append(
                    RagDocument(
                        page_content=node.page_content,
                        metadata={
                            **doc_meta_for_vec,
                            "doc_id": node_id,
                            "segment_id": seg.id,
                            "is_summary": False,
                            "doc_type": "text",
                            "sensitivity": highest_sensitivity,
                            "is_injection_suspect": bool(seg_sec["is_injection_suspect"]),
                        },
                    )
                )

        # 4. Escalate ResourceRegistry sensitivity & untrusted flags deterministically
        reg = db.get(ResourceRegistry, kb_doc.resource_registry_id) if kb_doc.resource_registry_id else None
        if reg is None:
            reg = register_resource(
                db,
                owner_user_id=kb.owner_user_id,
                external_id=kb_doc.id,
                resource_type="kb_document",
                title=kb_doc.name,
                sensitivity=highest_sensitivity,
                external_untrusted_source=(
                    any_injection_suspect or kb_doc.data_source_type != "upload_file"
                ),
            )
            kb_doc.resource_registry_id = reg.id
        mirror_kb_rebac_tuples_to_document(db, kb_id=kb.id, doc_id=kb_doc.id)

        previous_sens = reg.sensitivity
        escalated = SENSITIVITY_RANK.get(highest_sensitivity, 1) > SENSITIVITY_RANK.get(previous_sens, 1)
        if escalated:
            reg.sensitivity = highest_sensitivity
        if any_injection_suspect:
            reg.external_untrusted_source = True

        updated_doc_meta = dict(kb_doc.doc_metadata_json or {})
        updated_doc_meta["sensitivity"] = reg.sensitivity
        updated_doc_meta["is_injection_suspect"] = any_injection_suspect
        if doc_sec["taint_tags"]:
            updated_doc_meta["taint_tags"] = doc_sec["taint_tags"]
        if doc_sec["pii_detected"]:
            updated_doc_meta["pii_detected"] = doc_sec["pii_detected"]
        kb_doc.doc_metadata_json = updated_doc_meta
        _sync_document_metadata_bindings(db, kb=kb, kb_doc=kb_doc, user_id=kb_doc.created_by)

        if escalated or any_injection_suspect:
            reason_codes = []
            if escalated:
                reason_codes.append("RAG_INGESTION_SENSITIVITY_ESCALATED")
            if any_injection_suspect:
                reason_codes.append("RAG_INGESTION_INJECTION_TAINTED")
            summary_msg = (
                f"DataInspector scanned '{kb_doc.name}': "
                f"{'escalated sensitivity ' + previous_sens + ' -> ' + reg.sensitivity + '; ' if escalated else ''}"
                f"{'flagged indirect prompt-injection taint (' + ', '.join(doc_sec['taint_tags']) + ')' if any_injection_suspect else ''}"
            ).strip("; ")
            db.add(
                AuditLog(
                    user_id=kb_doc.created_by,
                    environment="protected",
                    event_type="KNOWLEDGE_SECURITY_ESCALATION",
                    actor="pact-data-inspector",
                    resource_type="kb_document",
                    resource_id=kb_doc.id,
                    decision="ALLOW",
                    risk_score=85 if any_injection_suspect else 72,
                    reason_codes=reason_codes,
                    summary=summary_msg,
                    context_json={
                        "kb_id": kb.id,
                        "document_id": kb_doc.id,
                        "previous_sensitivity": previous_sens,
                        "new_sensitivity": reg.sensitivity,
                        "taint_tags": doc_sec["taint_tags"],
                        "pii_detected": doc_sec["pii_detected"],
                    },
                )
            )
            _emit_kb_event(
                db,
                user_id=kb.owner_user_id,
                event_type="knowledge.security_escalation",
                title=f"KB Security Gate: {kb_doc.name}",
                message=summary_msg,
                severity="high" if any_injection_suspect else "medium",
                status="ESCALATED",
                metadata={
                    "kb_id": kb.id,
                    "document_id": kb_doc.id,
                    "sensitivity": reg.sensitivity,
                    "is_injection_suspect": any_injection_suspect,
                    "taint_tags": doc_sec["taint_tags"],
                },
                notify=True,
            )

        # Ensure vector metadata carries finalized escalated sensitivity
        for vd in vec_docs:
            vd.metadata["sensitivity"] = reg.sensitivity

        # 5. Indexing stage (Vectors + Jieba Keywords + Optional Summary Index)
        kb_doc.indexing_status = "indexing"
        stages["indexing"] = utcnow().isoformat()
        kb_doc.status_stage_timestamps_json = stages
        db.commit()

        if kb.indexing_technique == IndexTechniqueType.HIGH_QUALITY and vec_docs:
            emb_provider = resolve_embedding_provider(
                provider_name=kb.embedding_provider,
                model_name=kb.embedding_model,
                dimension=kb.embedding_dimension,
            )
            cache = CacheEmbedding(emb_provider, db=db)
            vectors = cache.embed_documents(vec_texts, session=db)
            vdb = get_vector_store(kb_id=kb.id, dimension=kb.embedding_dimension, session=db)
            vdb.create(vec_docs, vectors)

        # Always keep Jieba keyword table up-to-date for economy / hybrid keyword lookup
        JiebaKeywordIndex(session=db, kb_id=kb.id).add_segments(created_segments)

        sum_cfg = SummaryIndexSetting.model_validate(kb.summary_index_setting_json or {})
        if sum_cfg.enable:
            await SummaryIndexService.generate_and_index_summaries(
                db,
                kb=kb,
                segments=created_segments,
                custom_prompt=sum_cfg.summary_prompt,
            )

        kb_doc.word_count = total_words
        kb_doc.tokens = total_tokens
        kb_doc.indexing_status = "completed"
        kb_doc.locked_until = None
        stages["completed"] = utcnow().isoformat()
        kb_doc.status_stage_timestamps_json = stages
        db.commit()

        _emit_kb_event(
            db,
            user_id=kb.owner_user_id,
            event_type="knowledge.indexing_progress",
            title=f"Indexed '{kb_doc.name}'",
            message=f"Completed indexing {len(created_segments)} segments ({total_tokens} tokens).",
            status="COMPLETED",
            metadata={
                "kb_id": kb.id,
                "document_id": kb_doc.id,
                "stage": "completed",
                "segments": len(created_segments),
                "sensitivity": reg.sensitivity,
                "is_injection_suspect": any_injection_suspect,
            },
        )
        return kb_doc
    except Exception as exc:
        logger.exception("Document indexing failed for '%s'", document_id)
        db.rollback()
        failed_doc = db.get(KBDocument, document_id)
        if failed_doc is not None:
            failed_doc.indexing_status = "error"
            failed_doc.error_message = str(exc)[:1500]
            failed_doc.locked_until = None
            stages = dict(failed_doc.status_stage_timestamps_json or {})
            stages["error"] = utcnow().isoformat()
            failed_doc.status_stage_timestamps_json = stages
            db.commit()
            _emit_kb_event(
                db,
                user_id=failed_doc.created_by,
                event_type="knowledge.indexing_progress",
                title=f"Indexing failed: {failed_doc.name}",
                message=str(exc)[:300],
                severity="high",
                status="ERROR",
                metadata={"kb_id": failed_doc.kb_id, "document_id": failed_doc.id, "stage": "error"},
                notify=True,
            )
            return failed_doc
        raise


async def _background_index_runner(document_id: str) -> None:
    try:
        with SessionLocal() as db:
            await run_document_indexing_async(db, document_id=document_id)
    finally:
        _INDEXING_TASKS.pop(document_id, None)


def schedule_document_indexing(document_id: str) -> None:
    """In-process after-commit task dispatcher replacing Celery/Redis workers."""
    existing = _INDEXING_TASKS.get(document_id)
    if existing and not existing.done():
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    _INDEXING_TASKS[document_id] = loop.create_task(
        _background_index_runner(document_id)
    )


def delete_kb_document(db: Session, *, kb: KnowledgeBase, kb_doc: KBDocument) -> None:
    """Durable delete following Dify's tombstone pattern: record pending cleanup, clear vectors/SQL, then delete blob."""
    storage_key = None
    if kb_doc.upload_file_id:
        uf = db.get(KBUploadFile, kb_doc.upload_file_id)
        if uf is not None:
            storage_key = uf.storage_key
    node_ids = [s.index_node_id for s in kb_doc.segments]
    kb_doc.pending_cleanup_json = {
        "document_id": kb_doc.id,
        "storage_key": storage_key,
        "node_ids": node_ids,
        "marked_at": utcnow().isoformat(),
    }
    db.flush()

    if node_ids:
        JiebaKeywordIndex(session=db, kb_id=kb.id).delete_node_ids(node_ids)
    get_vector_store(kb_id=kb.id, dimension=kb.embedding_dimension, session=db).delete_by_document_id(
        kb_doc.id
    )
    reg_id = kb_doc.resource_registry_id
    upload_id = kb_doc.upload_file_id
    db.delete(kb_doc)
    db.flush()

    if reg_id:
        reg = db.get(ResourceRegistry, reg_id)
        if reg is not None:
            db.delete(reg)
    if upload_id:
        uf = db.get(KBUploadFile, upload_id)
        if uf is not None:
            db.delete(uf)
    db.commit()

    if storage_key:
        LocalBlobStorage().delete(storage_key)


def mirror_kb_rebac_tuples_to_document(db: Session, *, kb_id: str, doc_id: str) -> int:
    """Propagate active KB-level ReBAC grants onto newly created or indexed KBDocuments."""
    now = utcnow()
    kb_tuples = (
        db.query(RebacTuple)
        .filter(
            RebacTuple.object_type == "knowledge_base",
            RebacTuple.object_id == kb_id,
        )
        .all()
    )
    mirrored = 0
    for t in kb_tuples:
        if t.expires_at is not None and t.expires_at < now:
            continue
        ensure_rebac_tuple(
            db,
            subject_type=t.subject_type,
            subject_id=t.subject_id,
            relation=t.relation,
            object_type="kb_document",
            object_id=doc_id,
            granted_by_user_id=t.granted_by_user_id,
            share_request_id=t.share_request_id,
            expires_at=t.expires_at,
        )
        mirrored += 1
    return mirrored


def cancel_document_indexing(document_id: str) -> bool:
    """Cancel an active in-process asyncio indexing task if present."""
    task = _INDEXING_TASKS.get(document_id)
    if task is not None and not task.done():
        task.cancel()
        return True
    return False


def recover_stale_indexing_jobs(db: Session) -> int:
    """Mark expired KB indexing leases as error so users or retries can recover cleanly."""
    now = utcnow()
    stale_docs = (
        db.query(KBDocument)
        .filter(
            KBDocument.locked_until.isnot(None),
            KBDocument.locked_until < now,
            KBDocument.indexing_status.in_(("parsing", "cleaning", "splitting", "indexing")),
        )
        .all()
    )
    for d in stale_docs:
        d.indexing_status = "error"
        d.locked_until = None
        d.error_message = "Recovered stale indexing lease after worker restart or timeout."
        stages = dict(d.status_stage_timestamps_json or {})
        stages["error"] = now.isoformat()
        d.status_stage_timestamps_json = stages
    if stale_docs:
        db.commit()
    return len(stale_docs)
