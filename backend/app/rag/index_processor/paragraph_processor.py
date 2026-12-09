from __future__ import annotations

import hashlib
import uuid

from app.rag.cleaner import CleanProcessor
from app.rag.index_processor.base import BaseIndexProcessor
from app.rag.models import ProcessRuleConfig, RagDocument


def text_sha256(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


class ParagraphIndexProcessor(BaseIndexProcessor):
    """Dify ParagraphIndexProcessor ('text_model')."""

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
        seg_cfg = process_rule.segmentation
        splitter = self._get_splitter(
            mode=mode,
            max_tokens=seg_cfg.max_tokens if mode == "custom" else 1024,
            chunk_overlap=seg_cfg.chunk_overlap if mode == "custom" else 50,
            separator=seg_cfg.separator if mode == "custom" else "\\n\\n",
        )
        rule_dict = process_rule.model_dump()
        all_documents: list[RagDocument] = []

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
            nodes = splitter.split_documents([working])
            for node in nodes:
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
                # Preserve raw uncleaned slice detection if original had injection/zero-width tricks
                if working.metadata.get("raw_has_zero_width"):
                    node.metadata["raw_content_unstripped"] = raw_content
                all_documents.append(node)
                if preview and len(all_documents) >= 12:
                    return all_documents
        return all_documents
