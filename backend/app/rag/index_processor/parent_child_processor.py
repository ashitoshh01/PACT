from __future__ import annotations

import uuid

from app.rag.cleaner import CleanProcessor
from app.rag.index_processor.base import BaseIndexProcessor
from app.rag.index_processor.paragraph_processor import text_sha256
from app.rag.models import ChildDocument, ParentMode, ProcessRuleConfig, RagDocument


class ParentChildIndexProcessor(BaseIndexProcessor):
    """Dify ParentChildIndexProcessor ('hierarchical_model') supporting PARAGRAPH and FULL_DOC."""

    def _split_children(
        self,
        parent_doc: RagDocument,
        *,
        process_rule: ProcessRuleConfig,
        mode: str,
    ) -> list[ChildDocument]:
        sub_cfg = process_rule.subchunk_segmentation
        max_tokens = sub_cfg.max_tokens if sub_cfg else 512
        overlap = sub_cfg.chunk_overlap if sub_cfg else 50
        separator = sub_cfg.separator if sub_cfg else "\\n"
        child_splitter = self._get_splitter(
            mode="custom" if mode != "automatic" else "custom",
            max_tokens=max_tokens,
            chunk_overlap=overlap,
            separator=separator,
        )
        raw_children = child_splitter.split_documents([parent_doc])
        children: list[ChildDocument] = []
        for idx, ch in enumerate(raw_children, start=1):
            txt = (ch.page_content or "").strip()
            if txt.startswith(".") or txt.startswith("。"):
                txt = txt[1:].strip()
            if not txt:
                continue
            cid = str(uuid.uuid4())
            children.append(
                ChildDocument(
                    page_content=txt,
                    metadata={
                        "doc_id": cid,
                        "doc_hash": text_sha256(txt),
                        "parent_doc_id": parent_doc.metadata.get("doc_id"),
                        "position": idx,
                        "doc_type": "text",
                    },
                )
            )
        return children

    def transform(
        self,
        documents: list[RagDocument],
        *,
        process_rule: ProcessRuleConfig,
        mode: str = "automatic",
        doc_language: str = "English",
        preview: bool = False,
    ) -> list[RagDocument]:
        _ = doc_language
        rule_dict = process_rule.model_dump()
        all_documents: list[RagDocument] = []

        if process_rule.parent_mode == ParentMode.FULL_DOC:
            raw_joined = "\n\n".join(d.page_content for d in documents if d.page_content)
            cleaned = CleanProcessor.clean(raw_joined, rule_dict, strip_zero_width=True)
            if not cleaned:
                return []
            node_id = str(uuid.uuid4())
            parent = RagDocument(
                page_content=cleaned,
                metadata={
                    **(dict(documents[0].metadata or {}) if documents else {}),
                    "doc_id": node_id,
                    "doc_hash": text_sha256(cleaned),
                    "doc_type": "text",
                    "raw_has_zero_width": CleanProcessor.has_zero_width(raw_joined),
                    "raw_content_unstripped": raw_joined if CleanProcessor.has_zero_width(raw_joined) else None,
                },
            )
            children = self._split_children(parent, process_rule=process_rule, mode=mode)
            parent.children = children[:20] if preview else children
            return [parent]

        seg_cfg = process_rule.segmentation
        parent_splitter = self._get_splitter(
            mode=mode,
            max_tokens=seg_cfg.max_tokens,
            chunk_overlap=seg_cfg.chunk_overlap,
            separator=seg_cfg.separator,
        )
        for doc in documents:
            raw_content = doc.page_content or ""
            cleaned = CleanProcessor.clean(raw_content, rule_dict, strip_zero_width=True)
            if not cleaned:
                continue
            working = RagDocument(
                page_content=cleaned,
                metadata={
                    **dict(doc.metadata or {}),
                    "raw_has_zero_width": CleanProcessor.has_zero_width(raw_content),
                },
            )
            for node in parent_splitter.split_documents([working]):
                txt = (node.page_content or "").strip()
                if txt.startswith(".") or txt.startswith("。"):
                    txt = txt[1:].strip()
                if not txt:
                    continue
                node_id = str(uuid.uuid4())
                node.page_content = txt
                node.metadata["doc_id"] = node_id
                node.metadata["doc_hash"] = text_sha256(txt)
                node.metadata["doc_type"] = "text"
                if working.metadata.get("raw_has_zero_width"):
                    node.metadata["raw_content_unstripped"] = raw_content
                node.children = self._split_children(node, process_rule=process_rule, mode=mode)
                all_documents.append(node)
                if preview and len(all_documents) >= 10:
                    return all_documents
        return all_documents
