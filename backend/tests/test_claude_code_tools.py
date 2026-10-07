"""Claude Code MCP bridge lookups: pure functions over a fake repository."""

from __future__ import annotations

from app.services import claude_code_tools as tools


def _sym(sid: str, name: str, path: str, start: int, end: int, **extra) -> dict:
    return {
        "symbol_id": sid,
        "name": name,
        "qualified_name": extra.pop("qualified_name", name),
        "kind": extra.pop("kind", "function"),
        "file_path": path,
        "start_line": start,
        "end_line": end,
        "signature": extra.pop("signature", f"def {name}()"),
        "docstring": extra.pop("docstring", None),
        "body_snippet": "ignored",
        **extra,
    }


class FakeRepo:
    def __init__(self, symbols: dict[str, list[dict]], edges: dict[str, dict] | None = None, tests: dict[str, list[dict]] | None = None):
        self.symbols = symbols  # project_id -> symbols
        self.edges = edges or {}
        self.tests = tests or {}

    def list_symbols_in_file(self, project_id, file_path, *, kinds=None, limit=40):
        rows = [s for s in self.symbols.get(project_id, []) if s["file_path"] == file_path]
        return sorted(rows, key=lambda s: s["start_line"])[:limit]

    def search_exact_identifiers(self, project_id, identifiers, *, limit=20):
        name = identifiers[0].lower()
        rows = [
            s for s in self.symbols.get(project_id, [])
            if s["name"].lower() == name or s["qualified_name"].lower().endswith("." + name) or s["qualified_name"].lower() == name
        ]
        return rows[:limit]

    def get_symbol_context(self, project_id, symbol_id_value, hops=2):
        return self.edges.get(symbol_id_value, {"callers": [], "callees": []})

    def list_test_symbols_for(self, project_id, symbol_id_value):
        return self.tests.get(symbol_id_value, [])


def test_outline_is_source_ordered_without_bodies():
    repo = FakeRepo({"p": [
        _sym("b", "second", "app/x.py", 30, 40, docstring="Second thing.\nMore detail."),
        _sym("a", "first", "app/x.py", 1, 10),
    ]})
    out = tools.file_outline(repo, ["p"], "app/x.py")
    assert [s["name"] for s in out] == ["first", "second"]
    assert out[1]["doc"] == "Second thing."
    assert "body_snippet" not in out[0]


def test_outline_strips_leading_repo_folder():
    repo = FakeRepo({"p": [_sym("a", "f", "app/x.py", 1, 2)]})
    assert tools.file_outline(repo, ["p"], "myrepo/app/x.py", project_root_name="myrepo")


def test_overlay_wins_over_base_project():
    repo = FakeRepo({
        "overlay": [_sym("new", "login", "auth.py", 5, 9)],
        "base": [_sym("old", "login", "auth.py", 1, 3)],
    })
    assert tools.find_symbols(repo, ["overlay", "base"], "login")[0]["symbol_id"] == "new"


def test_find_symbols_narrows_by_file():
    repo = FakeRepo({"p": [
        _sym("a", "save", "a.py", 1, 2),
        _sym("b", "save", "b.py", 1, 2),
    ]})
    out = tools.find_symbols(repo, ["p"], "save", file_path="b.py")
    assert [s["file_path"] for s in out] == ["b.py"]


def test_references_reports_callers_tests_and_ambiguity():
    target = _sym("t", "charge", "billing.py", 10, 20)
    other = _sym("o", "charge", "legacy.py", 1, 5)
    caller = _sym("c", "checkout", "cart.py", 3, 8)
    test = _sym("tt", "test_charge", "tests/test_billing.py", 1, 4)
    repo = FakeRepo(
        {"p": [target, other]},
        edges={"t": {"callers": [caller], "callees": []}},
        tests={"t": [test]},
    )
    out = tools.symbol_references(repo, ["p"], "charge")
    assert out["symbol"]["file_path"] == "billing.py"
    assert [c["name"] for c in out["callers"]] == ["checkout"]
    assert [t["name"] for t in out["tests"]] == ["test_charge"]
    assert out["ambiguous"][0]["file_path"] == "legacy.py"


def test_references_unknown_symbol_is_empty_not_error():
    out = tools.symbol_references(FakeRepo({"p": []}), ["p"], "nope")
    assert out["symbol"] is None and out["callers"] == []


def test_format_ticket_orders_constraints_before_code_and_cuts_on_line():
    snapshot = {
        "work_key": "PAY-12",
        "work_context": {
            "title": "Retry failed charges",
            "status": "In Progress",
            "body_raw": "Charges that fail with a 5xx should be retried.",
            "requirements": ["Retry up to 3 times", "Use exponential backoff"],
            "constraints": ["Never double-charge"],
            "scope_boundaries": {"in": [], "out": ["Refund flow"]},
        },
        "code_targets": [{"file_path": "billing.py"}, {"file_path": "billing.py"}, {"file_path": "retry.py"}],
    }
    text = tools.format_ticket(snapshot)
    assert text.startswith("# PAY-12: Retry failed charges (In Progress)")
    assert text.index("Never double-charge") < text.index("billing.py")
    assert "Out of scope:\n- Refund flow" in text
    assert text.count("billing.py") == 1

    short = tools.format_ticket(snapshot, max_chars=120)
    assert short.endswith("…(truncated)")
    assert all(not line.startswith("- Retry up to 3") or line == "- Retry up to 3 times" for line in short.splitlines())
