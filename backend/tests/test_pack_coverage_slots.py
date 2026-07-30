"""Coverage-aware packer: obligation proofs survive tight budgets."""

from app.context.obligations import Obligation, ObligationPlan
from app.intelligence.context_packer import pack_evidence_context, select_obligation_proof_hits


def test_pack_coverage_slots_not_dropped_when_budget_tight():
    obl = ObligationPlan(
        obligations=[
            Obligation(
                id="proof_a",
                description="must keep",
                search_terms=("important_fn",),
                proof_terms=("important_fn",),
            )
        ]
    )
    hits = [
        {
            "hit_id": "noise",
            "qualified_name": "noise",
            "file_path": "docs/a.md",
            "start_line": 1,
            "end_line": 100,
            "chunk_text": "n" * 1800,
            "score": 0.99,
            "match_channels": ["dense"],
        },
        {
            "hit_id": "proof",
            "qualified_name": "mod.important_fn",
            "file_path": "src/mod.py",
            "start_line": 5,
            "end_line": 20,
            "chunk_text": "def important_fn():\n    return 1\n",
            "score": 0.1,
            "match_channels": ["obligation"],
        },
    ]
    pack = pack_evidence_context(
        query="where is important_fn",
        hits=hits,
        token_budget=800,
        max_primary=1,
        obligation_plan=obl,
    )
    primary_paths = [p.get("file_path") for p in pack["primary_evidence"]]
    assert "src/mod.py" in primary_paths
    assert pack["coverage"]["forced_slots"] >= 1


def test_select_obligation_proof_hits_picks_best_match():
    obl = ObligationPlan(
        obligations=[
            Obligation(
                id="x",
                description="x",
                search_terms=("FooBar",),
                proof_terms=("FooBar",),
            )
        ]
    )
    hits = [
        {"hit_id": "1", "file_path": "a.py", "chunk_text": "unrelated", "score": 1.0},
        {
            "hit_id": "2",
            "file_path": "b.py",
            "qualified_name": "pkg.FooBar",
            "chunk_text": "class FooBar: pass",
            "score": 0.2,
        },
    ]
    forced = select_obligation_proof_hits(obl, hits)
    assert len(forced) == 1
    assert forced[0]["hit_id"] == "2"
    assert forced[0].get("_coverage_forced") is True
