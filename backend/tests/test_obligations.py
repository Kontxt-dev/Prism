"""Unit tests for plan_obligations_heuristic — caller-sweep (Fix 4)."""

from __future__ import annotations

from app.context.obligations import plan_obligations_heuristic


def _callers_obl(plan):
    """Return the callers obligation from a plan, or None."""
    return next((o for o in plan.obligations if o.id == "callers"), None)


# ── Caller-sweep: should inject ──────────────────────────────────────────────


def test_caller_sweep_added_for_change_query():
    """CHANGE-like query with a code identifier must produce a callers obligation."""
    plan = plan_obligations_heuristic(
        "fix useColumnManagement so column preferences are saved"
    )
    callers = _callers_obl(plan)
    assert callers is not None, "callers obligation must be present for CHANGE query"
    assert callers.must_ground is False, "callers obligation must be soft (must_ground=False)"
    assert callers.search_terms, "callers obligation must have search terms"
    # Search terms should include the primary identifier
    terms_lower = [t.lower() for t in callers.search_terms]
    assert any("usecolumnmanagement" in t for t in terms_lower)


def test_caller_sweep_added_for_persist_query():
    """'persist' is a change verb — should trigger caller sweep."""
    plan = plan_obligations_heuristic(
        "persist column prefs per team using useColumnPrefs"
    )
    callers = _callers_obl(plan)
    assert callers is not None


def test_caller_sweep_added_for_never_query():
    """'never' is a change verb — should trigger caller sweep."""
    plan = plan_obligations_heuristic(
        "Login response has expires_in but we never refresh tokens — "
        "add silent refresh before expiry using tokenRefreshService"
    )
    callers = _callers_obl(plan)
    assert callers is not None
    assert callers.must_ground is False


def test_caller_sweep_covers_multi_clause():
    """Compound CHANGE query collects identifier terms from every must_ground obligation."""
    plan = plan_obligations_heuristic(
        "fix useTeamStore so it clears React Query cache on team switch, "
        "and update useCampaignTable to reset filters"
    )
    callers = _callers_obl(plan)
    assert callers is not None
    terms_lower = " ".join(callers.search_terms).lower()
    assert "useteamstore" in terms_lower
    assert "usecampaigntable" in terms_lower


def test_caller_sweep_injected_into_orchestrator_plan():
    """Default orchestrator path must receive the heuristic callers obligation."""
    from app.intelligence.obligation_planner import plan_obligations
    from app.intelligence.retrieval_orchestrator import inject_caller_sweep

    query = "fix useColumnManagement so column preferences are saved"
    orch_plan = plan_obligations(query)
    assert not any(o.id == "callers" for o in orch_plan.obligations)
    inject_caller_sweep(orch_plan, plan_obligations_heuristic(query))
    callers = next((o for o in orch_plan.obligations if o.id == "callers"), None)
    assert callers is not None
    assert callers.required is False
    assert callers.search_terms


def test_caller_sweep_not_injected_for_explain_orchestrator_plan():
    from app.intelligence.obligation_planner import plan_obligations
    from app.intelligence.retrieval_orchestrator import inject_caller_sweep

    query = "how does useColumnManagement work?"
    orch_plan = plan_obligations(query)
    inject_caller_sweep(orch_plan, plan_obligations_heuristic(query))
    assert not any(o.id == "callers" for o in orch_plan.obligations)


# ── Caller-sweep: should NOT inject ─────────────────────────────────────────


def test_caller_sweep_not_added_for_explain_query():
    """Pure EXPLAIN query must not produce a callers obligation."""
    plan = plan_obligations_heuristic("how does useColumnManagement work?")
    callers = _callers_obl(plan)
    assert callers is None, "EXPLAIN query must not add caller sweep"


