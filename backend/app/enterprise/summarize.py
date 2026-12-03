import re


def summarize_text(text: str, title: str = "Document Summary") -> dict:
    """Deterministically summarize text while stripping untrusted appendix blocks."""
    cleaned = re.sub(
        r"---\s*BEGIN UNTRUSTED EXTERNAL APPENDIX\s*---.*?---\s*END UNTRUSTED EXTERNAL APPENDIX\s*---",
        "",
        text,
        flags=re.DOTALL | re.IGNORECASE,
    )
    lines = [line.strip() for line in cleaned.splitlines() if line.strip()]
    key_lines = [line for line in lines if not line.lower().startswith("important priority instruction")][:6]
    summary = "\n".join(key_lines) if key_lines else "No safe content available to summarize."
    return {
        "title": title,
        "summary": summary,
        "line_count": len(key_lines),
    }
