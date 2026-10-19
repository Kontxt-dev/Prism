from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import (
    enforce_auth_read_rate_limit,
    enforce_auth_write_rate_limit,
    enforce_gpt_rate_limit,
    get_current_user,
    get_db,
)
from app.api.intelligence_dependencies import (
    get_current_extension_device,
    get_extension_device_service,
    get_gpt_integration_service,
    get_project_repository,
    get_project_service,
    get_query_service,
)
from app.db.models.extension_device import ExtensionDevice
from app.db.models.user import User
from app.repositories.claude_code_usage_repository import ClaudeCodeUsageRepository
from app.repositories.project_repository import ProjectRepository
from app.intelligence.services import QueryService
from app.schemas.extension import (
    ExtensionClaimRequest,
    ExtensionClaudeCodeUsageRequest,
    ExtensionCodeOutlineRequest,
    ExtensionCodeSymbolRequest,
    ExtensionContextRequest,
    ExtensionContextResponse,
    ExtensionDeviceDetailResponse,
    ExtensionDeviceResponse,
    ExtensionIntentRequest,
    ExtensionIntentResponse,
    ExtensionLogsRequest,
    ExtensionMetricsRequest,
    ExtensionRememberRequest,
    ExtensionTicketRequest,
)
from app.services import claude_code_tools
from app.services.project_service import ProjectService
from app.schemas.gpt import (
    GPTCompleteSessionRequest,
    GPTContextSymbol,
    GPTLogEvent,
    GPTMemoryHit,
    GPTProjectSummary,
    GPTSessionResponse,
    GPTWorkItem,
)
from app.services.extension_device_service import ExtensionDeviceService
from app.services.gpt_integration_service import GPTIntegrationService

router = APIRouter(prefix="/extension", tags=["extension"])


def _device_detail(
    device_service: ExtensionDeviceService, device: ExtensionDevice
) -> ExtensionDeviceDetailResponse:
    return ExtensionDeviceDetailResponse(
        id=device.id,
        name=device.name,
        provider=device.provider,
        token_prefix=device.token_prefix,
        browser=device.browser,
        extension_version=device.extension_version,
        is_online=device_service.is_online(device),
        last_seen_at=device.last_seen_at,
        created_at=device.created_at,
    )


@router.post("/pair/claim", response_model=ExtensionDeviceResponse, status_code=status.HTTP_201_CREATED)
async def claim_extension_pairing_code(
    body: ExtensionClaimRequest,
    device_service: ExtensionDeviceService = Depends(get_extension_device_service),
) -> ExtensionDeviceResponse:
    device, token = await device_service.claim_pairing_code(
        code=body.code,
        provider=body.provider,
        browser=body.browser,
        extension_version=body.extension_version,
    )
    response = ExtensionDeviceResponse.model_validate(device)
    return response.model_copy(update={"device_token": token})


@router.get("/devices", response_model=list[ExtensionDeviceDetailResponse])
async def list_extension_devices(
    _rate_limit: None = Depends(enforce_auth_read_rate_limit),
    current_user: User = Depends(get_current_user),
    device_service: ExtensionDeviceService = Depends(get_extension_device_service),
) -> list[ExtensionDeviceDetailResponse]:
    devices = await device_service.list_for_user(current_user.id)
    return [_device_detail(device_service, device) for device in devices]


@router.delete("/devices/{device_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_extension_device(
    device_id: UUID,
    _rate_limit: None = Depends(enforce_auth_write_rate_limit),
    current_user: User = Depends(get_current_user),
    device_service: ExtensionDeviceService = Depends(get_extension_device_service),
) -> None:
    await device_service.revoke_device(current_user.id, device_id)


@router.get("/projects", response_model=list[GPTProjectSummary])
async def list_extension_projects(
    _rate_limit: None = Depends(enforce_gpt_rate_limit),
    device: ExtensionDevice = Depends(get_current_extension_device),
    project_repository: ProjectRepository = Depends(get_project_repository),
) -> list[GPTProjectSummary]:
    projects = await project_repository.list_for_user_or_member(device.user_id, limit=200)
    return [GPTProjectSummary.model_validate(p) for p in projects]


