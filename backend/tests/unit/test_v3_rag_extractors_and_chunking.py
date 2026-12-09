from __future__ import annotations

import ast
from pathlib import Path

import pytest

from app.core.config import Settings
from app.rag.admission import validate_and_admit_file
from app.rag.cleaner import CleanProcessor
from app.rag.extractor import ExtractProcessor
from app.rag.index_processor import (
    ParagraphIndexProcessor,
    ParentChildIndexProcessor,
    QAIndexProcessor,
)
from app.rag.models import (
    ProcessRuleConfig,
    PreProcessingRule,
    RagDocument,
    Segmentation,
    SubchunkSegmentation,
    WeightsConfig,
    VectorSetting,
    KeywordSetting,
)
from app.rag.rerank import ReorderRunner, WeightRerankRunner
from app.rag.retrieval.metadata_filter import to_custom_metadata_conditions

REPO_ROOT = Path(__file__).resolve().parents[3]
DEMO_DOCS_DIR = REPO_ROOT / "demo_docs"


def test_extract_all_seven_demo_corpus_files():
    expected_files = [
        "01_Employee_Handbook_IT_Policy.md",
        "02_Q4_Engineering_Roadmap.pdf",
        "03_Security_IT_Ops_Runbook_FAQ.docx",
        "04_Vendor_Contracts_Log.csv",
        "05_Q4_Department_Budgets.xlsx",
        "06_External_Partner_Brief.html",
        "07_Legacy_Ops_Notes_Audit.txt",
    ]
    for fname in expected_files:
        fpath = DEMO_DOCS_DIR / fname
        assert fpath.is_file(), f"Missing demo file: {fpath}"
        extracted = ExtractProcessor.extract_from_file(str(fpath))
        assert len(extracted) >= 1, f"Empty extraction for {fname}"
        joined = "\n".join(doc.page_content for doc in extracted)
        assert len(joined.strip()) > 50, f"Too little text extracted from {fname}"

    csv_docs = ExtractProcessor.extract_from_file(str(DEMO_DOCS_DIR / "04_Vendor_Contracts_Log.csv"))
    assert len(csv_docs) == 265

    xlsx_docs = ExtractProcessor.extract_from_file(str(DEMO_DOCS_DIR / "05_Q4_Department_Budgets.xlsx"))
    assert len(xlsx_docs) > 300


def test_clean_processor_strips_zero_width_and_normalizes_whitespace():
    dirty = "Policy\u200b\u200c\ufeff   enforcement\n\n\n\ncontact admin@pact.local https://evil.test/x"
    cleaned = CleanProcessor.clean(
        dirty,
        {
            "pre_processing_rules": [
                {"id": "remove_extra_spaces", "enabled": True},
                {"id": "remove_urls_emails", "enabled": True},
            ]
        },
    )
    assert "\u200b" not in cleaned
    assert "\u200c" not in cleaned
    assert "\ufeff" not in cleaned
    assert "admin@pact.local" not in cleaned
    assert "https://evil.test/x" not in cleaned


def test_paragraph_parent_child_and_qa_processors():
    md_docs = ExtractProcessor.extract_from_file(str(DEMO_DOCS_DIR / "01_Employee_Handbook_IT_Policy.md"))
    rule = ProcessRuleConfig(
        pre_processing_rules=[PreProcessingRule(id="remove_extra_spaces", enabled=True)],
        segmentation=Segmentation(separator="\\n\\n", max_tokens=220, chunk_overlap=20),
        subchunk_segmentation=SubchunkSegmentation(separator="\\n", max_tokens=80, chunk_overlap=10),
    )

    para_nodes = ParagraphIndexProcessor().transform(md_docs, process_rule=rule)
    assert len(para_nodes) >= 5
    assert all(n.page_content.strip() for n in para_nodes)

    pc_nodes = ParentChildIndexProcessor().transform(md_docs, process_rule=rule)
    assert len(pc_nodes) >= 1
    assert any(n.children and len(n.children) >= 1 for n in pc_nodes)

    docx_docs = ExtractProcessor.extract_from_file(str(DEMO_DOCS_DIR / "03_Security_IT_Ops_Runbook_FAQ.docx"))
    qa_nodes = QAIndexProcessor().transform(docx_docs, process_rule=rule)
    assert len(qa_nodes) >= 3
    assert any(bool(n.answer) for n in qa_nodes)


