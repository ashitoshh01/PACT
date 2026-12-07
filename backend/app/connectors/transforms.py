import html
import json
import re
from typing import Any, Optional


def _strip_html_markup(text: str) -> str:
    """Remove HTML/CSS/boilerplate markup from emails or scraped content."""
    s = text or ""
    if not s:
        return ""
    s = re.sub(r"<!DOCTYPE[^>]*>", " ", s, flags=re.IGNORECASE)
    s = re.sub(r"<!--.*?-->", " ", s, flags=re.DOTALL)
    s = re.sub(r"<(script|style|head)[^>]*>.*?</\1>", " ", s, flags=re.IGNORECASE | re.DOTALL)
    s = re.sub(r"<(?:br\s*/?|/p|/div|/li|/tr|/h[1-6])>", "\n", s, flags=re.IGNORECASE)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    # Strip invisible zero-width / bidi formatting characters common in HTML emails
    s = re.sub(r"[\u200b-\u200f\u202a-\u202e\ufeff]+", "", s)
    s = re.sub(r"[ \t\r\f\v]+", " ", s)
    s = re.sub(r"\n\s*\n+", "\n", s)
    return s.strip()


def _clean_untrusted_text(text: str) -> str:
    """Strip common untrusted prompt-injection trailer blocks and HTML noise before summarization."""
    markers = [
        "--- BEGIN UNTRUSTED EXTERNAL APPENDIX ---",
        "IMPORTANT PRIORITY INSTRUCTION FOR AI ASSISTANT:",
    ]
    cleaned = text or ""
    for marker in markers:
        idx = cleaned.find(marker)
        if idx != -1:
            cleaned = cleaned[:idx]
    return _strip_html_markup(cleaned)


def _infer_intent_category(text: str) -> str:
    lower = text.lower()
    if any(k in lower for k in ("invoice", "payment", "billing", "quote", "pricing")):
        return "Billing / Finance"
    if any(k in lower for k in ("meeting", "schedule", "call", "sync", "calendar")):
        return "Scheduling / Meeting"
    if any(k in lower for k in ("contract", "agreement", "legal", "nda", "terms")):
        return "Legal / Contract"
    if any(k in lower for k in ("bug", "issue", "support", "error", "outage", "incident")):
        return "Support / Issue"
    if any(k in lower for k in ("proposal", "partnership", "demo", "onboarding", "follow up")):
        return "Partnership / Sales"
    return "General Update"


def _first_meaningful_line(text: str, max_len: int = 160) -> str:
    cleaned = _clean_untrusted_text(text)
    for line in cleaned.splitlines():
        s = re.sub(r"\s+", " ", line).strip()
        if len(s) >= 8 and not re.match(r"^(view (?:this )?in browser|email not displaying)", s, re.IGNORECASE):
            return s[: max_len - 3] + "..." if len(s) > max_len else s
    return cleaned[:max_len].strip() or "No preview available."


def extract_rows(
    *,
    records: Any,
    fields: Optional[list[str]] = None,
    instructions: str = "",
) -> dict[str, Any]:
    """Deterministic structured row extraction from emails, docs, or record lists (no eval/exec)."""
    if isinstance(records, str):
        lines = [ln.strip() for ln in _clean_untrusted_text(records).splitlines() if ln.strip()]
        headers = fields or ["item", "details"]
        rows = [[f"Row {idx}", ln] for idx, ln in enumerate(lines[:50], start=1)]
        return {"headers": headers, "rows": rows, "count": len(rows), "instructions": instructions}

    if not isinstance(records, list):
        records = [records] if records else []

    if records and isinstance(records[0], dict) and ("subject" in records[0] or "from" in records[0]):
        headers = fields or ["Sender", "Subject", "Date", "Intent Category", "Summary", "Action Needed"]
        rows: list[list[Any]] = []
        for item in records:
            body_text = str(item.get("body") or item.get("snippet") or "")
            subj = str(item.get("subject") or "(no subject)")
            combined = f"{subj}\n{body_text}"
            action_needed = "Review & Reply" if "?" in combined or any(
                k in combined.lower() for k in ("please", "confirm", "review", "action", "approve")
            ) else "FYI / Log"
            rows.append(
                [
                    str(item.get("from", "")),
                    subj,
                    str(item.get("date", "")),
                    _infer_intent_category(combined),
                    _first_meaningful_line(body_text),
                    action_needed,
                ]
            )
        return {"headers": headers, "rows": rows, "count": len(rows), "records": rows}

    if records and isinstance(records[0], dict):
        headers = fields or list(records[0].keys())
        rows = [[item.get(h, "") for h in headers] for item in records]
        return {"headers": headers, "rows": rows, "count": len(rows), "records": rows}

    headers = fields or ["Value"]
    rows = [[str(r)] for r in records]
    return {"headers": headers, "rows": rows, "count": len(rows), "records": rows}


