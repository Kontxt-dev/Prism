"""Stack trace parser — deterministic, no LLM.

Parses pasted or API-fetched stack traces from:
  - Python (Traceback, Sentry format)
  - JavaScript / TypeScript (V8 / Node / browser)
  - Go (goroutine stack)
  - Java / Kotlin (JVM format)
  - Ruby

Returns a list of StackFrame objects with in_app=True for user code frames.

Usage:
    frames = parse_stack_trace(raw_text, language_hint="python")
    error = build_error_context(raw_text, language_hint="python")
"""
from __future__ import annotations

import re

from app.schemas.synthesis import ErrorContext, StackFrame

# ── Python ────────────────────────────────────────────────────────────────────
_PY_FRAME = re.compile(
    r'File "([^"]+)", line (\d+), in (\S+)',
)
_PY_ERROR = re.compile(r'^(\w[\w.]*Error|Exception):\s*(.+)$', re.MULTILINE)

# ── JS / TS ───────────────────────────────────────────────────────────────────
_JS_FRAME_AT = re.compile(
    r'at (?:(?P<fn>[\w.<>$\[\]]+) \()?(?P<file>[^\s:)]+):(?P<line>\d+)(?::\d+)?\)?'
)
_JS_ERROR = re.compile(r'^([A-Z]\w+Error):\s*(.+)$', re.MULTILINE)

# ── Go ────────────────────────────────────────────────────────────────────────
_GO_FRAME = re.compile(r'\t([^\s:]+\.go):(\d+)')
_GO_FN = re.compile(r'^(\S+/\S+)\(')

# ── Java / Kotlin ─────────────────────────────────────────────────────────────
_JAVA_FRAME = re.compile(r'at ([\w.$]+)\.([\w<>$]+)\(([^:]+):(\d+)\)')
_JAVA_ERROR = re.compile(r'^([\w.]+Exception|[\w.]+Error):\s*(.+)$', re.MULTILINE)

# Patterns that look like stdlib / framework internals (not user code)
_NON_APP_PATTERNS = [
    re.compile(r'site-packages'),
    re.compile(r'node_modules'),
    re.compile(r'/usr/lib'),
    re.compile(r'/usr/local/lib'),
    re.compile(r'<frozen'),
    re.compile(r'<string>'),
    re.compile(r'python\d\.\d+/'),
    re.compile(r'java\.'),
    re.compile(r'sun\.'),
    re.compile(r'com\.sun'),
    re.compile(r'kotlin\.'),
    re.compile(r'kotlinx\.'),
    re.compile(r'goroutine \d+'),
]


def _is_app_frame(path: str) -> bool:
    return not any(p.search(path) for p in _NON_APP_PATTERNS)


def _normalize_path(path: str) -> str:
    """Strip absolute prefixes, keep relative path."""
    path = path.replace("\\", "/")
    for prefix in ("/app/", "/workspace/", "/home/", "/Users/", "/var/task/"):
        if path.startswith(prefix):
            path = path[len(prefix):]
            break
    return path.lstrip("/")


def parse_python_trace(text: str) -> list[StackFrame]:
    frames: list[StackFrame] = []
    for m in _PY_FRAME.finditer(text):
        path = _normalize_path(m.group(1))
        frames.append(StackFrame(
            path=path,
            line=int(m.group(2)),
            function=m.group(3),
            in_app=_is_app_frame(path),
        ))
    return frames


def parse_js_trace(text: str) -> list[StackFrame]:
    frames: list[StackFrame] = []
    for m in _JS_FRAME_AT.finditer(text):
        path = _normalize_path(m.group("file"))
        if path.startswith("(") or path in ("native", "<anonymous>"):
            continue
        frames.append(StackFrame(
            path=path,
            line=int(m.group("line")),
            function=m.group("fn"),
            in_app=_is_app_frame(path),
        ))
    return frames


def parse_go_trace(text: str) -> list[StackFrame]:
    frames: list[StackFrame] = []
    lines = text.splitlines()
    current_fn: str | None = None
    for line in lines:
        fn_m = _GO_FN.match(line.strip())
        if fn_m:
            current_fn = fn_m.group(1).split("/")[-1]
        frame_m = _GO_FRAME.search(line)
        if frame_m:
            path = _normalize_path(frame_m.group(1))
            frames.append(StackFrame(
                path=path,
                line=int(frame_m.group(2)),
                function=current_fn,
                in_app=_is_app_frame(path),
            ))
    return frames


def parse_java_trace(text: str) -> list[StackFrame]:
    frames: list[StackFrame] = []
    for m in _JAVA_FRAME.finditer(text):
        path = _normalize_path(m.group(3))
        frames.append(StackFrame(
            path=path,
            line=int(m.group(4)),
            function=f"{m.group(1)}.{m.group(2)}",
            in_app=_is_app_frame(path) and not path.startswith("java"),
        ))
    return frames


def _extract_error_title(text: str) -> tuple[str, str]:
    """Return (title, message) from error header line."""
    for pattern, kind in [(_PY_ERROR, "python"), (_JS_ERROR, "js"), (_JAVA_ERROR, "java")]:
        m = pattern.search(text)
        if m:
            return m.group(1), m.group(2)
    # Last resort: first non-empty line
    for line in text.splitlines():
        line = line.strip()
        if line:
            return line[:120], ""
    return "Unknown error", ""


def parse_stack_trace(
    text: str,
    language_hint: str | None = None,
) -> list[StackFrame]:
    """Auto-detect language and parse stack frames."""
    if not text or not text.strip():
        return []

    # Heuristic detection
    if language_hint in ("python", "py") or "Traceback" in text or "File \"" in text:
        return parse_python_trace(text)
    if language_hint in ("javascript", "typescript", "js", "ts") or "    at " in text:
        return parse_js_trace(text)
    if language_hint == "go" or "goroutine" in text or ".go:" in text:
        return parse_go_trace(text)
    if language_hint in ("java", "kotlin") or "at com." in text or "at java." in text:
        return parse_java_trace(text)

    # Try all parsers and return the one with the most in_app frames
    candidates = [
        parse_python_trace(text),
        parse_js_trace(text),
        parse_go_trace(text),
        parse_java_trace(text),
    ]
    best = max(candidates, key=lambda fs: sum(1 for f in fs if f.in_app), default=[])
    return best


def build_error_context(
    raw: str,
    source: str = "paste",
    language_hint: str | None = None,
) -> ErrorContext:
    """Parse a raw error string into a structured ErrorContext."""
    frames = parse_stack_trace(raw, language_hint)
    title, message = _extract_error_title(raw)
    return ErrorContext(
        source=source,
        title=title,
        message=message or raw[:300],
        stack_frames=frames,
    )
