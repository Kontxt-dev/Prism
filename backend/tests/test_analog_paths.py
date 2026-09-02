"""CREATE-from-analog: sibling paths, never invent a top-level folder."""

from __future__ import annotations

from app.planning.analog_paths import (
    no_analog_concern,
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
    paths = {e["path"] for e in created}
    assert any(p.endswith("notification_service.py") or "notifications" in p for p in paths)
    service = next(e for e in created if e["path"].endswith("_service.py") or "service.py" in e["path"])
    assert service["pattern_from"] == "backend/app/services/chat_service.py"
    assert service["pattern_from"] in indexed
    assert service["path"] not in indexed


def test_no_analog_is_blocking_concern_not_invented_path():
    indexed = {"backend/app/index/worker.py", "backend/app/index/enrichment_queue.py"}
    concern = no_analog_concern("service", indexed)
    assert concern is not None
    assert concern["id"] == "place_service"
    assert "analog" in concern["why_blocking"].lower()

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


def test_missing_ui_modifies_existing_frontend_analog():
    from app.planning.analog_paths import propose_layer_modifies

    indexed = {
        "frontend/components/chat/chat-panel.tsx",
        "frontend/lib/api.ts",
        "backend/app/services/chat_service.py",
    }
    ledger = new_ledger("add notifications")
    for key in LAYER_KEYS:
        ledger.task_ledger["layer_coverage"][key] = {"state": "missing", "reason": f"no {key}"}
    mods = propose_layer_modifies(ledger, indexed)
    paths = {e["path"] for e in mods}
    assert "frontend/components/chat/chat-panel.tsx" in paths
    assert "frontend/lib/api.ts" in paths
