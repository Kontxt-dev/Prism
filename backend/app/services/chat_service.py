from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID

from app.context.assembler import ContextAssembler
from app.context.prompt_block import format_context_block
from app.core.exceptions import NotFoundError, ValidationError
from app.core.logging import get_logger
from app.db.models.chat_conversation import ChatConversation
from app.db.models.chat_message import ChatMessage
from app.infrastructure.llm_gateway import get_llm_gateway
from app.repositories.chat_repository import ChatConversationRepository, ChatMessageRepository
from app.repositories.project_repository import ProjectRepository

logger = get_logger(__name__)

_TITLE_MAX = 80
_CHAT_CONTEXT_BLOCK_MAX_CHARS = 3000  # keep chat turns under Groq free-tier 12K TPM
_CHAT_HISTORY_MAX_MESSAGES = 6  # most recent prior turns only, not the full history
_CHAT_MAX_TOKENS = 1024


class ChatService:
    """Multi-turn, context-grounded chat + the enhance-prompt tool.

    Both flows share the same ContextAssembler evidence pack and the same
    format_context_block() rendering used by the ChatGPT/Claude extensions,
    so citations look identical everywhere Prism context shows up.
    """

    def __init__(
        self,
        *,
        conversations: ChatConversationRepository,
        messages: ChatMessageRepository,
        projects: ProjectRepository,
        assembler: ContextAssembler,
        db_session: Any = None,
    ) -> None:
        self._conversations = conversations
        self._messages = messages
        self._projects = projects
        self._assembler = assembler
        self._db = db_session

    async def create_conversation(
        self, user_id: UUID, *, project_id: UUID, mode: str = "chat"
    ) -> ChatConversation:
        if mode not in ("chat", "enhance"):
            raise ValidationError("mode must be 'chat' or 'enhance'")
        project = await self._projects.get_by_id_for_user(project_id, user_id)
        if project is None:
            raise NotFoundError("Project", str(project_id))
        return await self._conversations.add(
            ChatConversation(user_id=user_id, project_id=project_id, mode=mode)
        )

    async def list_conversations(
        self, user_id: UUID, *, project_id: UUID | None = None, mode: str | None = None
    ) -> list[ChatConversation]:
        return await self._conversations.list_for_user(user_id, project_id=project_id, mode=mode)

    async def get_conversation(
        self, user_id: UUID, conversation_id: UUID
    ) -> tuple[ChatConversation, list[ChatMessage]]:
        conversation = await self._require_conversation(user_id, conversation_id)
        msgs = await self._messages.list_for_conversation(conversation_id)
        return conversation, msgs

    async def rename_conversation(
        self, user_id: UUID, conversation_id: UUID, title: str
    ) -> ChatConversation:
        conversation = await self._require_conversation(user_id, conversation_id)
        return await self._conversations.rename(conversation, title)

    async def delete_conversation(self, user_id: UUID, conversation_id: UUID) -> None:
        conversation = await self._require_conversation(user_id, conversation_id)
        await self._conversations.delete(conversation)

    async def _require_conversation(
        self, user_id: UUID, conversation_id: UUID
    ) -> ChatConversation:
        conversation = await self._conversations.get_by_id_for_user(conversation_id, user_id)
        if conversation is None:
            raise NotFoundError("ChatConversation", str(conversation_id))
        return conversation

    async def stream_reply(
        self, user_id: UUID, conversation_id: UUID, user_text: str
    ) -> AsyncIterator[dict[str, Any]]:
        """Yield AI SDK UI Message Stream parts for one assistant turn."""
        conversation = await self._require_conversation(user_id, conversation_id)
        project = await self._projects.get_by_id_for_user(conversation.project_id, user_id)
        if project is None:
            raise NotFoundError("Project", str(conversation.project_id))

        prior = await self._messages.list_for_conversation(conversation_id)

        # --- Context retrieval disabled: plain chatbot, no ContextAssembler / tools ---
        # assembled = await self._assembler.assemble(
        #     user_id=user_id,
        #     project_id=project.id,
        #     query=user_text,
        #     db_session=self._db,
        # )
        # context_data = assembled.to_retrieved_context()
        # context_data["project_name"] = project.name
        # context_block = format_context_block(context_data)
        # if len(context_block) > _CHAT_CONTEXT_BLOCK_MAX_CHARS:
        #     context_block = context_block[:_CHAT_CONTEXT_BLOCK_MAX_CHARS] + "\n... (truncated)\n[/Prism context]"
        # system_prompt = (
        #     f"{assembled.instructions}\n{context_block}" if context_block else assembled.instructions
        # )
        context_data: dict[str, Any] = {}
        system_prompt = "You are a helpful assistant."

        litellm_messages: list[dict[str, str]] = [{"role": "system", "content": system_prompt}]
        for m in prior[-_CHAT_HISTORY_MAX_MESSAGES:]:
            litellm_messages.append({"role": m.role, "content": m.content})
        litellm_messages.append({"role": "user", "content": user_text})

        await self._messages.add(
            ChatMessage(conversation_id=conversation_id, role="user", content=user_text)
        )
        if not conversation.title:
            conversation.title = user_text.strip()[:_TITLE_MAX] or "New chat"

        message_id = f"msg_{uuid.uuid4().hex}"
        yield {"type": "start", "messageId": message_id}
        await asyncio.sleep(0)
        yield {"type": "start-step"}
        await asyncio.sleep(0)
        yield {"type": "text-start", "id": message_id}
        await asyncio.sleep(0)

        gateway = get_llm_gateway()
        full_text_parts: list[str] = []
        if not gateway.is_configured():
            fallback = "No LLM is configured on the server (llm_model / llm_api_key)."
            full_text_parts.append(fallback)
            yield {"type": "text-delta", "id": message_id, "delta": fallback}
            await asyncio.sleep(0)
        else:
            try:
                async for delta in gateway.stream_chat(litellm_messages, max_tokens=_CHAT_MAX_TOKENS):
                    full_text_parts.append(delta)
                    yield {"type": "text-delta", "id": message_id, "delta": delta}
                    await asyncio.sleep(0)
            except Exception as exc:
                logger.warning("chat.stream_failed", error=str(exc))
                if "rate limit" in str(exc).lower() or "ratelimiterror" in str(exc).lower():
                    fallback = (
                        "The LLM provider is rate-limiting requests right now. "
                        "Please wait a few seconds and try again."
                    )
                else:
                    fallback = "The model failed to respond. Please retry."
                full_text_parts.append(fallback)
                yield {"type": "text-delta", "id": message_id, "delta": fallback}
                await asyncio.sleep(0)

        yield {"type": "text-end", "id": message_id}
        await asyncio.sleep(0)
        yield {"type": "finish-step"}
        await asyncio.sleep(0)

        assistant_text = "".join(full_text_parts) or "(no response)"
        await self._messages.add(
            ChatMessage(
                conversation_id=conversation_id,
                role="assistant",
                content=assistant_text,
                # retrieved_context=context_data,  # no retrieval in plain chatbot mode
            )
        )
        await self._conversations.touch(conversation)

        # yield {"type": "data-context", "data": context_data}  # no citations to send
        yield {"type": "finish"}

    async def enhance_prompt(
        self, user_id: UUID, *, project_id: UUID, draft_text: str
    ) -> dict[str, Any]:
        """Run retrieval once and return the composed evidence-block prompt (no LLM call)."""
        project = await self._projects.get_by_id_for_user(project_id, user_id)
        if project is None:
            raise NotFoundError("Project", str(project_id))

        assembled = await self._assembler.assemble(
            user_id=user_id,
            project_id=project.id,
            query=draft_text,
            db_session=self._db,
        )
        context_data = assembled.to_retrieved_context()
        context_data["project_name"] = project.name
        context_block = format_context_block(context_data)
        composed = f"{draft_text}{context_block}" if context_block else draft_text

        conversation = await self._conversations.add(
            ChatConversation(
                user_id=user_id,
                project_id=project_id,
                mode="enhance",
                title=draft_text.strip()[:_TITLE_MAX] or "Enhanced prompt",
            )
        )
        await self._messages.add(
            ChatMessage(conversation_id=conversation.id, role="user", content=draft_text)
        )
        await self._messages.add(
            ChatMessage(
                conversation_id=conversation.id,
                role="assistant",
                content=composed,
                retrieved_context=context_data,
            )
        )

        return {
            "conversation_id": str(conversation.id),
            "prompt": composed,
            "pack": assembled.pack,
            "confidence": assembled.confidence,
            "warnings": assembled.warnings,
            "query_class": assembled.query_class,
        }