@router.post("/context", response_model=ExtensionContextResponse)
async def get_extension_context(
    body: ExtensionContextRequest,
    _rate_limit: None = Depends(enforce_gpt_rate_limit),
    device: ExtensionDevice = Depends(get_current_extension_device),
    gpt_service: GPTIntegrationService = Depends(get_gpt_integration_service),
) -> ExtensionContextResponse:
    result = await gpt_service.get_context(
        device.user_id,
        project_id=body.project_id,
        project_name=body.project_name,
        query=body.query,
        limit=body.limit,
        external_conversation_id=body.external_conversation_id,
        provider=device.provider,
        # Extension/hook callers (browser extensions, the Claude Code hook)
        # commonly repeat the exact same fixed query -- e.g. a SessionStart
        # onboarding query fired once per session, identical for every
        # session against the same project. The cache key includes
        # index_generation, so a stale entry is simply unreachable the
        # moment the project reindexes -- correctness rides on the key, not
        # the clock, so a long TTL is safe: whoever's session hits an
        # uncached (project, generation, query) combination first pays the
        # real retrieval cost once, everyone else within that generation
        # gets it back instantly.
        cache_ttl_seconds=3600,
        # A stack-trace/identifier/config question doesn't need the memory
        # or work-item retrieval channels running at all -- skip them rather
        # than fetch content the query class makes irrelevant.
        auto_gate_channels=True,
        # Hook callers have a hard few-second budget (the Claude Code prompt
        # hook gives up after 4s): keep LLM round-trips (obligation planning,
        # answerability judge + self-correction rounds) off this path.
        fast=True,
    )
    return ExtensionContextResponse(
        session_id=result["session"].id,
        project_id=result["project"].id,
        project_name=result["project"].name,
        query=body.query,
        symbols=[GPTContextSymbol(**s) for s in result["symbols"]],
        memories=[GPTMemoryHit(**_memory_payload(m)) for m in result.get("memories") or []],
        work_items=[GPTWorkItem(**w) for w in result.get("work_items") or []],
        log_events=[GPTLogEvent(**e) for e in result.get("log_events") or []],
        warnings=result.get("warnings") or [],
        confidence=float(result.get("confidence") or 0.0),
        query_class=result.get("query_class"),
        pack=result.get("pack"),
        answerability=result.get("answerability"),
        retrieval_trace=result.get("retrieval_trace"),
        instructions=result.get("instructions")
        or ExtensionContextResponse.model_fields["instructions"].default,
        mode=result.get("mode") or "grounded",
    )


def _memory_payload(m: dict) -> dict:
    return {
        "kind": m.get("kind") or ("fact" if m.get("fact_text") else "episode"),
        "session_id": str(m["session_id"]) if m.get("session_id") else None,
        "provider": m.get("provider"),
        "query_text": m.get("query_text"),
        "response_summary": m.get("response_summary"),
        "fact_text": m.get("fact_text") or m.get("text"),
        "score": m.get("score"),
        "completed_at": m.get("completed_at"),
        "file_path": m.get("file_path"),
    }


@router.post("/sessions/{session_id}/complete", response_model=GPTSessionResponse)
async def complete_extension_session(
    session_id: UUID,
    body: GPTCompleteSessionRequest,
    _rate_limit: None = Depends(enforce_gpt_rate_limit),
    device: ExtensionDevice = Depends(get_current_extension_device),
    gpt_service: GPTIntegrationService = Depends(get_gpt_integration_service),
) -> GPTSessionResponse:
    session = await gpt_service.complete_session(device.user_id, session_id, body.response_summary)
    return GPTSessionResponse(
        session_id=session.id, status=session.status, completed_at=session.completed_at
    )


class ExtensionContextFeedbackRequest(BaseModel):
    file_path: str = Field(..., min_length=1, max_length=1000)


