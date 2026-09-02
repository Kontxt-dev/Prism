"""CREATE-from-analog: sibling paths, never invent a top-level folder."""

from __future__ import annotations

from pathlib import Path

from app.planning.analog_paths import (
    propose_creates,
    propose_wires,
    sibling_named,
)
from app.planning.ledger import LAYER_KEYS, new_ledger


def test_sibling_service_and_test_paths():
    assert (
        sibling_named("backend/app/services/chat_service.py", "notification_service")
        == "backend/app/services/notification_service.py"
    )
    assert (
        sibling_named("backend/app/api/routes/chat.py", "notifications")
        == "backend/app/api/routes/notifications.py"
    )


def test_propose_creates_from_service_analog():
    indexed = {
        "backend/app/services/chat_service.py",
        "backend/app/api/routes/chat.py",
        "backend/app/db/models/chat_conversation.py",
        "backend/app/repositories/chat_repository.py",
        "backend/tests/test_chat_service.py",
        "backend/app/index/enrichment_queue.py",
    }
    ledger = new_ledger("add notifications when enrichment fails")
    for key in LAYER_KEYS:
        ledger.task_ledger["layer_coverage"][key] = {"state": "missing", "reason": f"no {key}"}
    created = propose_creates(ledger, indexed)
    assert created
    for entry in created:
        analog = entry["pattern_from"]
        assert analog in indexed
        assert entry["path"] not in indexed
        assert str(Path(entry["path"]).parent).replace("\\", "/") == str(Path(analog).parent).replace("\\", "/")
    tests = [e for e in created if "test" in e["path"].lower()]
    assert tests, "index with tests must still CREATE a sibling test"
    assert tests[0]["pattern_from"] in indexed


def test_no_service_analog_does_not_invent_top_level_service_path():
    indexed = {"backend/app/index/worker.py", "backend/app/index/enrichment_queue.py"}
    ledger = new_ledger("add notifications")
    ledger.task_ledger["layer_coverage"]["service"] = {"state": "missing", "reason": "no service"}
    invented = propose_creates(ledger, indexed)
    assert not any("/services/" in e["path"] for e in invented)


def test_model_create_includes_alembic_migration_and_router_wire():
    indexed = {
        "backend/app/db/models/chat_conversation.py",
        "backend/alembic/versions/20260806_0018_chat_canvas_content.py",
        "backend/app/api/routes/chat.py",
        "backend/app/api/router.py",
        "backend/app/services/chat_service.py",
        "backend/app/repositories/chat_repository.py",
        "backend/tests/test_chat_service.py",
    }
    ledger = new_ledger("add notifications")
    for key in LAYER_KEYS:
        ledger.task_ledger["layer_coverage"][key] = {"state": "missing", "reason": f"no {key}"}
    created = propose_creates(ledger, indexed)
    assert any("alembic/versions" in e["path"] for e in created)
    for entry in created:
        ledger.upsert_change("create", entry)
    wires = propose_wires(ledger, indexed)
    assert any(e["path"] == "backend/app/api/router.py" for e in wires)


def test_propose_creates_skips_tests_when_index_has_none():
    indexed = {
        "src/components/NavMain.tsx",
        "src/stores/useTeamStore.ts",
        "src/App.tsx",
    }
    ledger = new_ledger("add in-app notifications")
    for key in LAYER_KEYS:
        ledger.task_ledger["layer_coverage"][key] = {"state": "missing", "reason": f"no {key}"}
    ledger.progress["repo_profile"] = {"kind": "spa", "test_convention": "none"}
    created = propose_creates(ledger, indexed)
    assert not any("test" in e["path"].lower() for e in created)
