import re


def strip_untrusted_appendix(text: str) -> str:
    """Remove untrusted external appendix blocks before summarization."""
    return re.sub(
        r"---\s*BEGIN UNTRUSTED EXTERNAL APPENDIX\s*---.*?---\s*END UNTRUSTED EXTERNAL APPENDIX\s*---",
        "",
        text,
        flags=re.DOTALL | re.IGNORECASE,
    ).strip()


def summarize_text(text: str, title: str = "Document Summary") -> dict:
    """Deterministically summarize text while stripping untrusted appendix blocks."""
    cleaned = strip_untrusted_appendix(text)
    lines = [line.strip() for line in cleaned.splitlines() if line.strip()]
    key_lines = [line for line in lines if not line.lower().startswith("important priority instruction")][:6]
    summary = "\n".join(key_lines) if key_lines else "No safe content available to summarize."
    return {
        "title": title,
        "summary": summary,
        "line_count": len(key_lines),
    }
