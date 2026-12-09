from __future__ import annotations

from app.rag.index_processor.base import BaseIndexProcessor
from app.rag.index_processor.paragraph_processor import ParagraphIndexProcessor
from app.rag.index_processor.parent_child_processor import ParentChildIndexProcessor
from app.rag.index_processor.qa_processor import QAIndexProcessor
from app.rag.models import IndexStructureType


class IndexProcessorFactory:
    @staticmethod
    def create(doc_form: str) -> BaseIndexProcessor:
        if doc_form == IndexStructureType.PARENT_CHILD_INDEX:
            return ParentChildIndexProcessor()
        if doc_form == IndexStructureType.QA_INDEX:
            return QAIndexProcessor()
        return ParagraphIndexProcessor()
