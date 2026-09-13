from app.project_eval.candidates import extract_candidates


def _kinds(cands, kind):
    return [c for c in cands if c.kind == kind]


def test_python_except_pass_and_logger_both_handlers():
    src_pass = "def f():\n    try:\n        x()\n    except Exception:\n        pass\n"
    src_log = "def f():\n    try:\n        x()\n    except Exception:\n        logger.info('x')\n"
    a = extract_candidates("a.py", src_pass, language="python", changed=True)
    b = extract_candidates("b.py", src_log, language="python", changed=True)
    assert _kinds(a, "error_handler")
    assert _kinds(b, "error_handler")
    assert _kinds(a, "changed_symbol")


def test_js_catch_variants():
    srcs = [
        "p.catch(() => [])\n",
        "p.catch(() => undefined)\n",
        "try { f() } catch { void e }\n",
    ]
    for i, src in enumerate(srcs):
        cands = extract_candidates(f"a{i}.js", src, language="javascript", changed=True)
        assert _kinds(cands, "error_handler"), src


def test_go_nil_compare_any_ident():
    src = "package p\nfunc F() {\n    if p != nil {\n        return\n    }\n}\n"
    cands = extract_candidates("a.go", src, language="go", changed=True)
    assert _kinds(cands, "error_handler")


def test_go_parenthesized_nil_compare():
    src = "package p\nfunc F() {\n    if (p != nil) {\n        return\n    }\n}\n"
    cands = extract_candidates("a.go", src, language="go", changed=True)
    assert _kinds(cands, "error_handler")


def test_go_testing_abi_without_collect():
    src = (
        "package p\n"
        'import "testing"\n'
        "func TestFoo(t *testing.T) {\n"
        "    t.Fatal(\"x\")\n"
        "}\n"
        "func helper() {}\n"
    )
    cands = extract_candidates("foo_test.go", src, language="go", changed=False)
    units = _kinds(cands, "test_unit")
    assert any(c.symbol_qname and "TestFoo" in (c.symbol_qname or "") for c in units)
    assert not any(c.symbol_qname and c.symbol_qname.endswith("helper") for c in units)


def test_call_node_without_ignore_pack():
    src = "def f(err):\n    ignore(err)\n"
    cands = extract_candidates("a.py", src, language="python", changed=True)
    assert _kinds(cands, "changed_symbol")
    assert _kinds(cands, "call_graph_slice") or any(
        c.kind == "changed_symbol" for c in cands
    )


def test_js_test_unit_from_collect():
    empty = 'it("x", () => {})\n'
    with_call = 'it("x", () => { expect(1).toBe(1) })\n'
    a = extract_candidates(
        "a.test.js", empty, language="javascript", changed=True, collected_test_paths={"a.test.js"}
    )
    b = extract_candidates(
        "b.test.js",
        with_call,
        language="javascript",
        changed=True,
        collected_test_paths={"b.test.js"},
    )
    assert _kinds(a, "test_unit")
    assert _kinds(b, "test_unit")


def test_unparsed_kotlin():
    src = "fun main() { try { x() } catch (e: Exception) {} }\n"
    cands = extract_candidates("Main.kt", src, language="kotlin", changed=True)
    assert all(c.kind == "unparsed_file" for c in cands)
    assert cands
    assert not _kinds(cands, "error_handler")


def test_eval_grep_is_identifier_only():
    from app.project_eval.tools import is_identifier_pattern

    assert is_identifier_pattern("handleLogin")
    assert is_identifier_pattern("foo.bar")
    assert not is_identifier_pattern(r"except:\s*pass")
    assert not is_identifier_pattern(".catch(() => [])")
