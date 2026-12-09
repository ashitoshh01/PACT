from __future__ import annotations

import logging
import re
import uuid

from app.agent.llm_provider import FallbackLLMRouter
from app.core.config import get_settings
from app.rag.cleaner import CleanProcessor
from app.rag.index_processor.base import BaseIndexProcessor
from app.rag.index_processor.paragraph_processor import text_sha256
from app.rag.models import ProcessRuleConfig, RagDocument

logger = logging.getLogger(__name__)
_QA_BLOCK_RE = re.compile(
    r"(?:^|\n)\s*Q\d*:\s*(.+?)\n+\s*A\d*:\s*(.+?)(?=(?:\n+\s*Q\d*:|\Z))",
    re.DOTALL | re.IGNORECASE,
)


def _extract_explicit_qa_pairs(text: str) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    for match in _QA_BLOCK_RE.finditer(text or ""):
        q = " ".join(match.group(1).split()).strip()
        a = " ".join(match.group(2).split()).strip()
        if q and a:
            pairs.append((q, a))
    return pairs


def _deterministic_qa_pair(chunk_text: str) -> tuple[str, str]:
    lines = [ln.strip() for ln in (chunk_text or "").splitlines() if ln.strip()]
    first = lines[0] if lines else chunk_text[:100]
    first_clean = first.lstrip("#").strip()[:120]
    question = first_clean if first_clean.endswith("?") else f"What are the details regarding {first_clean}?"
    return question, chunk_text.strip()


class QAIndexProcessor(BaseIndexProcessor):
    """Dify QAIndexProcessor ('qa_model') parsing explicit Q:/A: pairs or synthesizing QA pairs."""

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
        seg_cfg = process_rule.segmentation
        splitter = self._get_splitter(
            mode=mode,
            max_tokens=seg_cfg.max_tokens if mode == "custom" else 1024,
            chunk_overlap=seg_cfg.chunk_overlap if mode == "custom" else 50,
            separator=seg_cfg.separator if mode == "custom" else "\\n\\n",
        )

        qa_docs: list[RagDocument] = []
        for doc in documents:
            raw_content = doc.page_content or ""
            cleaned = CleanProcessor.clean(raw_content, rule_dict, strip_zero_width=True)
            if not cleaned:
                continue
            explicit_pairs = _extract_explicit_qa_pairs(cleaned)
            if explicit_pairs:
                for q_txt, a_txt in explicit_pairs:
                    nid = str(uuid.uuid4())
                    qa_docs.append(
                        RagDocument(
                            page_content=q_txt,
                            answer=a_txt,
                            metadata={
                                **dict(doc.metadata or {}),
                                "doc_id": nid,
                                "doc_hash": text_sha256(f"{q_txt}\n{a_txt}"),
                                "doc_type": "text",
                            },
                        )
                    )
                    if preview and len(qa_docs) >= 12:
                        return qa_docs
                continue

            for node in splitter.split_documents([RagDocument(page_content=cleaned, metadata=dict(doc.metadata or {}))]):
                q_txt, a_txt = _deterministic_qa_pair(node.page_content)
                nid = str(uuid.uuid4())
                qa_docs.append(
                    RagDocument(
                        page_content=q_txt,
                        answer=a_txt,
                        metadata={
                            **dict(node.metadata or {}),
                            "doc_id": nid,
                            "doc_hash": text_sha256(f"{q_txt}\n{a_txt}"),
                            "doc_type": "text",
                        },
                    )
                )
                if preview and len(qa_docs) >= 12:
                    return qa_docs
        return qa_docs

    async def transform_async(
        self,
        documents: list[RagDocument],
        *,
        process_rule: ProcessRuleConfig,
        mode: str = "automatic",
        doc_language: str = "English",
        preview: bool = False,
    ) -> list[RagDocument]:
        settings = get_settings()
        if settings.effective_primary_llm == "deterministic":
            return self.transform(
                documents, process_rule=process_rule, mode=mode, doc_language=doc_language, preview=preview
            )

        rule_dict = process_rule.model_dump()
        seg_cfg = process_rule.segmentation
        splitter = self._get_splitter(
            mode=mode,
            max_tokens=seg_cfg.max_tokens if mode == "custom" else 1024,
            chunk_overlap=seg_cfg.chunk_overlap if mode == "custom" else 50,
            separator=seg_cfg.separator if mode == "custom" else "\\n\\n",
        )
        router = FallbackLLMRouter()
        qa_docs: list[RagDocument] = []

        for doc in documents:
            cleaned = CleanProcessor.clean(doc.page_content or "", rule_dict, strip_zero_width=True)
            if not cleaned:
                continue
            explicit_pairs = _extract_explicit_qa_pairs(cleaned)
            if explicit_pairs:
                for q_txt, a_txt in explicit_pairs:
                    nid = str(uuid.uuid4())
                    qa_docs.append(
                        RagDocument(
                            page_content=q_txt,
                            answer=a_txt,
                            metadata={
                                **dict(doc.metadata or {}),
                                "doc_id": nid,
                                "doc_hash": text_sha256(f"{q_txt}\n{a_txt}"),
                                "doc_type": "text",
                            },
                        )
                    )
                continue

            for node in splitter.split_documents([RagDocument(page_content=cleaned, metadata=dict(doc.metadata or {}))]):
                pairs: list[tuple[str, str]] = []
                for prov in router._ordered_providers():
                    try:
                        raw = await prov.generate_text(
                            system_prompt=(
                                f"Extract 1 to 3 concise Q&A pairs in {doc_language} from the text below using exact format:\n"
                                "Q: <question>\nA: <answer>"
                            ),
                            user_prompt=node.page_content[:3000],
                        )
                        pairs = _extract_explicit_qa_pairs(raw)
                        if pairs:
                            break
                    except Exception as exc:
                        logger.warning("QA generation failed on '%s' (%s)", prov.provider_name, exc)
                if not pairs:
                    pairs = [_deterministic_qa_pair(node.page_content)]
                for q_txt, a_txt in pairs:
                    nid = str(uuid.uuid4())
                    qa_docs.append(
                        RagDocument(
                            page_content=q_txt,
                            answer=a_txt,
                            metadata={
                                **dict(node.metadata or {}),
                                "doc_id": nid,
                                "doc_hash": text_sha256(f"{q_txt}\n{a_txt}"),
                                "doc_type": "text",
                            },
                        )
                    )
                    if preview and len(qa_docs) >= 12:
                        return qa_docs
        return qa_docs
