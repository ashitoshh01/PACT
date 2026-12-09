from __future__ import annotations

import re
from typing import cast

from app.rag.keyword.stopwords import STOPWORDS


class JiebaKeywordTableHandler:
    """Dify JiebaKeywordTableHandler extracting TF-IDF keywords and subtokens."""

    def __init__(self) -> None:
        self._tfidf = self._load_tfidf_extractor()

    def _load_tfidf_extractor(self):
        import jieba.analyse  # type: ignore

        tfidf = getattr(jieba.analyse, "default_tfidf", None)
        if tfidf is None:
            tfidf_cls = getattr(jieba.analyse, "TFIDF", None)
            if tfidf_cls is not None:
                tfidf = tfidf_cls()
                jieba.analyse.default_tfidf = tfidf  # type: ignore[attr-defined]
        if tfidf is not None:
            tfidf.stop_words = STOPWORDS  # type: ignore[attr-defined]
            return tfidf
        return self._build_fallback_tfidf()

    @staticmethod
    def _build_fallback_tfidf():
        import jieba  # type: ignore

        class _SimpleTFIDF:
            def __init__(self) -> None:
                self.stop_words = STOPWORDS

            def extract_tags(self, sentence: str, top_k: int | None = 20, **kwargs):
                limit = int(kwargs.pop("topK", top_k) or 20)
                tokens = jieba.lcut(sentence or "")
                freq: dict[str, int] = {}
                for w in tokens:
                    lw = w.strip().lower()
                    if lw and lw not in self.stop_words and re.search(r"[A-Za-z0-9\u4e00-\u9fff]", lw):
                        freq[lw] = freq.get(lw, 0) + 1
                ranked = sorted(freq.items(), key=lambda x: x[1], reverse=True)
                return [item[0] for item in ranked[:limit]]

        return _SimpleTFIDF()

    def extract_keywords(self, text: str, max_keywords_per_chunk: int | None = 10) -> set[str]:
        if not (text or "").strip():
            return set()
        raw_keywords = self._tfidf.extract_tags(
            sentence=text,
            topK=max_keywords_per_chunk or 10,
        )
        keywords = {str(k).strip().lower() for k in cast(list[str], raw_keywords) if str(k).strip()}
        return self._expand_tokens_with_subtokens(keywords)

    @staticmethod
    def _expand_tokens_with_subtokens(tokens: set[str]) -> set[str]:
        results: set[str] = set()
        for token in tokens:
            if token not in STOPWORDS:
                results.add(token)
            sub_tokens = re.findall(r"\w+", token)
            if len(sub_tokens) > 1:
                results.update(w.lower() for w in sub_tokens if w.lower() not in STOPWORDS)
        return results