@router.post("/sessions/{session_id}/feedback", status_code=status.HTTP_204_NO_CONTENT)
async def record_extension_context_feedback(
    session_id: UUID,
    body: ExtensionContextFeedbackRequest,
    _rate_limit: None = Depends(enforce_gpt_rate_limit),
    device: ExtensionDevice = Depends(get_current_extension_device),
    gpt_service: GPTIntegrationService = Depends(get_gpt_integration_service),
) -> None:
    """A caller (e.g. the Claude Code hook) reports that it opened one of the
    files this session's context injection surfaced -- a relevance signal,
    captured against the session for future ranking work to consume."""
    await gpt_service.record_context_feedback(device.user_id, session_id, body.file_path)


@router.post("/claude-code/usage", status_code=status.HTTP_204_NO_CONTENT)
async def record_claude_code_usage(
    body: ExtensionClaudeCodeUsageRequest,
    _rate_limit: None = Depends(enforce_gpt_rate_limit),
    device: ExtensionDevice = Depends(get_current_extension_device),
    db: AsyncSession = Depends(get_db),
) -> None:
    """Reported by the Claude Code Stop hook after each turn -- token counts
    and model only, derived from the turn's transcript file. No cost: Claude
    Code hooks never expose pricing. Silently ignored for any device that
    isn't the Claude Code CLI bridge, so a mismatched token can't pollute
    another provider's usage."""
    if device.provider != "claude-code":
        return
    await ClaudeCodeUsageRepository(db).record(
        user_id=device.user_id,
        device_id=device.id,
        project_name=body.project_name,
        claude_session_id=body.claude_session_id,
        model=body.model,
        input_tokens=body.input_tokens,
        cache_creation_tokens=body.cache_creation_tokens,
        cache_read_tokens=body.cache_read_tokens,
        output_tokens=body.output_tokens,
        message_count=body.message_count,
        created_at=datetime.now(UTC),
    )


# --- Claude Code MCP bridge: symbol-level lookups + tickets -----------------
#
# Called by the local prism_mcp.py server that Prism Agent registers with
# Claude Code. These answer *where* code is (the index knows definitions,
# call edges and covering tests); the local server reads bodies from disk so
# the agent always sees the current file, not the indexed snapshot.


async def _code_scope(
    device: ExtensionDevice,
    project_name: str,
    gpt_service: GPTIntegrationService,
    project_service: ProjectService,
) -> tuple[str, list[str]]:
    project = await gpt_service.resolve_project(device.user_id, project_id=None, project_name=project_name)
    overlay_id = await project_service.active_overlay_id(device.user_id, project.id)
    ids = [str(overlay_id)] if overlay_id else []
    return project.name, ids + [str(project.id)]


@router.post("/code/outline")
async def get_code_outline(
    body: ExtensionCodeOutlineRequest,
    _rate_limit: None = Depends(enforce_gpt_rate_limit),
    device: ExtensionDevice = Depends(get_current_extension_device),
    gpt_service: GPTIntegrationService = Depends(get_gpt_integration_service),
    project_service: ProjectService = Depends(get_project_service),
    query_service: QueryService = Depends(get_query_service),
) -> dict:
    root, ids = await _code_scope(device, body.project_name, gpt_service, project_service)
    symbols = claude_code_tools.file_outline(query_service.repository, ids, body.file_path, project_root_name=root)
    return {"file_path": body.file_path, "symbols": symbols}


@router.post("/code/symbols")
async def find_code_symbols(
    body: ExtensionCodeSymbolRequest,
    _rate_limit: None = Depends(enforce_gpt_rate_limit),
    device: ExtensionDevice = Depends(get_current_extension_device),
    gpt_service: GPTIntegrationService = Depends(get_gpt_integration_service),
    project_service: ProjectService = Depends(get_project_service),
    query_service: QueryService = Depends(get_query_service),
) -> dict:
    root, ids = await _code_scope(device, body.project_name, gpt_service, project_service)
    matches = claude_code_tools.find_symbols(
        query_service.repository, ids, body.name, file_path=body.file_path, project_root_name=root, limit=body.limit
    )
    return {"symbols": matches}


