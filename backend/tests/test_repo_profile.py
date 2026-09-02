"""Repo fingerprint: SPA vs fullstack, tests N/A, analog hints."""

from __future__ import annotations

from app.planning.repo_profile import fingerprint_paths


def test_spa_paths_are_spa_without_tests():
    indexed = {
        "src/components/MainNav.tsx",
        "src/stores/useStore.ts",
        "src/pages/TeamInvitations.tsx",
        "src/hooks/use-toast.ts",
        "src/layouts/AppShell.tsx",
        "src/pages/Connections.tsx",
        "src/routes/connector/AppsFlyer.tsx",
        "src/App.tsx",
        "src/ai-chatbot/types.ts",
    }
    profile = fingerprint_paths(indexed)
    assert profile["kind"] == "spa"
    assert profile["test_convention"] == "none"
    assert profile["has_models"] is False
    assert profile["has_services"] is False
    assert profile["ui"] in {"react-router", "react"}
    assert profile["state"] == "zustand"


def test_spa_audit_marks_backend_and_tests_not_applicable():
    from app.planning.blast_radius import audit_layers
    from app.planning.ledger import new_ledger

    indexed = {
        "src/components/MainNav.tsx",
        "src/stores/useStore.ts",
        "src/pages/TeamInvitations.tsx",
        "src/hooks/use-toast.ts",
        "src/App.tsx",
        "src/ai-chatbot/types.ts",
    }
    ledger = new_ledger("add in-app notifications")
    ledger.progress["repo_profile"] = fingerprint_paths(indexed)
    audit_layers(ledger, indexed=indexed, seed_paths=["src/components/MainNav.tsx"])
    coverage = ledger.task_ledger["layer_coverage"]
    for key in ("model", "persistence", "service", "worker", "config", "api", "tests"):
        assert coverage[key]["state"] == "not_applicable", key
        reason = coverage[key]["reason"]
        assert "analog" in reason or "not required" in reason or "no test" in reason
    assert coverage["ui"]["state"] == "covered"
    assert coverage["wiring"]["state"] == "not_applicable"


def test_notifications_gold_paths_are_fullstack():
    indexed = {
        "backend/app/index/enrichment_queue.py",
        "backend/app/index/worker.py",
        "backend/app/services/chat_service.py",
        "backend/app/api/routes/chat.py",
        "backend/app/api/router.py",
        "backend/app/db/models/chat_conversation.py",
        "backend/app/repositories/chat_repository.py",
        "backend/alembic/versions/20260806_0018_chat_canvas_content.py",
        "backend/app/config.py",
        "backend/.env.example",
        "backend/app/main.py",
        "backend/tests/test_chat_service.py",
        "frontend/components/chat/chat-panel.tsx",
        "frontend/lib/api.ts",
    }
    profile = fingerprint_paths(indexed)
    assert profile["kind"] == "fullstack"
    assert profile["test_convention"] == "pytest"
    assert profile["has_models"] is True
    assert profile["has_services"] is True
    assert profile["has_api_routes"] is True
