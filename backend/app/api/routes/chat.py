"""First-party chat: context-grounded multi-turn conversations + the
enhance-prompt canvas. Streaming follows the AI SDK UI Message Stream protocol
(https://ai-sdk.dev/docs/ai-sdk-ui/stream-protocol) so `useChat` can point
directly at this API with no Node proxy.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.api.dependencies import enforce_auth_write_rate_limit, enforce_gpt_rate_limit, get_current_user
from app.api.intelligence_dependencies import get_chat_service
from app.core.exceptions import ValidationError
from app.db.models.chat_conversation import ChatConversation
from app.db.models.chat_message import ChatMessage
from app.db.models.user import User
from app.services.chat_service import ChatService

router = APIRouter(prefix="/chat", tags=["chat"])


class CreateConversationRequest(BaseModel):
    project_id: UUID
    mode: str = Field(default="chat")


class RenameConversationRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)


class GenerateCanvasRequest(BaseModel):
    draft_text: str = Field(min_length=1, max_length=8000)
    target_agent: str | None = Field(default=None, max_length=32)


class UpdateCanvasRequest(BaseModel):
    content: str = Field(max_length=40000)
    checkpoint: bool = Field(default=False)
    label: str | None = Field(default=None, max_length=120)


def _conversation_payload(conversation: ChatConversation) -> dict[str, Any]:
    return {
        "id": str(conversation.id),
        "project_id": str(conversation.project_id),
        "mode": conversation.mode,
        "title": conversation.title,
        "canvas_content": conversation.canvas_content,
        "pinned_work_keys": conversation.pinned_work_keys,
        "created_at": conversation.created_at.isoformat() if conversation.created_at else None,
        "updated_at": conversation.updated_at.isoformat() if conversation.updated_at else None,
    }


def _message_payload(message: ChatMessage) -> dict[str, Any]:
    return {
        "id": str(message.id),
        "role": message.role,
        "content": message.content,
        "retrieved_context": message.retrieved_context,
        "created_at": message.created_at.isoformat() if message.created_at else None,
    }


def _extract_last_user_text(raw_messages: list[dict[str, Any]]) -> str:
    """Pull the newest user turn out of an AI SDK UIMessage[] body."""
    for msg in reversed(raw_messages):
        if msg.get("role") != "user":
            continue
        parts = msg.get("parts")
        if isinstance(parts, list):
            texts = [
                p.get("text", "") for p in parts if isinstance(p, dict) and p.get("type") == "text"
            ]
            joined = "".join(texts).strip()
            if joined:
                return joined
        content = msg.get("content")
        if isinstance(content, str) and content.strip():
            return content.strip()
    return ""


@router.post("/conversations")
async def create_conversation(
    body: CreateConversationRequest,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    chat_service: ChatService = Depends(get_chat_service),
) -> dict[str, Any]:
    conversation = await chat_service.create_conversation(
        current_user.id, project_id=body.project_id, mode=body.mode
    )
    return _conversation_payload(conversation)


@router.get("/conversations")
async def list_conversations(
    project_id: UUID | None = Query(default=None),
    mode: str | None = Query(default=None),
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    chat_service: ChatService = Depends(get_chat_service),
) -> list[dict[str, Any]]:
    conversations = await chat_service.list_conversations(
        current_user.id, project_id=project_id, mode=mode
    )
    return [_conversation_payload(c) for c in conversations]


@router.get("/conversations/{conversation_id}")
async def get_conversation(
    conversation_id: UUID,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    chat_service: ChatService = Depends(get_chat_service),
) -> dict[str, Any]:
    conversation, messages = await chat_service.get_conversation(current_user.id, conversation_id)
    payload = _conversation_payload(conversation)
    payload["messages"] = [_message_payload(m) for m in messages]
    return payload


@router.patch("/conversations/{conversation_id}")
async def rename_conversation(
    conversation_id: UUID,
    body: RenameConversationRequest,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    chat_service: ChatService = Depends(get_chat_service),
) -> dict[str, Any]:
    conversation = await chat_service.rename_conversation(current_user.id, conversation_id, body.title)
    return _conversation_payload(conversation)


@router.delete("/conversations/{conversation_id}", status_code=204)
async def delete_conversation(
    conversation_id: UUID,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    chat_service: ChatService = Depends(get_chat_service),
) -> None:
    await chat_service.delete_conversation(current_user.id, conversation_id)


def _ai_sdk_stream(parts: Any) -> StreamingResponse:
    async def event_stream():
        async for part in parts:
            yield f"data: {json.dumps(part)}\n\n"
            await asyncio.sleep(0)
        yield "data: [DONE]\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "x-vercel-ai-ui-message-stream": "v1",
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Pragma": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/conversations/{conversation_id}/messages")
async def post_message(
    conversation_id: UUID,
    request: Request,
    _rate_limit: None = Depends(enforce_gpt_rate_limit),
    current_user: User = Depends(get_current_user),
    chat_service: ChatService = Depends(get_chat_service),
) -> StreamingResponse:
    body = await request.json()
    raw_messages = body.get("messages") or []
    user_text = _extract_last_user_text(raw_messages)
    if not user_text:
        raise ValidationError("No user message text found in request body")

    return _ai_sdk_stream(chat_service.stream_reply(current_user.id, conversation_id, user_text))


@router.post("/conversations/{conversation_id}/canvas/generate")
async def generate_canvas(
    conversation_id: UUID,
    body: GenerateCanvasRequest,
    _rate_limit: None = Depends(enforce_gpt_rate_limit),
    current_user: User = Depends(get_current_user),
    chat_service: ChatService = Depends(get_chat_service),
) -> StreamingResponse:
    return _ai_sdk_stream(
        chat_service.generate_canvas(
            current_user.id,
            conversation_id,
            body.draft_text,
            target_agent=body.target_agent,
        )
    )


@router.patch("/conversations/{conversation_id}/canvas")
async def update_canvas(
    conversation_id: UUID,
    body: UpdateCanvasRequest,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    chat_service: ChatService = Depends(get_chat_service),
) -> dict[str, Any]:
    conversation = await chat_service.update_canvas(
        current_user.id,
        conversation_id,
        body.content,
        checkpoint=body.checkpoint,
        label=body.label,
    )
    return _conversation_payload(conversation)


@router.get("/conversations/{conversation_id}/canvas/revisions")
async def list_canvas_revisions(
    conversation_id: UUID,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    chat_service: ChatService = Depends(get_chat_service),
) -> list[dict[str, Any]]:
    return await chat_service.list_canvas_revisions(current_user.id, conversation_id)


@router.post("/conversations/{conversation_id}/canvas/revisions/{revision_id}/restore")
async def restore_canvas_revision(
    conversation_id: UUID,
    revision_id: str,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    chat_service: ChatService = Depends(get_chat_service),
) -> dict[str, Any]:
    conversation = await chat_service.restore_canvas_revision(
        current_user.id, conversation_id, revision_id
    )
    return _conversation_payload(conversation)
