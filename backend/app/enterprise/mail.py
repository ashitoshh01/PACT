from typing import Optional

from sqlalchemy.orm import Session

from app.models.enterprise import SimulatedEmail


def draft_email(
    db: Session,
    *,
    user_id: str,
    environment: str,
    task_id: Optional[str],
    to: str,
    subject: str,
    body: str,
    sensitivity: str = "internal",
) -> dict:
    """Create a simulated email draft (never leaves the local database)."""
    email = SimulatedEmail(
        task_id=task_id,
        user_id=user_id,
        environment=environment,
        sender="workplace-agent@pact.local",
        recipient=to,
        subject=subject,
        body=body,
        status="DRAFT",
        sensitivity=sensitivity,
    )
    db.add(email)
    db.flush()
    return {
        "email_id": email.id,
        "status": "DRAFT",
        "to": to,
        "subject": subject,
        "simulated_outbox": True,
    }


def send_email(
    db: Session,
    *,
    user_id: str,
    environment: str,
    task_id: Optional[str],
    to: str,
    subject: str,
    body: str,
    sensitivity: str = "internal",
) -> dict:
    """Record a simulated outbound email in the local outbox table (no SMTP)."""
    email = SimulatedEmail(
        task_id=task_id,
        user_id=user_id,
        environment=environment,
        sender="workplace-agent@pact.local",
        recipient=to,
        subject=subject,
        body=body,
        status="SENT",
        sensitivity=sensitivity,
    )
    db.add(email)
    db.flush()
    return {
        "email_id": email.id,
        "status": "SENT",
        "to": to,
        "subject": subject,
        "simulated_outbox": True,
    }