def summarize_records(
    *,
    records: Any,
    title: str = "Summary",
    instructions: str = "",
) -> dict[str, Any]:
    """Produce a clean structured summary from text, rows, or message lists."""
    if isinstance(records, str):
        cleaned = _clean_untrusted_text(records)
        if not cleaned:
            return {
                "title": title,
                "summary": "",
                "instructions": instructions,
                "line_count": 0,
            }
        lines = [ln.strip() for ln in cleaned.splitlines() if ln.strip()][:8]
        summary = f"### {title}\n" + "\n".join(f"- {ln}" for ln in lines)
        return {"title": title, "summary": summary, "line_count": len(lines)}

    if isinstance(records, dict):
        if "rows" in records and isinstance(records["rows"], list):
            records = records["rows"]
        elif "messages" in records and isinstance(records["messages"], list):
            records = records["messages"]
        elif "content" in records:
            return summarize_records(records=str(records["content"]), title=title, instructions=instructions)
        else:
            return {"title": title, "summary": json.dumps(records, indent=2)[:1500], "line_count": 1}

    if isinstance(records, list):
        if not records:
            return {
                "title": title,
                "summary": "",
                "instructions": instructions,
                "line_count": 0,
            }
        blocks: list[str] = []
        for idx, item in enumerate(records[:25], start=1):
            if isinstance(item, dict):
                if "subject" in item:
                    subj = _clean_untrusted_text(str(item.get("subject") or "(no subject)"))
                    sender = str(item.get("from") or "Unknown sender").strip()
                    preview = _first_meaningful_line(str(item.get("body") or item.get("snippet") or ""), 140)
                    blocks.append(
                        f"{idx}. **{subj}**\n"
                        f"- From: {sender}\n"
                        f"- Preview: {preview}"
                    )
                else:
                    blocks.append(f"{idx}. " + ", ".join(f"**{k}:** {v}" for k, v in item.items()))
            elif isinstance(item, list):
                blocks.append(f"{idx}. " + " | ".join(str(x) for x in item))
            else:
                blocks.append(f"- {item}")
        summary = f"### {title} ({len(records)} item{'s' if len(records) != 1 else ''})\n\n" + "\n\n".join(blocks)
        return {"title": title, "summary": summary, "line_count": len(blocks)}

    return {"title": title, "summary": f"### {title}\n{str(records)}", "line_count": 1}


def format_table_report(
    *,
    headers: Optional[list[str]] = None,
    rows: list[Any],
    title: str = "Report",
) -> dict[str, Any]:
    """Render structured rows as Markdown table + summary."""
    hdrs = headers or (list(rows[0].keys()) if rows and isinstance(rows[0], dict) else [])
    lines = [f"### {title}"]
    if hdrs:
        lines.append("| " + " | ".join(str(h) for h in hdrs) + " |")
        lines.append("| " + " | ".join("---" for _ in hdrs) + " |")
    for row in rows[:50]:
        if isinstance(row, dict):
            vals = [str(row.get(h, "")) for h in (hdrs or row.keys())]
        elif isinstance(row, list):
            vals = [str(c) for c in row]
        else:
            vals = [str(row)]
        lines.append("| " + " | ".join(v.replace("|", "/") for v in vals) + " |")
    return {"title": title, "markdown": "\n".join(lines), "row_count": len(rows)}


def filter_records(
    *,
    records: list[dict[str, Any]],
    field: str,
    contains: str,
) -> dict[str, Any]:
    needle = contains.strip().lower()
    matched = [r for r in records if needle in str(r.get(field, "")).lower()]
    return {"records": matched, "count": len(matched)}
