"""Layer 0: constants + residual source coverage."""

from __future__ import annotations

from app.intelligence.chunks import build_chunks_for_symbols, compute_line_coverage
from app.intelligence.parser import TreeSitterParser


def test_python_indexes_module_constant_map():
    source = '''ACTION_SCOPE_MAP = {
    "send_email": "email:send",
    "read_email": "email:read",
}

def check_policy(action_name, scopes):
    required = ACTION_SCOPE_MAP.get(action_name)
    return required in scopes
'''
    parsed = TreeSitterParser().parse_file("policy.py", "python", source)
    names = {s.name: s for s in parsed.symbols}
    assert "ACTION_SCOPE_MAP" in names
    assert names["ACTION_SCOPE_MAP"].kind == "constant"
    body = names["ACTION_SCOPE_MAP"].body_snippet or names["ACTION_SCOPE_MAP"].signature
    assert "send_email" in body
    assert "check_policy" in names


def test_js_indexes_const_scope_map():
    source = '''const ACTION_SCOPE_MAP = {
  send_email: 'email:send',
  read_email: 'email:read',
};

function checkPolicy(action, scopes) {
  const required = ACTION_SCOPE_MAP[action.name];
  return scopes.includes(required);
}
'''
    parsed = TreeSitterParser().parse_file("policy.js", "javascript", source)
    names = {s.name: s for s in parsed.symbols}
    assert "ACTION_SCOPE_MAP" in names
    assert names["ACTION_SCOPE_MAP"].kind == "constant"
    assert "checkPolicy" in names


def test_residual_chunks_cover_unclaimed_lines():
    source = '''"""module doc"""
ACTION_SCOPE_MAP = {"send_email": "email:send"}

def check_policy(action_name, scopes):
    return ACTION_SCOPE_MAP.get(action_name) in scopes
'''
    # Simulate only the function being indexed (old behavior).
    symbols = [
        {
            "symbol_id": "fn1",
            "file_path": "policy.py",
            "qualified_name": "check_policy",
            "kind": "function",
            "start_line": 4,
            "end_line": 5,
            "signature": "def check_policy(action_name, scopes):",
            "body_snippet": "return ACTION_SCOPE_MAP.get(action_name) in scopes",
        }
    ]
    chunks = build_chunks_for_symbols(
        project_id="proj",
        symbols=symbols,
        language_by_path={"policy.py": "python"},
        file_sources={"policy.py": source},
    )
    residual = [c for c in chunks if c["kind"] == "source_residual"]
    assert residual, "expected residual chunks for unclaimed lines"
    residual_text = "\n".join(c["text"] for c in residual)
    assert "ACTION_SCOPE_MAP" in residual_text
    assert "email:send" in residual_text

    cov = compute_line_coverage(source=source, symbols=symbols, chunks=chunks)
    assert cov["line_coverage"] >= 0.99
    assert cov["uncovered_non_empty_lines"] == 0