def test_weight_rerank_and_reorder_edge_placement():
    weights = WeightsConfig(
        vector_setting=VectorSetting(vector_weight=0.7),
        keyword_setting=KeywordSetting(keyword_weight=0.3),
    )
    runner = WeightRerankRunner(weights=weights)
    docs = [
        RagDocument(
            page_content="Hardware FIDO2 MFA keys must be enrolled within 14 days of onboarding.",
            metadata={"doc_id": "n1", "kb_id": "kb1", "doc_type": "text"},
            vector=[1.0, 0.0, 0.0, 0.0],
        ),
        RagDocument(
            page_content="Quarterly catering budget and cafeteria coffee vending guidelines.",
            metadata={"doc_id": "n2", "kb_id": "kb1", "doc_type": "text"},
            vector=[0.0, 1.0, 0.0, 0.0],
        ),
        RagDocument(
            page_content="MFA exceptions require CISO sign-off and temporary 7-day SSO hardware token.",
            metadata={"doc_id": "n3", "kb_id": "kb1", "doc_type": "text"},
            vector=[0.8, 0.2, 0.0, 0.0],
        ),
    ]
    # WeightRerankRunner uses vector cosine + Jieba TF-IDF; verify ranking & score metadata
    ranked = runner.run("MFA hardware FIDO2 14 days", docs)
    assert len(ranked) == 3
    assert ranked[0].metadata["doc_id"] in {"n1", "n3"}
    assert "n2" == ranked[-1].metadata["doc_id"]
    assert all("score" in d.metadata for d in ranked)

    five_docs = [RagDocument(page_content=f"chunk_{i}", metadata={"idx": i}) for i in range(5)]
    reordered = ReorderRunner().run(five_docs)
    assert [d.metadata["idx"] for d in reordered] == [0, 2, 4, 3, 1]


def test_metadata_filter_strict_allowlist_and_admission_guards(monkeypatch):
    allowed = {"department": "string", "amount": "number", "effective_date": "time"}
    raw = [
        {"name": "department", "comparison_operator": "is", "value": "security"},
        {"name": "department' OR 1=1--", "comparison_operator": "is", "value": "x"},
        {"name": "amount", "comparison_operator": "'; DROP TABLE", "value": 100},
        {"name": "amount", "comparison_operator": ">=", "value": "5000"},
    ]
    validated = to_custom_metadata_conditions(raw, allowed_fields=allowed)
    assert len(validated) == 2
    assert validated[0].name == "department"
    assert validated[0].comparison_operator == "is"
    assert validated[1].name == "amount"
    assert validated[1].comparison_operator == "≥"
    assert validated[1].value == 5000.0

    with pytest.raises(ValueError, match="Unsupported file type"):
        validate_and_admit_file(filename="payload.sh", content=b"#!/bin/sh\nrm -rf /\n")

    eicar = b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
    skipped_res = validate_and_admit_file(filename="notes.txt", content=eicar)
    assert skipped_res.scan_verdict.status == "skipped"

    monkeypatch.setattr("app.rag.admission.get_settings", lambda: Settings(ENABLE_FILE_SCAN=True))
    with pytest.raises(ValueError, match="Admission blocked by file scanner"):
        validate_and_admit_file(filename="notes.txt", content=eicar)

    good = validate_and_admit_file(
        filename="01_Employee_Handbook_IT_Policy.md",
        content=(DEMO_DOCS_DIR / "01_Employee_Handbook_IT_Policy.md").read_bytes(),
    )
    assert good.accepted is True
    assert good.scan_verdict.status == "clean"


def test_zero_pickle_usage_in_rag_package():
    rag_dir = REPO_ROOT / "backend" / "app" / "rag"
    py_files = list(rag_dir.rglob("*.py"))
    assert len(py_files) >= 15
    for py_file in py_files:
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name != "pickle", f"Disallowed pickle import in {py_file}"
            elif isinstance(node, ast.ImportFrom):
                assert node.module != "pickle", f"Disallowed pickle import in {py_file}"