@router.post("/code/references")
async def get_code_references(
    body: ExtensionCodeSymbolRequest,
    _rate_limit: None = Depends(enforce_gpt_rate_limit),
    device: ExtensionDevice = Depends(get_current_extension_device),
    gpt_service: GPTIntegrationService = Depends(get_gpt_integration_service),
    project_service: ProjectService = Depends(get_project_service),
    query_service: QueryService = Depends(get_query_service),
) -> dict:
    root, ids = await _code_scope(device, body.project_name, gpt_service, project_service)
    return claude_code_tools.symbol_references(
        query_service.repository, ids, body.name, file_path=body.file_path, project_root_name=root
    )


@router.post("/intent", response_model=ExtensionIntentResponse)
async def get_extension_intent(
    body: ExtensionIntentRequest,
    _rate_limit: None = Depends(enforce_gpt_rate_limit),
    device: ExtensionDevice = Depends(get_current_extension_device),
    gpt_service: GPTIntegrationService = Depends(get_gpt_integration_service),
    db: AsyncSession = Depends(get_db),
) -> ExtensionIntentResponse:
    """Same intent planner chat/assembler use — Claude Code hooks must not fork regex."""
    from app.core.enums import WorkProvider
    from app.intelligence.query_intent import plan_intent_heuristic
    from app.repositories.work_repository import ProjectBindingRepository

    project = await gpt_service.resolve_project(
        device.user_id, project_id=None, project_name=body.project_name
    )
    has_log_binding = False
    has_ticket_binding = False
    has_metrics_binding = False
    try:
        bindings = await ProjectBindingRepository(db).get_for_project(project.id)
        for binding in bindings:
            if not getattr(binding, "is_active", True):
                continue
            provider = getattr(binding, "provider", "") or ""
            if provider in {
                WorkProvider.ELASTICSEARCH.value,
                WorkProvider.SPLUNK.value,
            }:
                has_log_binding = True
            elif provider in {
                WorkProvider.JIRA.value,
                WorkProvider.NOTION.value,
                WorkProvider.LINEAR.value,
            }:
                has_ticket_binding = True
            elif provider == WorkProvider.GRAFANA.value:
                has_metrics_binding = True
    except Exception:
        pass

    intent = plan_intent_heuristic(
        body.query,
        has_log_binding=has_log_binding,
        has_ticket_binding=has_ticket_binding,
        has_metrics_binding=has_metrics_binding,
    )
    return ExtensionIntentResponse(
        project_name=project.name,
        query=body.query,
        goal=intent.goal.value,
        needs_code=intent.needs_code,
        needs_logs=intent.needs_logs,
        needs_metrics=intent.needs_metrics,
        needs_tickets=intent.needs_tickets,
        confidence=intent.confidence,
        source=intent.source,
        query_class=intent.query_class.value if intent.query_class else None,
        has_log_binding=has_log_binding,
        has_metrics_binding=has_metrics_binding,
    )


