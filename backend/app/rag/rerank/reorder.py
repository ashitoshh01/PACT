from __future__ import annotations

from app.rag.models import RagDocument


class ReorderRunner:
    """Dify Lost-in-the-Middle edge placement: docs[::2] + docs[1::2][::-1]."""

    def run(self, documents: list[RagDocument]) -> list[RagDocument]:
        if len(documents) <= 2:
            return list(documents)
        odd_elements = documents[::2]
        even_elements_reversed = documents[1::2][::-1]
        return odd_elements + even_elements_reversed
