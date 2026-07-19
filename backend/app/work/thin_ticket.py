from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

from app.db.models.work_entity import WorkEntity
from app.work.historical_ticket_retriever import HistoricalTicketRetriever
from app.work.pattern_retriever import CodePatternRetriever
from app.work.recall.ranker import ContextRanker


class ThinTicketReconstructor:
    def __init__(self, session: Any) -> None:
        self._session = session
        self._patterns = CodePatternRetriever()
        self._historical = HistoricalTicketRetriever(session)

    async def reconstruct(
        self,
        entity: WorkEntity,
        work_context: dict[str, Any],
        *,
        code_context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        derived = entity.body_derived_json or {}
        body_words = len((entity.body_raw or "").split())
        is_thin = derived.get("thin_ticket") or (
            body_words < 20 and not derived.get("requirements")
        )
        if not is_thin and body_words >= 20:
            return {
                "claims": [],
                "gaps": [],
                "context_incomplete": False,
                "contradictions": [],
                "pattern_matches": [],
            }

        claims: list[dict[str, Any]] = []
        metadata = entity.metadata_json or {}

        if metadata.get("components"):
            claims.append(
                {
                    "claim": f"Ticket belongs to components: {', '.join(metadata['components'])}",
                    "confidence": 0.82,
                    "source": "metadata",
                }
            )

        if metadata.get("sprints"):
            active = [s for s in metadata["sprints"] if s.get("active")]
            sprint_list = active or metadata["sprints"]
            names = [s.get("name") for s in sprint_list if s.get("name")]
            if names:
                claims.append(
                    {
                        "claim": f"Scheduled in sprint(s): {', '.join(names)}",
                        "confidence": 0.82 if active else 0.72,
                        "source": "metadata",
                    }
                )
        elif metadata.get("sprint_names"):
            claims.append(
                {
                    "claim": f"Scheduled in sprint(s): {', '.join(metadata['sprint_names'])}",
                    "confidence": 0.78,
                    "source": "metadata",
                }
            )

        siblings = work_context.get("siblings") or []
        if siblings:
            claims.append(
                {
                    "claim": f"Related sibling tickets in same epic: {len(siblings)}",
                    "confidence": 0.7,
                    "source": "neighborhood",
                }
            )

        epics = work_context.get("epics") or []
        if epics:
            claims.append(
                {
                    "claim": f"Parent epic context available: {epics[0].title}",
                    "confidence": 0.88,
                    "source": "neighborhood",
                }
            )

        comments = work_context.get("comments") or []
        if comments:
            claims.append(
                {
                    "claim": f"Thread context from {len(comments)} comment(s) incorporated",
                    "confidence": 0.8,
                    "source": "comments",
                }
            )

        code_ctx = code_context or {}
        targets = list(code_ctx.get("code_targets") or [])

        query_parts = [
            entity.title or "",
            entity.body_raw or "",
            " ".join(derived.get("requirements") or []),
            " ".join(derived.get("decisions") or []),
        ]
        query_text = " ".join(query_parts)

        similar_tickets = await self._historical.find_similar_tickets(
            entity.project_id,
            query_text=query_text,
            exclude_entity_id=entity.id,
            limit=5,
        )
        if similar_tickets:
            top = similar_tickets[0]
            claims.append(
                {
                    "claim": (
                        f"Similar past ticket {top.get('issue_key')}: "
                        f"{top.get('title', '')[:80]}"
                    ),
                    "confidence": min(0.9, float(top.get("similarity") or 0.6) + 0.05),
                    "source": "historical_ticket",
                }
            )

        inherited = await self._historical.inherit_code_targets(
            entity.project_id, similar_tickets, query_text=query_text, limit=6
        )
        for hit in inherited:
            key = hit.get("symbol_id") or hit.get("file_path")
            if not any((t.get("symbol_id") or t.get("file_path")) == key for t in targets):
                targets.append(hit)

        pattern_hits = await self._patterns.find_similar_patterns(
            entity.project_id,
            query_text=query_text,
            components=metadata.get("components"),
            limit=5,
        )
        for hit in pattern_hits:
            key = hit.get("symbol_id") or hit.get("file_path")
            if not any((t.get("symbol_id") or t.get("file_path")) == key for t in targets):
                targets.append(hit)

        gaps: list[str] = []
        context_incomplete = False

        if len(targets) >= 2:
            sorted_targets = sorted(targets, key=lambda t: t.get("confidence", 0), reverse=True)
            top = float(sorted_targets[0].get("confidence") or 0)
            second = float(sorted_targets[1].get("confidence") or 0)
            if top - second < 0.15:
                gaps.append("Multiple plausible code locations; scope is ambiguous.")
                context_incomplete = True

        if not targets:
            gaps.append("No confident code mapping found from available work context.")
            context_incomplete = True

        if is_thin and not comments and not epics and not similar_tickets:
            gaps.append("Thin ticket with limited description and no comment/epic context.")
            context_incomplete = True

        for target in sorted(targets, key=lambda t: t.get("confidence", 0), reverse=True)[:5]:
            claims.append(
                {
                    "claim": self._target_claim(target),
                    "confidence": float(target.get("confidence") or 0.5),
                    "source": target.get("source", "inferred"),
                }
            )

        contradictions = ContextRanker().detect_contradictions(derived, claims)

        return {
            "claims": claims,
            "gaps": gaps,
            "context_incomplete": context_incomplete,
            "contradictions": contradictions,
            "pattern_matches": inherited + pattern_hits,
        }

    def _target_claim(self, target: dict[str, Any]) -> str:
        if target.get("pattern_type") == "historical_ticket":
            prefix = "Inherited from similar ticket"
        elif target.get("pattern_type") == "similar_implementation":
            prefix = "Similar implementation pattern"
        elif target.get("pattern_type") == "domain_match":
            prefix = "Domain-related code"
        else:
            prefix = "Likely code target"

        if target.get("qualified_name"):
            return (
                f"{prefix}: {target['qualified_name']} "
                f"in {target.get('file_path')}:{target.get('start_line')}"
            )
        return f"{prefix}: {target.get('file_path')}"