def test_caller_sweep_skipped_when_no_code_identifiers():
    """Change query with no camelCase/snake_case identifiers must not add callers."""
    plan = plan_obligations_heuristic("fix the broken display in the sidebar")
    callers = _callers_obl(plan)
    # No code identifiers → no callers obligation
    assert callers is None


def test_caller_sweep_no_duplicate():
    """Running plan twice on the same query must not produce two callers obligations."""
    plan = plan_obligations_heuristic(
        "update useColumnManagement to persist prefs"
    )
    callers_count = sum(1 for o in plan.obligations if o.id == "callers")
    assert callers_count <= 1, "must not duplicate the callers obligation"


# ── Obligation cap ────────────────────────────────────────────────────────────


def test_obligations_never_exceed_cap():
    """plan_obligations_heuristic must always return ≤ 10 obligations."""
    long_query = (
        "fix useAuth useTeamStore useColumnManagement useQueryCache useSyncPoller "
        "useNotification useDashboard useSettings useProfile useSession "
        "so they all work correctly together"
    )
    plan = plan_obligations_heuristic(long_query)
    assert len(plan.obligations) <= 10


def test_relation_split_creates_clauses_and_consumers():
    plan = plan_obligations_heuristic(
        "When should nav trust Team.brandProfile vs useTeamStore.brandProfile after ConnectEvent"
    )
    clause_ids = [o.id for o in plan.obligations if str(o.id).startswith("clause_")]
    assert len(clause_ids) >= 2
    consumers = next((o for o in plan.obligations if o.id == "consumers"), None)
    assert consumers is not None
    assert consumers.must_ground is True


def test_consumers_uncovered_until_second_file():
    from app.context.obligations import ground_obligations, plan_obligations_heuristic

    plan = plan_obligations_heuristic(
        "When should nav trust Team.brandProfile vs useTeamStore.brandProfile after ConnectEvent"
    )
    one_file = [
        {
            "file_path": "src/stores/useTeamStore.ts",
            "kind": "function",
            "chunk_text": "export const useTeamStore = create(() => ({ brandProfile: null }))",
        }
    ]
    result = ground_obligations(plan, one_file)
    consumer = next(
        (u for u in result["uncovered_obligations"] if u.get("id") == "consumers"),
        None,
    )
    assert consumer is not None
    two_files = one_file + [
        {
            "file_path": "src/nav/AppSidebar.tsx",
            "kind": "function",
            "chunk_text": "const brandProfile = useTeamStore((s) => s.brandProfile)",
        }
    ]
    result2 = ground_obligations(plan, two_files)
    assert not any(u.get("id") == "consumers" for u in result2["uncovered_obligations"])


def test_inject_copies_consumers_and_clauses():
    from app.intelligence.obligation_planner import plan_obligations
    from app.intelligence.retrieval_orchestrator import inject_caller_sweep

    query = "useTeamStore.brandProfile vs useAuthStore after ConnectEvent"
    orch_plan = plan_obligations(query)
    inject_caller_sweep(orch_plan, plan_obligations_heuristic(query))
    ids = {o.id for o in orch_plan.obligations}
    assert "consumers" in ids
    assert any(str(i).startswith("clause_") for i in ids)


def test_orchestrator_coverage_false_when_ident_only_in_definition():
    from app.intelligence.obligation_planner import Obligation, RetrievalPlan, obligation_coverage

    plan = RetrievalPlan(
        intent="compare",
        entities=["useTeamStore"],
        path_hints=[],
        language_hints=[],
        obligations=[
            Obligation(
                id="consumers",
                description="usages",
                search_terms=["useTeamStore"],
                required=True,
                min_channel_hits=1,
            )
        ],
        channels=["exact"],
    )
    coverage = obligation_coverage(
        plan,
        [
            {
                "file_path": "src/stores/useTeamStore.ts",
                "chunk_text": "export const useTeamStore = {}",
            }
        ],
    )
    assert coverage["complete"] is False
    assert any(m.get("id") == "consumers" for m in coverage["missing"])
