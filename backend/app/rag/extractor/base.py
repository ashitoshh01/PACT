from __future__ import annotations

from abc import ABC, abstractmethod

from app.rag.models import RagDocument


class BaseExtractor(ABC):
    """Interface for all PACT V3 document extractors."""

    @abstractmethod
    def extract(self) -> list[RagDocument]:
        """Load source data into normalized RagDocument objects."""