@router.post("/work/logs")
async def get_work_logs(
    body: ExtensionLogsRequest,
    _rate_limit: None = Depends(enforce_gpt_rate_limit),
    device: ExtensionDevice = Depends(get_current_extension_device),
    gpt_service: GPTIntegrationService = Depends(get_gpt_integration_service),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Live ES/Splunk log evidence (digest cache fallback) for Claude Code MCP."""
    from app.work.recall.event_resolver import EventResolver
    from app.work.recall.log_events import format_log_events_markdown, hits_to_log_events

    project = await gpt_service.resolve_project(
        device.user_id, project_id=None, project_name=body.project_name
    )
    resolved = await EventResolver(db).resolve(
        project.id, user_id=device.user_id, query=body.query
    )
    if isinstance(resolved, list):
        resolved = {
            "hits": resolved,
            "status": "ok" if resolved else "empty_search",
            "hit_count": len(resolved),
            "error": None,
        }
    hits = list(resolved.get("hits") or [])
    events = hits_to_log_events(hits, limit=body.limit)
    resolve_status = str(resolved.get("status") or "empty_search")
    if not events and resolve_status in {"ok", "stale_cache", "memory"}:
        resolve_status = "empty_search"
    catalog = resolved.get("catalog") if isinstance(resolved.get("catalog"), dict) else {}
    return {
        "project_name": project.name,
        "query": body.query,
        "status": resolve_status,
        "source": (
            "memory"
            if resolve_status == "memory"
            else (
                "stale_cache"
                if resolve_status == "stale_cache"
                or any(h.get("stale_cache") for h in hits)
                else ("live" if events else resolve_status)
            )
        ),
        "hit_count": len(events),
        "usable_hit_count": len(events),
        "raw_hit_count": len(hits),
        "index_pattern": resolved.get("index_pattern"),
        "time_gte": resolved.get("time_gte"),
        "error": resolved.get("error"),
        "log_events": events,
        "text": format_log_events_markdown(events, limit=body.limit),
        "catalog_usable_hit_count": catalog.get("usable_hit_count"),
    }


@router.post("/work/metrics")
async def get_work_metrics(
    body: ExtensionMetricsRequest,
    _rate_limit: None = Depends(enforce_gpt_rate_limit),
    device: ExtensionDevice = Depends(get_current_extension_device),
    gpt_service: GPTIntegrationService = Depends(get_gpt_integration_service),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Live Grafana/Prometheus metrics (+ recent alert webhooks) for Claude Code MCP."""
    from app.context.prompt_block import format_context_block
    from app.repositories.oauth_connection_repository import OAuthConnectionRepository
    from app.services.grafana_service import GrafanaService

    project = await gpt_service.resolve_project(
        device.user_id, project_id=None, project_name=body.project_name
    )
    grafana = GrafanaService(OAuthConnectionRepository(db))
    bundle = await grafana.query_metrics_for_project(
        db,
        user_id=device.user_id,
        project_id=project.id,
        query=body.query,
        limit=body.limit,
        promql=(body.promql or None),
    )
    status = GrafanaService.metrics_bundle_status(bundle)
    block = format_context_block(
        {
            "project_name": project.name,
            "pack": {"metrics": {**bundle, "status": status}},
            "retrieval_trace": {},
            "symbols": [],
            "warnings": [],
        }
    )
    return {
        "project_name": project.name,
        "query": body.query,
        "metrics": bundle,
        "text": (block or "").strip()
        or (bundle.get("live_error") or "No live metrics or Grafana alerts found."),
    }


@router.post("/work/ticket")
async def get_work_ticket(
    body: ExtensionTicketRequest,
    _rate_limit: None = Depends(enforce_gpt_rate_limit),
    device: ExtensionDevice = Depends(get_current_extension_device),
    gpt_service: GPTIntegrationService = Depends(get_gpt_integration_service),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """One ticket (Jira key or Notion page id) with requirements, constraints
    and likely code, permission-filtered for the device's user. 404 when the
    key isn't synced into this project."""
    from app.work.recall.live_snapshot import JiraLiveSnapshotService

    project = await gpt_service.resolve_project(device.user_id, project_id=None, project_name=body.project_name)
    snapshot = await JiraLiveSnapshotService(db).build_snapshot(
        project.id,
        user_id=str(device.user_id),
        work_key=body.work_key,
        # Called from Claude Code hooks with 6s/12s budgets: no LLM calls in
        # the code-target retrieval, and reuse code targets until the ticket
        # text changes or the project reindexes.
        fast=True,
        code_cache_ttl_seconds=3600,
        index_generation=project.index_generation,
        # Uncached code targets take ~6s; the prompt hook allows 6s in total.
        # Past 3s the ticket goes out alone and the targets land in the cache.
        code_budget_seconds=3.0,
    )
    wc = snapshot.get("work_context") or {}
    return {
        "work_key": snapshot.get("work_key"),
        "title": wc.get("title"),
        "status": wc.get("status"),
        "text": claude_code_tools.format_ticket(snapshot),
    }


@router.post("/remember")
async def remember_fact(
    body: ExtensionRememberRequest,
    _rate_limit: None = Depends(enforce_gpt_rate_limit),
    device: ExtensionDevice = Depends(get_current_extension_device),
    gpt_service: GPTIntegrationService = Depends(get_gpt_integration_service),
) -> dict:
    project = await gpt_service.resolve_project(device.user_id, project_id=None, project_name=body.project_name)
    stored = await gpt_service.remember(
        device.user_id, project_id=project.id, text=body.text, provider=device.provider, file_path=body.file_path
    )
    return {"ok": True, "result": stored}
