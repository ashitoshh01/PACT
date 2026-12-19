import asyncio
import json

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import authenticate_sse_user, get_current_user
from app.models.common import utcnow
from app.models.security import Notification
from app.models.user import User
from app.schemas.security import NotificationResponse
from app.services.event_service import broadcaster

router = APIRouter(tags=["events"])


@router.get("/events/stream")
async def workspace_event_stream(
    request: Request,
):
    """Workspace-wide SSE stream delivering live notifications and progress across tasks."""
    current_user = authenticate_sse_user(request)
    user_id = current_user.id
    user_env = current_user.environment
    queue = broadcaster.subscribe_user(user_id)

    async def event_generator():
        try:
            yield f"event: connected\ndata: {json.dumps({'user_id': user_id, 'environment': user_env})}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=15.0)
                    if item.get("environment") == user_env:
                        yield f"id: {item.get('event_id', '')}\nevent: workspace_event\ndata: {json.dumps(item)}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            broadcaster.unsubscribe_user(user_id, queue)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/notifications")
def list_notifications(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    items = (
        db.query(Notification)
        .filter(Notification.user_id == current_user.id)
        .order_by(Notification.created_at.desc())
        .limit(40)
        .all()
    )
    unread_count = sum(1 for n in items if n.read_at is None)
    return {
        "unread_count": unread_count,
        "items": [
            NotificationResponse(
                id=n.id,
                task_id=n.task_id,
                event_id=n.event_id,
                title=n.title,
                message=n.message,
                severity=n.severity,
                read_at=n.read_at,
                created_at=n.created_at,
            )
            for n in items
        ],
    }


@router.post("/notifications/{notification_id}/read")
def mark_notification_read(
    notification_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    item = db.get(Notification, notification_id)
    if item and item.user_id == current_user.id and item.read_at is None:
        item.read_at = utcnow()
        db.commit()
    return {"status": "ok"}


@router.post("/notifications/read-all")
def mark_all_notifications_read(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    now = utcnow()
    items = (
        db.query(Notification)
        .filter(Notification.user_id == current_user.id, Notification.read_at.is_(None))
        .all()
    )
    for n in items:
        n.read_at = now
    db.commit()
    return {"marked_read": len(items)}
