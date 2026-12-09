import re
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.connectors.transforms import _clean_untrusted_text, _first_meaningful_line
from app.models.conversation import Message
from app.models.task import Task, TaskStep


_RETRY_PATTERNS = (
    re.compile(r"^\s*(?:please\s+)?(?:re-?try|try\s+again|run\s+(?:it|that)?\s*again|do\s+(?:it|that)\s+again)(?:\s+again)?\s*[.!?]*\s*$", re.IGNORECASE),
    re.compile(r"^\s*(?:please\s+)?repeat(?:\s+(?:last|previous|that))?\s*[.!?]*\s*$", re.IGNORECASE),
)

_FOLLOWUP_REFERENCE_RE = re.compile(
    r"\b(?:it|this|these|those|that|them|above|previous|last|same|more|fetched|results?)\b",
    re.IGNORECASE,
)


def is_retry_prompt(prompt: str) -> bool:
    """Return True when the user prompt asks to retry/re-run the previous request."""
    text = (prompt or "").strip()
    if not text:
        return False
    return any(pat.match(text) for pat in _RETRY_PATTERNS)


def is_followup_reference(prompt: str) -> bool:
    """Return True when the prompt refers to prior conversation output or asks for a follow-up."""
    text = (prompt or "").strip()
    return bool(text and (_FOLLOWUP_REFERENCE_RE.search(text) or is_retry_prompt(text)))


def _prior_messages_before_current_turn(
    db: Session,
    *,
    conversation_id: str,
    current_task_id: Optional[str],
) -> list[Message]:
    msgs = (
        db.query(Message)
        .filter(Message.conversation_id == conversation_id)
        .order_by(Message.created_at.asc(), Message.id.asc())
        .all()
    )
    if not msgs:
        return []

    if current_task_id:
        for idx, msg in enumerate(msgs):
            if msg.task_id == current_task_id:
                cutoff = idx
                if idx > 0 and msgs[idx - 1].role == "user":
                    cutoff = idx - 1
                return msgs[:cutoff]

    # When called inside create_task before assistant placeholder is created,
    # strip the trailing unpaired user message representing the current turn.
    if msgs and msgs[-1].role == "user" and msgs[-1].task_id is None:
        return msgs[:-1]
    return msgs


