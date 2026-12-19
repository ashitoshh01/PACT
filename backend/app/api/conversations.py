from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.agent.orchestrator import schedule_task_execution
from app.api.serializers import serialize_task_detail, serialize_task_details_batch
from app.core.database import get_db
from app.core.security import get_current_user
from app.models.common import utcnow
from app.models.conversation import Conversation, Message
from app.models.task import Task
from app.models.user import User
from app.schemas.v2 import (
    ChatMessageCreateRequest,
    ChatMessageResponse,
    ConversationCreateRequest,
    ConversationDetailResponse,
    ConversationSummaryResponse,
    ConversationUpdateRequest,
)
from app.services.task_service import create_task


router = APIRouter(prefix="/conversations", tags=["conversations"])


def _get_owned_conversation(db: Session, conv_id: str, user: User) -> Conversation:
    conv = db.get(Conversation, conv_id)
    if conv is None or conv.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
    return conv


def _serialize_message(db: Session, msg: Message) -> ChatMessageResponse:
    task_detail = None
    if msg.task_id:
        task_obj = db.get(Task, msg.task_id)
        if task_obj is not None and task_obj.user_id == msg.user_id:
            task_detail = serialize_task_detail(db, task_obj)
    return ChatMessageResponse(
        id=msg.id,
        conversation_id=msg.conversation_id,
        role=msg.role,
        content=msg.content,
        task_id=msg.task_id,
        artifacts_json=msg.artifacts_json or {},
        task=task_detail,
        created_at=msg.created_at,
    )


@router.get("", response_model=list[ConversationSummaryResponse])
def list_conversations(
    include_archived: bool = False,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    q = db.query(Conversation).filter(Conversation.user_id == current_user.id)
    if not include_archived:
        q = q.filter(Conversation.is_archived.is_(False))
    rows = q.order_by(Conversation.pinned.desc(), Conversation.updated_at.desc()).limit(100).all()
    conv_ids = [c.id for c in rows]
    counts: dict[str, int] = {}
    if conv_ids:
        counts = {
            cid: int(cnt)
            for cid, cnt in (
                db.query(Message.conversation_id, func.count(Message.id))
                .filter(Message.conversation_id.in_(conv_ids))
                .group_by(Message.conversation_id)
                .all()
            )
        }
    return [
        ConversationSummaryResponse(
            id=c.id,
            title=c.title,
            pinned=c.pinned,
            is_archived=c.is_archived,
            created_at=c.created_at,
            updated_at=c.updated_at,
            message_count=counts.get(c.id, 0),
        )
        for c in rows
    ]


@router.post("", response_model=ConversationSummaryResponse, status_code=status.HTTP_201_CREATED)
def create_conversation(
    payload: ConversationCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    conv = Conversation(
        user_id=current_user.id,
        title=payload.title.strip() or "New Agent Chat",
    )
    db.add(conv)
    db.commit()
    db.refresh(conv)
    return ConversationSummaryResponse(
        id=conv.id,
        title=conv.title,
        pinned=conv.pinned,
        is_archived=conv.is_archived,
        created_at=conv.created_at,
        updated_at=conv.updated_at,
        message_count=0,
    )


@router.get("/{conversation_id}", response_model=ConversationDetailResponse)
def get_conversation(
    conversation_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    conv = _get_owned_conversation(db, conversation_id, current_user)
    msgs = (
        db.query(Message)
        .filter(Message.conversation_id == conv.id)
        .order_by(Message.created_at.asc())
        .all()
    )
    task_ids = list({m.task_id for m in msgs if m.task_id})
    task_details_map = {}
    if task_ids:
        task_objs = (
            db.query(Task)
            .filter(Task.id.in_(task_ids), Task.user_id == current_user.id)
            .all()
        )
        task_details_map = serialize_task_details_batch(db, task_objs)
    return ConversationDetailResponse(
        id=conv.id,
        title=conv.title,
        pinned=conv.pinned,
        is_archived=conv.is_archived,
        created_at=conv.created_at,
        updated_at=conv.updated_at,
        message_count=len(msgs),
        messages=[
            ChatMessageResponse(
                id=m.id,
                conversation_id=m.conversation_id,
                role=m.role,
                content=m.content,
                task_id=m.task_id,
                artifacts_json=m.artifacts_json or {},
                task=task_details_map.get(m.task_id) if m.task_id else None,
                created_at=m.created_at,
            )
            for m in msgs
        ],
    )


@router.patch("/{conversation_id}", response_model=ConversationSummaryResponse)
def update_conversation(
    conversation_id: str,
    payload: ConversationUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    conv = _get_owned_conversation(db, conversation_id, current_user)
    if payload.title is not None:
        conv.title = payload.title.strip()
    if payload.pinned is not None:
        conv.pinned = payload.pinned
    if payload.is_archived is not None:
        conv.is_archived = payload.is_archived
    conv.updated_at = utcnow()
    db.commit()
    db.refresh(conv)
    msg_count = db.query(func.count(Message.id)).filter(Message.conversation_id == conv.id).scalar() or 0
    return ConversationSummaryResponse(
        id=conv.id,
        title=conv.title,
        pinned=conv.pinned,
        is_archived=conv.is_archived,
        created_at=conv.created_at,
        updated_at=conv.updated_at,
        message_count=int(msg_count),
    )


@router.delete("/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_conversation(
    conversation_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    conv = _get_owned_conversation(db, conversation_id, current_user)
    db.delete(conv)
    db.commit()


@router.post("/{conversation_id}/messages", response_model=ChatMessageResponse, status_code=status.HTTP_201_CREATED)
async def send_chat_message(
    conversation_id: str,
    payload: ChatMessageCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Post a user prompt into a chat thread, create a TaskIntentContract-backed Task, and launch the agent."""
    conv = _get_owned_conversation(db, conversation_id, current_user)
    prompt = payload.content.strip()

    # Auto-title new conversations from the first user prompt
    if conv.title == "New Agent Chat" or db.query(Message.id).filter(Message.conversation_id == conv.id).first() is None:
        conv.title = prompt[:72] + ("..." if len(prompt) > 72 else "")
    conv.updated_at = utcnow()

    user_msg = Message(
        conversation_id=conv.id,
        user_id=current_user.id,
        role="user",
        content=prompt,
    )
    db.add(user_msg)
    db.flush()

    task = create_task(
        db,
        user=current_user,
        title=prompt[:90],
        description=prompt,
        scenario_type="auto",
        priority=payload.priority,
        conversation_id=conv.id,
        run_mode="live_google",
        pinned_kb_ids=payload.kb_ids or None,
    )

    assistant_msg = Message(
        conversation_id=conv.id,
        user_id=current_user.id,
        role="assistant",
        content="Planning and authorizing steps through PACT 4D Gateway...",
        task_id=task.id,
        artifacts_json={"items": []},
    )
    db.add(assistant_msg)
    db.commit()
    db.refresh(assistant_msg)

    if payload.auto_run:
        schedule_task_execution(task.id)
    return _serialize_message(db, assistant_msg)
