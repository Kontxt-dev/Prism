"""Select-only question validation rules."""

from __future__ import annotations

from app.planning.ledger import new_ledger
from app.planning.question_compiler import (
    REGENERATE_ID,
    drop_rejected_labels,
    ensure_regenerate,
    merge_duplicate_implies,
    recommended_first,
    validate_questions,
)


def _sample_question(*, n_options: int = 3) -> dict:
    opts = [
        {
            "id": f"opt_{i}",
            "label": f"Option {i}",
            "description": f"Desc {i}",
            "implies": f"MODIFY src/file{i}.tsx",
            "implies_paths": [f"src/file{i}.tsx"],
        }
        for i in range(n_options)
    ]
    return {
        "id": "D1",
        "header": "Sync UI",
        "question": "How should sync status appear?",
        "axis": "display_surface",
        "recommended": "opt_0",
        "options": opts,
    }


def test_merge_duplicate_implies():
    merged = merge_duplicate_implies(
        [
            {"id": "queue", "label": "Queue", "implies": "MODIFY enrichment_queue.py worker.py"},
            {"id": "also_queue", "label": "Same files", "implies": "MODIFY worker.py, enrichment_queue.py"},
            {"id": "gateway", "label": "Gateway", "implies": "MODIFY llm_gateway.py"},
        ]
    )
    product = [o for o in merged if o["id"] != REGENERATE_ID]
    assert {o["id"] for o in product} == {"queue", "gateway"}


def test_validate_requires_three_product_options():
    raw = [_sample_question(n_options=2)]
    assert validate_questions(raw, batch=3) == []
    out = validate_questions([_sample_question(n_options=3)], batch=3)
    assert len(out) == 1
    product = [o for o in out[0]["options"] if o["id"] != REGENERATE_ID]
    assert len(product) >= 3


def test_validate_caps_batch_and_adds_regenerate():
    ledger = new_ledger("x")
    ledger.progress["indexed_paths"] = [f"src/file{i}.tsx" for i in range(6)]
    raw = [_sample_question(n_options=3) for _ in range(5)]
    for i, q in enumerate(raw):
        q["id"] = f"Q{i}"
        q["axis"] = f"axis_{i}"
    validated = validate_questions(raw, batch=3, ledger=ledger)
    assert len(validated) <= 3
    assert validated[0]["options"][-1]["id"] == REGENERATE_ID


def test_validate_drops_questions_with_fewer_than_three_product_options():
    raw = [
        {
            "id": "bad",
            "header": "OnlyTwo",
            "question": "Pick?",
            "recommended": "a",
            "options": [
                {"id": "a", "label": "A", "implies": "MODIFY a.py", "implies_paths": ["a.py"]},
                {"id": "b", "label": "B", "implies": "MODIFY b.py", "implies_paths": ["b.py"]},
            ],
        }
    ]
    assert validate_questions(raw, batch=3) == []


def test_ensure_regenerate_and_recommended_first_helpers():
    opts = ensure_regenerate([{"id": "b", "label": "B"}, {"id": "a", "label": "A"}])
    ordered = recommended_first(opts, "a")
    assert ordered[0]["id"] == "a"
    assert ordered[-1]["id"] == REGENERATE_ID


def test_drop_rejected_labels():
    ledger = new_ledger("x")
    ledger.task_ledger["rejected_option_labels"] = ["option 0"]
    opts = [
        {"id": "opt_0", "label": "Option 0", "implies": "MODIFY a.py"},
        {"id": "opt_1", "label": "Option 1", "implies": "MODIFY b.py"},
        {"id": "opt_2", "label": "Option 2", "implies": "MODIFY c.py"},
    ]
    dropped = drop_rejected_labels(opts, ledger)
    labels = {o["label"] for o in dropped}
    assert "Option 0" not in labels
    assert len(dropped) >= 2


def test_paths_from_implies_keeps_go_and_structured_array():
    from app.planning.question_compiler import option_implies_paths, paths_from_implies

    indexed = {"internal/billing/worker.go", "internal/billing/service.go"}
    paths = paths_from_implies("MODIFY `internal/billing/worker.go`", indexed=indexed)
    assert "internal/billing/worker.go" in paths
    opt = {"implies": "touch the worker", "implies_paths": ["internal/billing/service.go"]}
    assert option_implies_paths(opt, indexed=indexed) == ["internal/billing/service.go"]