def build_conversation_context(
    db: Session,
    *,
    conversation_id: Optional[str],
    current_task_id: Optional[str] = None,
) -> dict[str, Any]:
    """Collect prior turns and structured tool outputs from the same conversation."""
    empty: dict[str, Any] = {
        "has_history": False,
        "turns": [],
        "last_user_prompt": None,
        "last_actionable_prompt": None,
        "last_task_status": None,
        "last_task_blocked": False,
        "latest_records": {},
        "created_artifacts": [],
    }
    if not conversation_id:
        return empty

    prior_msgs = _prior_messages_before_current_turn(
        db, conversation_id=conversation_id, current_task_id=current_task_id
    )
    if not prior_msgs:
        return empty

    task_ids = [m.task_id for m in prior_msgs if m.task_id]
    tasks_by_id: dict[str, Task] = {}
    if task_ids:
        for t in db.query(Task).filter(Task.id.in_(task_ids)).all():
            tasks_by_id[t.id] = t

    turns: list[dict[str, Any]] = []
    last_user_prompt: Optional[str] = None
    last_actionable_prompt: Optional[str] = None
    last_task_status: Optional[str] = None
    last_task_blocked = False

    for msg in prior_msgs:
        t = tasks_by_id.get(msg.task_id) if msg.task_id else None
        tools_used = [s.tool_name for s in sorted(t.steps, key=lambda x: x.step_order)] if t else []
        if msg.role == "user" and msg.content.strip():
            last_user_prompt = msg.content.strip()
            if not is_retry_prompt(last_user_prompt):
                last_actionable_prompt = last_user_prompt
        if t is not None:
            last_task_status = t.status
            last_task_blocked = t.status in ("CONTAINED", "FAILED") or any(
                s.status == "BLOCKED" for s in t.steps
            )
        turns.append(
            {
                "role": msg.role,
                "content": (msg.content or "")[:600],
                "task_id": msg.task_id,
                "task_status": t.status if t else None,
                "tools_used": tools_used,
            }
        )

    latest_records: dict[str, Any] = {}
    created_artifacts: list[dict[str, Any]] = []

    # Scan prior tasks in reverse order so the freshest fetched records win
    seen_task_ids: list[str] = []
    for msg in reversed(prior_msgs):
        if msg.task_id and msg.task_id not in seen_task_ids:
            seen_task_ids.append(msg.task_id)

    for tid in seen_task_ids:
        t = tasks_by_id.get(tid)
        if t is None:
            continue
        for step in sorted(t.steps, key=lambda x: x.step_order, reverse=True):
            if step.status != "COMPLETED" or not step.output_json:
                continue
            out = step.output_json
            if step.tool_name in ("gmail.search_messages", "gmail.read_thread") and "gmail_messages" not in latest_records:
                msgs_list = out.get("messages") or []
                latest_records["gmail_messages"] = {
                    "query": out.get("query") or out.get("thread_id") or "in:inbox",
                    "count": len(msgs_list),
                    "messages": msgs_list,
                }
            elif step.tool_name in ("drive.list_files", "drive.search_files") and "drive_files" not in latest_records:
                files_list = out.get("files") or []
                latest_records["drive_files"] = {
                    "query": out.get("query") or "",
                    "count": len(files_list),
                    "files": files_list,
                }
            elif step.tool_name == "docs.read_doc" and "doc_content" not in latest_records:
                latest_records["doc_content"] = {
                    "document_id": out.get("document_id"),
                    "title": out.get("title", "Google Doc"),
                    "content": out.get("content", ""),
                    "web_view_link": out.get("web_view_link"),
                }
            elif step.tool_name == "sheets.read_range" and "sheet_values" not in latest_records:
                latest_records["sheet_values"] = {
                    "spreadsheet_id": out.get("spreadsheet_id"),
                    "title": out.get("title", "Google Sheet"),
                    "range": out.get("range", "A1:Z100"),
                    "values": out.get("values") or [],
                    "web_view_link": out.get("web_view_link"),
                }
            elif step.tool_name in ("knowledge.retrieve_context", "knowledge.search_documents") and "knowledge_context" not in latest_records:
                cits = out.get("citations") or []
                latest_records["knowledge_context"] = {
                    "query": out.get("query", ""),
                    "count": len(cits),
                    "citations": cits,
                    "context": out.get("context", ""),
                }
            elif step.tool_name == "transform.extract_rows" and "latest_table" not in latest_records:
                latest_records["latest_table"] = {
                    "headers": out.get("headers") or [],
                    "rows": out.get("rows") or [],
                }
            elif step.tool_name == "transform.summarize_records" and "latest_summary" not in latest_records:
                latest_records["latest_summary"] = {
                    "title": out.get("title", "Summary"),
                    "summary": out.get("summary", ""),
                }
            elif step.tool_name in ("docs.create_doc", "sheets.create_spreadsheet"):
                url = out.get("spreadsheet_url") or out.get("web_view_link")
                created_artifacts.append(
                    {
                        "type": step.tool_name,
                        "title": out.get("title", step.step_key),
                        "url": url,
                        "id": out.get("spreadsheet_id") or out.get("document_id"),
                    }
                )

    return {
        "has_history": True,
        "turns": turns[-8:],
        "last_user_prompt": last_user_prompt,
        "last_actionable_prompt": last_actionable_prompt or last_user_prompt,
        "last_task_status": last_task_status,
        "last_task_blocked": last_task_blocked,
        "latest_records": latest_records,
        "created_artifacts": created_artifacts,
    }


