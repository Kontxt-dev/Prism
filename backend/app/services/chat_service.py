from __future__ import annotations

import asyncio
import json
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
_CHAT_CONTEXT_BLOCK_MAX_CHARS = 3000
_CHAT_HISTORY_MAX_MESSAGES = 6
_MAX_TOOL_ROUNDS = 3
_TOOL_SEARCH_LIMIT = 6

_TOOL_SYSTEM_PROMPT = (
    "You are Prism, a coding assistant for this project. You have a search_codebase tool "
    "that retrieves grounded evidence (file paths, line ranges, code) from this project's "
    "index. Call it only when answering requires specific facts about THIS project's code, "
    "architecture, or conventions that you don't already have from earlier in this "
    "conversation — not for greetings, general programming knowledge, or small talk. "
    "You may call it more than once in the same turn if one search surfaces something you "
    "need to look up further (e.g. a ticket that references a symbol you haven't seen yet) — "
    "but stop searching once you have enough evidence to answer. "
    "When you use retrieved evidence, cite file paths and line ranges."
)

_SEARCH_TOOL = {
    "type": "function",
    "function": {
        "name": "search_codebase",
        "description": (
            "Search this project's indexed codebase for relevant code, symbols, "
            "architecture, or conventions. Returns cited evidence."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Focused search query describing what to find in the codebase.",
                }
            },
            "required": ["query"],
        },
    },
}