def test_validate_assigns_unique_ids_and_drops_winner_file_set():
    ledger = new_ledger("x")
    ledger.progress["indexed_paths"] = [
        "src/components/NavMain.tsx",
        "src/pages/Other.tsx",
        "src/stores/useTeamStore.ts",
    ]
    ledger.task_ledger["winning_design"] = {
        "name": "nav",
        "files": ["src/components/NavMain.tsx"],
        "implies": "MODIFY src/components/NavMain.tsx",
    }
    raw = [
        {
            "id": "D1",
            "header": "Nav",
            "question": "Where?",
            "axis": "display_surface",
            "recommended": "a",
            "options": [
                {"id": "a", "label": "Nav", "implies": "MODIFY src/components/NavMain.tsx", "implies_paths": ["src/components/NavMain.tsx"]},
                {"id": "b", "label": "Other", "implies": "MODIFY src/pages/Other.tsx", "implies_paths": ["src/pages/Other.tsx"]},
                {"id": "c", "label": "Third", "implies": "MODIFY src/pages/Other.tsx", "implies_paths": ["src/pages/Other.tsx"]},
            ],
        },
        {
            "id": "D1",
            "header": "Again",
            "question": "State?",
            "axis": "state_owner",
            "recommended": "s",
            "options": [
                {"id": "s", "label": "Store", "implies": "MODIFY src/stores/useTeamStore.ts", "implies_paths": ["src/stores/useTeamStore.ts"]},
                {"id": "n", "label": "None", "implies": "MODIFY src/pages/Other.tsx", "implies_paths": ["src/pages/Other.tsx"]},
                {"id": "m", "label": "More", "implies": "MODIFY src/pages/Other.tsx", "implies_paths": ["src/pages/Other.tsx"]},
            ],
        },
    ]
    out = validate_questions(raw, batch=3, ledger=ledger)
    ids = [q["id"] for q in out]
    assert ids == list(dict.fromkeys(ids))
    assert all(q["id"].startswith("D") for q in out)


def test_validate_drops_invented_implies_paths():
    ledger = new_ledger("x")
    ledger.progress["indexed_paths"] = ["src/components/NavMain.tsx"]
    raw = [
        {
            "id": "D1",
            "header": "Where",
            "question": "Where should it show?",
            "recommended": "a",
            "options": [
                {
                    "id": "a",
                    "label": "Invented",
                    "implies": "MODIFY src/does/not/exist.tsx",
                    "implies_paths": ["src/does/not/exist.tsx"],
                },
                {
                    "id": "b",
                    "label": "Also invented",
                    "implies": "MODIFY src/fake/Other.tsx",
                    "implies_paths": ["src/fake/Other.tsx"],
                },
                {
                    "id": "c",
                    "label": "Still invented",
                    "implies": "MODIFY src/fake/Third.tsx",
                    "implies_paths": ["src/fake/Third.tsx"],
                },
            ],
        }
    ]
    assert validate_questions(raw, batch=3, ledger=ledger) == []


def test_validate_keeps_create_sibling_and_indexed_modify():
    ledger = new_ledger("x")
    ledger.progress["indexed_paths"] = [
        "backend/app/services/chat_service.py",
        "backend/app/api/router.py",
    ]
    raw = [
        {
            "id": "D1",
            "header": "Approach",
            "question": "Extend or create?",
            "recommended": "a",
            "options": [
                {
                    "id": "a",
                    "label": "Create sibling",
                    "implies": "CREATE backend/app/services/notify_service.py",
                    "implies_paths": ["backend/app/services/notify_service.py"],
                },
                {
                    "id": "b",
                    "label": "Extend analog",
                    "implies": "MODIFY backend/app/services/chat_service.py",
                    "implies_paths": ["backend/app/services/chat_service.py"],
                },
                {
                    "id": "c",
                    "label": "Extend router",
                    "implies": "MODIFY backend/app/api/router.py",
                    "implies_paths": ["backend/app/api/router.py"],
                },
            ],
        }
    ]
    out = validate_questions(raw, batch=3, ledger=ledger)
    assert len(out) == 1
    product_ids = {o["id"] for o in out[0]["options"] if o["id"] != REGENERATE_ID}
    assert product_ids == {"a", "b", "c"}