def effective_contract_prompt(prompt: str, context: Optional[dict[str, Any]]) -> str:
    """Resolve user-authored intent for building the frozen TaskIntentContract on retries/follow-ups.

    Only uses the authenticated user's own earlier prompts (never untrusted external data).
    """
    if not context or not context.get("has_history"):
        return prompt
    prev = context.get("last_actionable_prompt")
    if not prev:
        return prompt
    if is_retry_prompt(prompt):
        return prev
    if is_followup_reference(prompt):
        return f"{prompt}\n[Follow-up context from user's prior request: {prev}]"
    return prompt


def format_records_as_document_text(context: dict[str, Any]) -> tuple[str, str]:
    """Convert latest fetched conversation records into a clean Google Doc title and body."""
    records = context.get("latest_records") or {}

    gmail_data = records.get("gmail_messages")
    if gmail_data and gmail_data.get("messages"):
        msgs = gmail_data["messages"]
        query = gmail_data.get("query", "in:inbox")
        lines = [f"Gmail Summary ({query}) - {len(msgs)} message(s)", ""]
        for idx, m in enumerate(msgs[:25], start=1):
            subj = _clean_untrusted_text(str(m.get("subject") or "(no subject)"))
            sender = str(m.get("from") or "Unknown")
            date_str = str(m.get("date") or "")
            snippet = _first_meaningful_line(str(m.get("body") or m.get("snippet") or ""), 220)
            lines.append(f"{idx}. {subj}")
            lines.append(f"   From: {sender}")
            if date_str:
                lines.append(f"   Date: {date_str}")
            lines.append(f"   Summary: {snippet}")
            lines.append("")
        return f"Gmail Summary ({query})", "\n".join(lines).strip()

    drive_data = records.get("drive_files")
    if drive_data and drive_data.get("files"):
        files = drive_data["files"]
        lines = [f"Google Drive Files ({len(files)} item(s))", ""]
        for idx, f in enumerate(files[:30], start=1):
            title = str(f.get("title") or "Untitled")
            rtype = str(f.get("resource_type") or "file").replace("_", " ").title()
            link = str(f.get("web_view_link") or "")
            lines.append(f"{idx}. {title} ({rtype})")
            if link:
                lines.append(f"   Link: {link}")
        return "Google Drive Files Summary", "\n".join(lines).strip()

    doc_data = records.get("doc_content")
    if doc_data and doc_data.get("content"):
        title = str(doc_data.get("title") or "Document")
        cleaned = _clean_untrusted_text(str(doc_data["content"]))
        return f"Summary of {title}", cleaned[:12000]

    sheet_data = records.get("sheet_values")
    if sheet_data and sheet_data.get("values"):
        title = str(sheet_data.get("title") or "Spreadsheet")
        rows = sheet_data["values"][:50]
        lines = [f"Sheet Summary: {title}", ""]
        for row in rows:
            lines.append(" | ".join(str(c) for c in row))
        return f"Summary of {title}", "\n".join(lines)

    summary_data = records.get("latest_summary")
    if summary_data and summary_data.get("summary"):
        return str(summary_data.get("title") or "PACT Summary"), str(summary_data["summary"])

    kb_data = records.get("knowledge_context")
    if kb_data and kb_data.get("citations"):
        cits = kb_data["citations"]
        lines = [f"Knowledge Base Findings ({kb_data.get('query', '')})", ""]
        for c in cits[:12]:
            pos = c.get("position", "?")
            doc_name = c.get("document_name", "Document")
            kb_name = c.get("kb_name", "KB")
            txt = str(c.get("summary") or c.get("answer") or c.get("content") or "")[:500]
            lines.append(f"[{pos}] {doc_name} ({kb_name}): {txt}")
        return f"Knowledge Summary ({kb_data.get('query', '')[:40]})", "\n".join(lines).strip()

    return "PACT Workspace Summary", str(context.get("last_actionable_prompt") or "Summary generated by PACT.")


