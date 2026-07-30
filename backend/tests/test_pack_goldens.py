"""Pack-level golden metrics — path survival into formatted packs."""

from __future__ import annotations

import json
from pathlib import Path

from app.context.obligations import Obligation, ObligationPlan, ground_obligations
from app.context.prompt_formatter import format_context_block
from app.intelligence.context_packer import estimate_pack_tokens, pack_evidence_context
from app.intelligence.recall_metrics import recall_at_k

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "pack_goldens"
CASES_PATH = FIXTURE_DIR / "cases.json"


def _paths_from_pack(pack: dict) -> list[str]:
    paths: list[str] = []
    for zone in ("primary_evidence", "definitions", "related_evidence"):
        for item in pack.get(zone) or []:
            fp = item.get("file_path")
            if fp:
                paths.append(str(fp))
            qn = item.get("qualified_name")
            if qn:
                paths.append(str(qn))
    return paths


def _path_recall_in_text(text: str, expected: list[str]) -> float:
    if not expected:
        return 1.0
    blob = (text or "").lower().replace("\\", "/")
    found = 0
    for exp in expected:
        needle = exp.lower().replace("\\", "/")
        if needle in blob or needle.rsplit("/", 1)[-1] in blob:
            found += 1
    return found / len(expected)


def test_pack_goldens_suite_loads():
    payload = json.loads(CASES_PATH.read_text(encoding="utf-8"))
    assert len(payload["cases"]) >= 4
    assert "baselines" in payload


def test_pack_goldens_coverage_and_path_recall():
    payload = json.loads(CASES_PATH.read_text(encoding="utf-8"))
    baselines = payload.get("baselines") or {}
    min_path_recall = float(baselines.get("min_path_recall", 0.5))
    min_hop_ratio = float(baselines.get("min_hop_ratio", 0.5))
    max_median_tokens = int(baselines.get("max_median_pack_tokens", 8000))

    path_recalls: list[float] = []
    hop_ratios: list[float] = []
    token_ests: list[int] = []

    for case in payload["cases"]:
        hits = case["hits"]
        obl = None
        if case.get("obligations"):
            obl = ObligationPlan(
                obligations=[
                    Obligation(
                        id=o["id"],
                        description=o.get("description") or o["id"],
                        search_terms=tuple(o.get("search_terms") or []),
                        path_hints=tuple(o.get("path_hints") or []),
                        proof_terms=tuple(o.get("proof_terms") or o.get("search_terms") or []),
                        min_proof_matches=int(o.get("min_proof", 1)),
                    )
                    for o in case["obligations"]
                ],
                source="heuristic",
            )
        pack = pack_evidence_context(
            query=case["query"],
            hits=hits,
            token_budget=int(case.get("token_budget", 2000)),
            max_primary=int(case.get("max_primary", 6)),
            obligation_plan=obl,
        )
        symbols = []
        for pe in pack.get("primary_evidence") or []:
            symbols.append(
                {
                    "qualified_name": pe.get("qualified_name") or "?",
                    "file_path": pe.get("file_path") or "?",
                    "lines": f"{pe.get('start_line')}-{pe.get('end_line')}",
                    "code": pe.get("chunk_text"),
                }
            )
        formatted = format_context_block(
            project_name="fixture",
            symbols=symbols,
            pack=pack,
            confidence=0.7,
        )
        expected = list(case.get("expected_paths") or [])
        pr = _path_recall_in_text(formatted, expected)
        if not formatted and expected:
            # Fall back to pack paths when formatter empty (no code) — still count pack survival.
            pr = recall_at_k(_paths_from_pack(pack), expected, k=20)
        path_recalls.append(pr)

        if obl is not None:
            grounded = ground_obligations(obl, hits, pack=pack)
            hop_ratios.append(float(grounded.get("hop_ratio") or 0.0))
            # Coverage packing must keep proofs in primary when hits exist.
            if case.get("require_forced_slots"):
                assert int((pack.get("coverage") or {}).get("forced_slots") or 0) >= 1

        token_ests.append(estimate_pack_tokens(formatted) or int(pack.get("token_estimate") or 0))

    avg_path = sum(path_recalls) / max(1, len(path_recalls))
    assert avg_path >= min_path_recall, f"avg path_recall {avg_path:.3f} < {min_path_recall}"
    if hop_ratios:
        avg_hop = sum(hop_ratios) / len(hop_ratios)
        assert avg_hop >= min_hop_ratio, f"avg hop_ratio {avg_hop:.3f} < {min_hop_ratio}"
    token_ests_sorted = sorted(token_ests)
    median = token_ests_sorted[len(token_ests_sorted) // 2]
    assert median <= max_median_tokens, f"median pack tokens {median} > {max_median_tokens}"
