from __future__ import annotations

from datetime import UTC, datetime
from typing import Any


class ContextRanker:
    def rank_code_targets(
        self,
        targets: list[dict[str, Any]],
        *,
        entity_updated_at: datetime | None = None,
        local_ahead_paths: set[str] | None = None,
        source_multipliers: dict[str, float] | None = None,
        rejection_penalties: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        local_ahead = local_ahead_paths or set()
        multipliers = source_multipliers or {}
        penalties = rejection_penalties or []
        now = datetime.now(UTC)

        def score(target: dict[str, Any]) -> float:
            source = str(target.get("source") or "inferred")
            base = float(target.get("confidence") or 0) * multipliers.get(source, 1.0)

            if source == "explicit":
                base += 0.08
            elif source == "user_confirmed":
                base += 0.12
            elif source == "historical_ticket":
                base += 0.1
            elif source == "historical":
                base += 0.03

            file_path = str(target.get("file_path") or "")
            if file_path in local_ahead:
                base += 0.1

            evidence = target.get("evidence") or {}
            if evidence.get("confirmed") or evidence.get("user_confirmed"):
                base += 0.15

            callers = target.get("callers") or []
            callees = target.get("callees") or []
            base += min(0.08, (len(callers) + len(callees)) * 0.01)

            if entity_updated_at and source in {"historical", "historical_ticket"}:
                age_days = max(0, (now - entity_updated_at).days)
                recency_boost = max(0, 0.06 - age_days * 0.002)
                base += recency_boost

            for penalty in penalties:
                if penalty.get("source") != source:
                    continue
                penalty_id = penalty.get("to_target_id") or ""
                target_id = target.get("symbol_id") or target.get("file_path") or ""
                if penalty_id and target_id and (
                    penalty_id == target_id
                    or str(target_id).endswith(penalty_id)
                    or penalty_id in str(target_id)
                ):
                    base -= float(penalty.get("penalty") or 0.35)

            return max(0.05, min(base, 0.99))

        return sorted(targets, key=score, reverse=True)

    def overall_confidence(
        self,
        targets: list[dict[str, Any]],
        derived: dict[str, Any],
        *,
        contradictions: list[str] | None = None,
    ) -> float:
        if contradictions:
            return min(0.45, self._base_confidence(targets, derived))
        return self._base_confidence(targets, derived)

    def _base_confidence(self, targets: list[dict[str, Any]], derived: dict[str, Any]) -> float:
        if not targets:
            if derived.get("thin_ticket_mitigated_by_comments"):
                return 0.42
            return 0.2 if derived.get("thin_ticket") else 0.35
        top = float(targets[0].get("confidence") or 0)
        if len(targets) >= 2:
            second = float(targets[1].get("confidence") or 0)
            if top - second < 0.12:
                top *= 0.85
        if derived.get("thin_ticket"):
            return min(top, 0.85) * 0.9
        return min(top, 0.98)

    def detect_contradictions(
        self,
        derived: dict[str, Any],
        claims: list[dict[str, Any]],
    ) -> list[str]:
        contradictions: list[str] = []
        scope_out = set((derived.get("scope_boundaries") or {}).get("out") or [])
        decisions = set(derived.get("decisions") or [])

        for claim in claims:
            text = str(claim.get("claim") or "").lower()
            for blocked in scope_out:
                blocked_lower = blocked.lower()
                if blocked_lower and any(word in text for word in blocked_lower.split()[:4]):
                    contradictions.append(
                        f"Inferred claim may conflict with explicit out-of-scope decision: {blocked[:80]}"
                    )

        for decision in decisions:
            lower = decision.lower()
            if "do not" in lower or "won't" in lower:
                for claim in claims:
                    claim_text = str(claim.get("claim") or "").lower()
                    if "likely code target" in claim_text and any(
                        token in claim_text for token in lower.split()[:5]
                    ):
                        contradictions.append(
                            f"Code target claim may contradict decision: {decision[:80]}"
                        )

        return list(dict.fromkeys(contradictions))[:5]