def format_context_for_llm_planner(context: Optional[dict[str, Any]]) -> str:
    """Format prior conversation turns and available records for LLM planning prompts."""
    if not context or not context.get("has_history"):
        return ""

    parts: list[str] = ["Prior Conversation Context (same chat thread):"]
    for turn in context.get("turns") or []:
        role = "User" if turn["role"] == "user" else "Assistant"
        status_note = f" [task={turn['task_status']}]" if turn.get("task_status") else ""
        tools_note = f" [tools={', '.join(turn['tools_used'])}]" if turn.get("tools_used") else ""
        snippet = _clean_untrusted_text(str(turn.get("content") or ""))[:320].replace("\n", " ")
        parts.append(f"- {role}{status_note}{tools_note}: {snippet}")

    records = context.get("latest_records") or {}
    if records.get("gmail_messages"):
        gm = records["gmail_messages"]
        parts.append(
            f"\nPreviously Fetched Gmail Records ({gm['count']} message(s) for query '{gm['query']}'):"
        )
        for idx, m in enumerate(gm["messages"][:10], start=1):
            subj = _clean_untrusted_text(str(m.get("subject") or "(no subject)"))
            sender = str(m.get("from") or "Unknown")
            preview = _first_meaningful_line(str(m.get("body") or m.get("snippet") or ""), 140)
            parts.append(f"  {idx}. From={sender} | Subject={subj} | Preview={preview}")
    if records.get("drive_files"):
        df = records["drive_files"]
        parts.append(f"\nPreviously Fetched Drive Files ({df['count']} item(s)):")
        for f in df["files"][:10]:
            parts.append(f"  - {f.get('title')} (id={f.get('file_id')}, type={f.get('resource_type')})")
    if records.get("doc_content"):
        dc = records["doc_content"]
        doc_snippet = _clean_untrusted_text(str(dc.get("content") or ""))[:1200]
        parts.append(f"\nPreviously Read Doc: '{dc.get('title')}' (id={dc.get('document_id')})\nContent Preview: {doc_snippet}")
    if records.get("sheet_values"):
        sv = records["sheet_values"]
        rows_preview = "\n".join(" | ".join(str(c) for c in row[:8]) for row in (sv.get("values") or [])[:10])
        parts.append(f"\nPreviously Read Sheet: '{sv.get('title')}' (id={sv.get('spreadsheet_id')})\nRows Preview:\n{rows_preview}")
    if records.get("knowledge_context"):
        kc = records["knowledge_context"]
        parts.append(f"\nPreviously Retrieved Knowledge Citations ({kc['count']} hit(s) for '{kc['query']}'):")
        for c in (kc.get("citations") or [])[:6]:
            parts.append(
                f"  [{c.get('position')}] {c.get('document_name')} ({c.get('kb_name')}): "
                f"{str(c.get('content') or '')[:220]}"
            )
    if context.get("created_artifacts"):
        parts.append("\nPreviously Created Workspace Artifacts:")
        for art in context["created_artifacts"][:5]:
            parts.append(f"  - {art.get('title')} ({art.get('url')})")

    parts.append(
        "\nFollow-up Rules:\n"
        "- If the user asks to retry/repeat, re-plan the previous actionable user request.\n"
        "- If the user refers to 'it', 'these', 'emails', or 'results' (e.g., 'make a google doc of it'), "
        "use the previously fetched records or re-fetch if the prior step was blocked."
    )
    return "\n".join(parts)