def _merge_retrieved_context(base: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    if not base:
        return new
    merged = dict(new)
    symbols = list(base.get("symbols") or [])
    seen = {(s.get("qualified_name"), s.get("file_path")) for s in symbols}
    for s in new.get("symbols") or []:
        key = (s.get("qualified_name"), s.get("file_path"))
        if key not in seen:
            symbols.append(s)
            seen.add(key)
    merged["symbols"] = symbols
    merged["warnings"] = list(
        dict.fromkeys((base.get("warnings") or []) + (new.get("warnings") or []))
    )
    return merged


class ChatService:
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
        conversation = await self._require_conversation(user_id, conversation_id)
        project = await self._projects.get_by_id_for_user(conversation.project_id, user_id)
        if project is None:
            raise NotFoundError("Project", str(conversation.project_id))

        prior = await self._messages.list_for_conversation(conversation_id)

        litellm_messages: list[dict[str, Any]] = [{"role": "system", "content": _TOOL_SYSTEM_PROMPT}]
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

        gateway = get_llm_gateway()
        full_text_parts: list[str] = []
        context_data: dict[str, Any] = {}

        if not gateway.is_configured():
            yield {"type": "start-step"}
            yield {"type": "text-start", "id": message_id}
            fallback = "No LLM is configured on the server (llm_model / llm_api_key)."
            full_text_parts.append(fallback)
            yield {"type": "text-delta", "id": message_id, "delta": fallback}
            yield {"type": "text-end", "id": message_id}
            yield {"type": "finish-step"}
            await asyncio.sleep(0)
        else:
            try:
                tool_rounds = 0
                decision = await gateway.chat_with_tools(litellm_messages, tools=[_SEARCH_TOOL])

                while (
                    decision
                    and (decision.get("tool_calls") or [])
                    and tool_rounds < _MAX_TOOL_ROUNDS
                ):
                    tool_rounds += 1
                    call = decision["tool_calls"][0]
                    call_id = call["id"]
                    try:
                        args = json.loads(call.get("arguments") or "{}")
                    except json.JSONDecodeError:
                        args = {}
                    search_query = (args.get("query") or "").strip() or user_text

                    yield {"type": "start-step"}
                    await asyncio.sleep(0)
                    yield {
                        "type": "tool-input-start",
                        "toolCallId": call_id,
                        "toolName": "search_codebase",
                        "dynamic": True,
                    }
                    await asyncio.sleep(0)
                    yield {
                        "type": "tool-input-available",
                        "toolCallId": call_id,
                        "toolName": "search_codebase",
                        "input": {"query": search_query},
                        "dynamic": True,
                    }
                    await asyncio.sleep(0)

                    try:
                        assembled = await self._assembler.assemble(
                            user_id=user_id,
                            project_id=project.id,
                            query=search_query,
                            db_session=self._db,
                            limit=_TOOL_SEARCH_LIMIT,
                            self_correct=False,
                        )
                        round_context = assembled.to_retrieved_context()
                        round_context["project_name"] = project.name
                        context_block = format_context_block(round_context)
                        if len(context_block) > _CHAT_CONTEXT_BLOCK_MAX_CHARS:
                            context_block = (
                                context_block[:_CHAT_CONTEXT_BLOCK_MAX_CHARS]
                                + "\n... (truncated)\n[/Prism context]"
                            )
                        tool_result = context_block or "No relevant evidence found in the codebase."
                        context_data = _merge_retrieved_context(context_data, round_context)

                        symbols = round_context.get("symbols") or []
                        files = list(
                            dict.fromkeys(s.get("file_path") for s in symbols if s.get("file_path"))
                        )[:5]
                        yield {
                            "type": "tool-output-available",
                            "toolCallId": call_id,
                            "output": {
                                "query": search_query,
                                "confidence": round_context.get("confidence"),
                                "result_count": len(symbols),
                                "files": files,
                            },
                            "dynamic": True,
                        }
                        await asyncio.sleep(0)
                    except Exception as exc:
                        logger.warning(
                            "chat.context_retrieval_failed", error=str(exc), round=tool_rounds
                        )
                        tool_result = "Search failed. Answer from general knowledge and say so."
                        yield {
                            "type": "tool-output-error",
                            "toolCallId": call_id,
                            "errorText": str(exc) or "Search failed",
                            "dynamic": True,
                        }
                        await asyncio.sleep(0)

                    yield {"type": "finish-step"}
                    await asyncio.sleep(0)

                    litellm_messages.append(
                        {
                            "role": "assistant",
                            "content": decision.get("content"),
                            "tool_calls": [
                                {
                                    "id": call_id,
                                    "type": "function",
                                    "function": {
                                        "name": call["name"],
                                        "arguments": call.get("arguments") or "{}",
                                    },
                                }
                            ],
                        }
                    )
                    litellm_messages.append(
                        {"role": "tool", "tool_call_id": call_id, "content": tool_result}
                    )

                    if tool_rounds < _MAX_TOOL_ROUNDS:
                        decision = await gateway.chat_with_tools(
                            litellm_messages, tools=[_SEARCH_TOOL]
                        )
                    else:
                        decision = None

                yield {"type": "start-step"}
                await asyncio.sleep(0)
                yield {"type": "text-start", "id": message_id}
                await asyncio.sleep(0)

                if decision and not (decision.get("tool_calls") or []):
                    answer = decision.get("content") or "(no response)"
                    full_text_parts.append(answer)
                    yield {"type": "text-delta", "id": message_id, "delta": answer}
                    await asyncio.sleep(0)
                else:
                    async for delta in gateway.stream_chat(litellm_messages):
                        full_text_parts.append(delta)
                        yield {"type": "text-delta", "id": message_id, "delta": delta}
                        await asyncio.sleep(0)

                yield {"type": "text-end", "id": message_id}
                await asyncio.sleep(0)
                yield {"type": "finish-step"}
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
                yield {"type": "text-start", "id": message_id}
                yield {"type": "text-delta", "id": message_id, "delta": fallback}
                yield {"type": "text-end", "id": message_id}
                yield {"type": "finish-step"}
                await asyncio.sleep(0)

        assistant_text = "".join(full_text_parts) or "(no response)"
        await self._messages.add(
            ChatMessage(
                conversation_id=conversation_id,
                role="assistant",
                content=assistant_text,
                retrieved_context=context_data or None,
            )
        )
        await self._conversations.touch(conversation)

        if context_data:
            yield {"type": "data-context", "data": context_data}
        yield {"type": "finish"}

    async def enhance_prompt(
        self, user_id: UUID, *, project_id: UUID, draft_text: str
    ) -> dict[str, Any]:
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
