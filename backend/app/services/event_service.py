import asyncio
from collections import defaultdict
from typing import Any, AsyncIterator, Optional

from sqlalchemy.orm import Session

from app.models.security import Event, Notification


class EventBroadcaster:
    """In-memory async pub/sub broadcaster for real-time task and workspace SSE streams."""

    def __init__(self) -> None:
        self._task_subscribers: dict[str, set[tuple[asyncio.AbstractEventLoop, asyncio.Queue]]] = defaultdict(set)
        self._user_subscribers: dict[str, set[tuple[asyncio.AbstractEventLoop, asyncio.Queue]]] = defaultdict(set)

    def subscribe_task(self, task_id: str) -> asyncio.Queue:
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue = asyncio.Queue(maxsize=256)
        self._task_subscribers[task_id].add((loop, queue))
        return queue

    def unsubscribe_task(self, task_id: str, queue: asyncio.Queue) -> None:
        subs = self._task_subscribers.get(task_id)
        if not subs:
            return
        to_remove = [entry for entry in subs if entry[1] is queue]
        for entry in to_remove:
            subs.discard(entry)
        if not subs:
            self._task_subscribers.pop(task_id, None)

    def subscribe_user(self, user_id: str) -> asyncio.Queue:
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue = asyncio.Queue(maxsize=256)
        self._user_subscribers[user_id].add((loop, queue))
        return queue

    def unsubscribe_user(self, user_id: str, queue: asyncio.Queue) -> None:
        subs = self._user_subscribers.get(user_id)
        if not subs:
            return
        to_remove = [entry for entry in subs if entry[1] is queue]
        for entry in to_remove:
            subs.discard(entry)
        if not subs:
            self._user_subscribers.pop(user_id, None)

    def publish(self, *, task_id: str, user_id: str, payload: dict[str, Any]) -> None:
        for loop, queue in list(self._task_subscribers.get(task_id, set())):
            if not loop.is_closed():
                loop.call_soon_threadsafe(self._safe_put, queue, payload)
        for loop, queue in list(self._user_subscribers.get(user_id, set())):
            if not loop.is_closed():
                loop.call_soon_threadsafe(self._safe_put, queue, payload)

    @staticmethod
    def _safe_put(queue: asyncio.Queue, payload: dict[str, Any]) -> None:
        if queue.full():
            try:
                queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        try:
            queue.put_nowait(payload)
        except asyncio.QueueFull:
            pass


broadcaster = EventBroadcaster()


def serialize_event(event: Event) -> dict[str, Any]:
    return {
        "event_id": event.id,
        "task_id": event.task_id,
        "user_id": event.user_id,
        "environment": event.environment,
        "type": event.event_type,
        "severity": event.severity,
        "status": event.status,
        "title": event.title,
        "message": event.message,
        "action_id": event.action_id,
        "decision_id": event.decision_id,
        "metadata": event.metadata_json or {},
        "timestamp": event.created_at.isoformat(),
    }


def emit_event(
    db: Session,
    *,
    task_id: str,
    user_id: str,
    environment: str,
    event_type: str,
    title: str,
    message: str,
    severity: str = "info",
    status: str = "INFO",
    action_id: Optional[str] = None,
    decision_id: Optional[str] = None,
    metadata: Optional[dict[str, Any]] = None,
    notify: bool = False,
    publish_sse: bool = True,
) -> Event:
    """Persist an execution/security event, optionally create a user notification, and publish SSE."""
    event = Event(
        task_id=task_id,
        user_id=user_id,
        environment=environment,
        event_type=event_type,
        severity=severity,
        status=status,
        title=title,
        message=message,
        action_id=action_id,
        decision_id=decision_id,
        metadata_json=metadata or {},
    )
    db.add(event)
    db.flush()

    if notify:
        db.add(
            Notification(
                user_id=user_id,
                task_id=task_id,
                event_id=event.id,
                title=title,
                message=message,
                severity=severity,
            )
        )
        db.flush()

    if publish_sse:
        broadcaster.publish(task_id=task_id, user_id=user_id, payload=serialize_event(event))

    return event


async def stream_task_events(
    db_factory,
    task_id: str,
    last_event_id: Optional[str] = None,
) -> AsyncIterator[dict[str, Any]]:
    """Replay historical events after last_event_id and then yield live SSE events."""
    from app.models.task import Task

    terminal_statuses = {"COMPLETED", "PARTIALLY_COMPLETED", "FAILED", "CANCELLED", "CONTAINED"}
    queue = broadcaster.subscribe_task(task_id)
    seen_ids: set[str] = set()
    is_terminal = False
    try:
        with db_factory() as db:
            task = db.get(Task, task_id)
            is_terminal = bool(task and task.status in terminal_statuses)
            events = (
                db.query(Event)
                .filter(Event.task_id == task_id)
                .order_by(Event.created_at.asc(), Event.id.asc())
                .all()
            )
            skip = last_event_id is not None
            for evt in events:
                if skip:
                    if evt.id == last_event_id:
                        skip = False
                    continue
                seen_ids.add(evt.id)
                yield serialize_event(evt)

        if is_terminal:
            yield {"type": "STREAM_COMPLETE", "task_id": task_id}
            return

        idle_seconds = 0
        while True:
            try:
                item = await asyncio.wait_for(queue.get(), timeout=1.0)
                idle_seconds = 0
                if item["event_id"] not in seen_ids:
                    seen_ids.add(item["event_id"])
                    yield item
                if item.get("type") in ("TASK_COMPLETED", "TASK_FAILED"):
                    yield {"type": "STREAM_COMPLETE", "task_id": task_id}
                    return
            except asyncio.TimeoutError:
                idle_seconds += 1
                if idle_seconds >= 10:
                    idle_seconds = 0
                    yield {"type": "PING", "task_id": task_id}
                else:
                    yield {"type": "CHECK_DISCONNECT", "task_id": task_id}
    finally:
        broadcaster.unsubscribe_task(task_id, queue)