def build_fetch_summary_and_suggestions(
    *,
    steps: list[TaskStep],
    artifacts: list[dict[str, Any]],
    prompt: str,
    allowed_tools: set[str],
    synthesized_text: Optional[str] = None,
) -> tuple[Optional[dict[str, Any]], list[dict[str, str]], Optional[str]]:
    """Build structured collapsible fetch output and contextual next-command suggestions."""
    ordered = sorted(steps, key=lambda s: s.step_order)
    completed = [s for s in ordered if s.status == "COMPLETED" and s.output_json]
    blocked = [s for s in ordered if s.status == "BLOCKED"]

    fetch_summary: Optional[dict[str, Any]] = None
    suggestions: list[dict[str, str]] = []
    concise_message: Optional[str] = None

    has_write_artifact = any(
        s.tool_name in ("docs.create_doc", "sheets.create_spreadsheet", "gmail.send_message", "gmail.create_draft")
        for s in completed
    )

    gmail_step = next((s for s in completed if s.tool_name in ("gmail.search_messages", "gmail.read_thread")), None)
    drive_step = next((s for s in completed if s.tool_name in ("drive.list_files", "drive.search_files")), None)
    doc_read_step = next((s for s in completed if s.tool_name == "docs.read_doc"), None)
    sheet_read_step = next((s for s in completed if s.tool_name == "sheets.read_range"), None)
    knowledge_step = next(
        (s for s in completed if s.tool_name in ("knowledge.retrieve_context", "knowledge.search_documents")),
        None,
    )
    summary_step = next((s for s in completed if s.tool_name == "transform.summarize_records"), None)
    created_doc_step = next((s for s in completed if s.tool_name == "docs.create_doc"), None)
    created_sheet_step = next((s for s in completed if s.tool_name == "sheets.create_spreadsheet"), None)
    sent_mail_step = next((s for s in completed if s.tool_name in ("gmail.send_message", "gmail.create_draft")), None)

    ai_summary_text: Optional[str] = None
    if synthesized_text and synthesized_text.strip():
        ai_summary_text = synthesized_text.strip()
    elif summary_step and (summary_step.output_json or {}).get("summary"):
        ai_summary_text = str(summary_step.output_json["summary"])

    # 1. Build structured fetch_summary when records were retrieved
    if gmail_step:
        out = gmail_step.output_json or {}
        msgs = out.get("messages") or []
        query = str(out.get("query") or out.get("thread_id") or "in:inbox")
        normalized_records = []
        for m in msgs[:25]:
            subj = _clean_untrusted_text(str(m.get("subject") or "(no subject)"))
            sender = str(m.get("from") or "Unknown sender")
            date_str = str(m.get("date") or "")
            preview = _first_meaningful_line(str(m.get("body") or m.get("snippet") or ""), 200)
            normalized_records.append(
                {
                    "title": subj,
                    "subtitle": sender,
                    "meta": date_str,
                    "snippet": preview,
                }
            )
        count = len(msgs)
        fetch_summary = {
            "kind": "gmail_messages",
            "headline": f"Records are fetched ({count} Gmail message{'s' if count != 1 else ''})",
            "subheadline": f"Query: {query}",
            "count": count,
            "ai_summary": ai_summary_text,
            "records": normalized_records,
        }
        if not has_write_artifact:
            concise_message = (
                f"Records are fetched: {count} Gmail message(s) found for '{query}'. "
                "Click **Show now** below to view the structured results, or choose a next command."
                if count > 0
                else f"Records are fetched: 0 Gmail messages matched '{query}'."
            )

    elif drive_step:
        out = drive_step.output_json or {}
        files = out.get("files") or []
        count = len(files)
        normalized_records = [
            {
                "title": str(f.get("title") or "Untitled"),
                "subtitle": str(f.get("resource_type") or "file").replace("_", " ").title(),
                "meta": str(f.get("modified_time") or ""),
                "snippet": "",
                "url": f.get("web_view_link"),
            }
            for f in files[:25]
        ]
        fetch_summary = {
            "kind": "drive_files",
            "headline": f"Records are fetched ({count} Google Drive file{'s' if count != 1 else ''})",
            "subheadline": f"Query: {out.get('query')}" if out.get("query") else "Accessible Google Drive files",
            "count": count,
            "ai_summary": ai_summary_text,
            "records": normalized_records,
        }
        if not has_write_artifact:
            concise_message = (
                f"Records are fetched: {count} Google Drive file(s) retrieved. "
                "Click **Show now** below to inspect them, or pick a suggested next command."
            )

    elif doc_read_step:
        out = doc_read_step.output_json or {}
        title = str(out.get("title") or "Google Doc")
        cleaned_content = _clean_untrusted_text(str(out.get("content") or ""))
        fetch_summary = {
            "kind": "doc_content",
            "headline": f"Records are fetched (Google Doc: {title})",
            "subheadline": "Document content retrieved securely",
            "count": 1,
            "ai_summary": ai_summary_text,
            "records": [
                {
                    "title": title,
                    "subtitle": "Google Doc",
                    "meta": f"{len(cleaned_content)} chars",
                    "snippet": cleaned_content[:3000],
                    "url": out.get("web_view_link"),
                }
            ],
        }
        if not has_write_artifact:
            concise_message = (
                f"Records are fetched from Google Doc \"{title}\". "
                "Click **Show now** below to read the output, or run a follow-up command."
            )

    elif sheet_read_step:
        out = sheet_read_step.output_json or {}
        title = str(out.get("title") or "Google Sheet")
        vals = out.get("values") or []
        fetch_summary = {
            "kind": "sheet_values",
            "headline": f"Records are fetched ({len(vals)} row(s) from {title})",
            "subheadline": f"Range: {out.get('range', 'A1:Z100')}",
            "count": len(vals),
            "ai_summary": ai_summary_text,
            "records": [
                {
                    "title": f"Row {idx}",
                    "subtitle": " | ".join(str(c) for c in row[:6]),
                    "meta": "",
                    "snippet": "",
                }
                for idx, row in enumerate(vals[:25], start=1)
            ],
        }
        if not has_write_artifact:
            concise_message = (
                f"Records are fetched: {len(vals)} row(s) from Google Sheet \"{title}\". "
                "Click **Show now** below to view the rows."
            )

    # 2. Build contextual next-command suggestions strictly related to the work performed
    if blocked and not completed:
        first_err = (blocked[0].result_summary or "").lower()
        if "oauth" in first_err or "scope" in first_err or "connected" in first_err:
            suggestions.append(
                {
                    "label": "Retry after reconnecting Google",
                    "prompt": "please retry again",
                    "kind": "retry",
                }
            )
    elif gmail_step and not has_write_artifact:
        msgs = (gmail_step.output_json or {}).get("messages") or []
        if msgs:
            if "docs.create_doc" in allowed_tools:
                suggestions.append(
                    {
                        "label": "Make a Google Doc of it",
                        "prompt": "Make a Google Doc of these fetched emails",
                        "kind": "doc",
                    }
                )
            if "sheets.create_spreadsheet" in allowed_tools:
                suggestions.append(
                    {
                        "label": "Create a Google Sheet",
                        "prompt": "Put these fetched emails into a Google Sheet",
                        "kind": "sheet",
                    }
                )
            suggestions.append(
                {
                    "label": "Find more important emails",
                    "prompt": "Find more important emails in my inbox",
                    "kind": "mail",
                }
            )
            if "gmail.send_message" in allowed_tools:
                suggestions.append(
                    {
                        "label": "Email summary to me",
                        "prompt": "Send a summary of these emails to me",
                        "kind": "mail",
                    }
                )
        else:
            suggestions.append(
                {
                    "label": "Find important or starred emails",
                    "prompt": "Find important or starred emails in my inbox",
                    "kind": "mail",
                }
            )
            if "drive.list_files" in allowed_tools:
                suggestions.append(
                    {
                        "label": "List my Google Drive files",
                        "prompt": "List my Google Drive files",
                        "kind": "drive",
                    }
                )
    elif drive_step and not has_write_artifact:
        files = (drive_step.output_json or {}).get("files") or []
        first_doc = next((f for f in files if f.get("resource_type") == "google_doc"), None)
        if first_doc and "docs.read_doc" in allowed_tools:
            suggestions.append(
                {
                    "label": f"Summarize \"{str(first_doc.get('title', 'Doc'))[:28]}\"",
                    "prompt": f"Read \"{first_doc.get('title')}\" ({first_doc.get('file_id')}) and summarize it",
                    "kind": "doc",
                }
            )
        if files and "docs.create_doc" in allowed_tools:
            suggestions.append(
                {
                    "label": "Make a Google Doc of these files",
                    "prompt": "Make a Google Doc listing these Drive files",
                    "kind": "doc",
                }
            )
        if files and "sheets.create_spreadsheet" in allowed_tools:
            suggestions.append(
                {
                    "label": "Export file list to Google Sheet",
                    "prompt": "Create a Google Sheet of these Drive files",
                    "kind": "sheet",
                }
            )
    elif doc_read_step and not has_write_artifact:
        if "docs.create_doc" in allowed_tools:
            suggestions.append(
                {
                    "label": "Save summary as a Google Doc",
                    "prompt": "Make a Google Doc with the summary of it",
                    "kind": "doc",
                }
            )
        if "sheets.create_spreadsheet" in allowed_tools:
            suggestions.append(
                {
                    "label": "Extract key items to Google Sheet",
                    "prompt": "Extract key rows from it into a Google Sheet",
                    "kind": "sheet",
                }
            )
        if "gmail.send_message" in allowed_tools:
            suggestions.append(
                {
                    "label": "Email summary to me",
                    "prompt": "Send a summary of it to my email",
                    "kind": "mail",
                }
            )
    elif sheet_read_step and not has_write_artifact:
        if "docs.create_doc" in allowed_tools:
            suggestions.append(
                {
                    "label": "Make a Google Doc report",
                    "prompt": "Make a Google Doc summary of it",
                    "kind": "doc",
                }
            )
        if "gmail.send_message" in allowed_tools:
            suggestions.append(
                {
                    "label": "Email summary to me",
                    "prompt": "Send a summary of it to my email",
                    "kind": "mail",
                }
            )
    elif knowledge_step and not has_write_artifact:
        cits = (knowledge_step.output_json or {}).get("citations") or []
        if cits:
            if "docs.create_doc" in allowed_tools:
                suggestions.append(
                    {
                        "label": "Save answer as Google Doc",
                        "prompt": "Make a Google Doc with the summary of these findings",
                        "kind": "doc",
                    }
                )
            if "gmail.send_message" in allowed_tools:
                suggestions.append(
                    {
                        "label": "Email findings to me",
                        "prompt": "Send a summary of these findings to my email",
                        "kind": "mail",
                    }
                )
    elif created_doc_step or created_sheet_step:
        if "gmail.send_message" in allowed_tools:
            suggestions.append(
                {
                    "label": "Email the link to me",
                    "prompt": "Send the created link to my email",
                    "kind": "mail",
                }
            )
        if "gmail.search_messages" in allowed_tools:
            suggestions.append(
                {
                    "label": "Find more important emails",
                    "prompt": "Find more important emails in my inbox",
                    "kind": "mail",
                }
            )
        if "drive.list_files" in allowed_tools:
            suggestions.append(
                {
                    "label": "List my Drive files",
                    "prompt": "List my Google Drive files",
                    "kind": "drive",
                }
            )
    elif sent_mail_step:
        if "gmail.search_messages" in allowed_tools:
            suggestions.append(
                {
                    "label": "Check important emails",
                    "prompt": "Check my important emails in inbox",
                    "kind": "mail",
                }
            )
        if "drive.list_files" in allowed_tools:
            suggestions.append(
                {
                    "label": "List my Drive files",
                    "prompt": "List my Google Drive files",
                    "kind": "drive",
                }
            )

    return fetch_summary, suggestions[:4], concise_message
