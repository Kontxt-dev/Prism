"""Extract high-value literals and identifiers from natural-language queries."""

from __future__ import annotations

import re
from dataclasses import dataclass


_QUOTED = re.compile(r"""(['"`])(?P<body>(?:\\.|(?!\1).)+)\1""")
# Single-colon scopes (email:send) and multi-segment DSL (amount:gt:1000, metadata.amount:gt:1000).
_SCOPE_LIKE = re.compile(r"\b([a-zA-Z][\w-]{0,40}:[a-zA-Z][\w.-]{0,40})\b")
_CONDITION_DSL = re.compile(
    r"\b([a-zA-Z_][\w.]{0,48}(?::[a-zA-Z_][\w-]{0,24}){1,3}(?::[\w.-]{1,32})?)\b"
)
_SNAKE = re.compile(r"\b([a-z][a-z0-9]*(?:_[a-z0-9]+)+)\b")
_CAMEL = re.compile(r"\b([a-z]+(?:[A-Z][a-z0-9]+)+)\b")
_CONST = re.compile(r"\b([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+)\b")
_PATH = re.compile(r"\b([\w.-]+(?:/[\w.-]+)+\.\w{1,10})\b")
_STACK = re.compile(r"\b([\w./\\-]+\.(?:py|js|ts|tsx|go|rs|java|rb|php)):(\d+)\b")
# Hyphenated package / product names (ref-sdk-node, ref-sdk-py).
_HYPHEN_PKG = re.compile(r"\b([a-zA-Z][\w]{0,24}(?:-[\w]{1,24}){1,4})\b")
# HTTP-ish routes including {param} segments.
_ROUTE = re.compile(
    r"(?<![A-Za-z0-9_])(/[A-Za-z0-9_./{}-]{2,80})(?:\b|(?=[?\s,]|$))"
)
# Call forms: check(), enforce(, Foo.bar(
_CALL = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]{1,48})\s*\(")
# Dotted fields: metadata.amount
_DOTTED = re.compile(r"\b([a-zA-Z_][\w]{0,32}(?:\.[a-zA-Z_][\w]{0,32}){1,4})\b")


@dataclass(frozen=True)
class QueryLiterals:
    quoted: tuple[str, ...] = ()
    scopes: tuple[str, ...] = ()
    identifiers: tuple[str, ...] = ()
    constants: tuple[str, ...] = ()
    paths: tuple[str, ...] = ()
    packages: tuple[str, ...] = ()
    routes: tuple[str, ...] = ()
    calls: tuple[str, ...] = ()
    conditions: tuple[str, ...] = ()
    dotted_fields: tuple[str, ...] = ()
    stack_frames: tuple[tuple[str, int], ...] = ()
    all_literals: tuple[str, ...] = ()

    def pin_terms(self, *, limit: int = 12) -> list[str]:
        """Ordered unique terms that should be exact/Zoekt pinned."""
        ordered: list[str] = []
        seen: set[str] = set()

        def _add(term: str) -> None:
            cleaned = term.strip()
            if not cleaned or len(cleaned) < 2:
                return
            key = cleaned.lower()
            if key in seen:
                return
            seen.add(key)
            ordered.append(cleaned)

        for t in self.quoted:
            _add(t)
        for t in self.conditions:
            _add(t)
        for t in self.scopes:
            _add(t)
        for t in self.constants:
            _add(t)
        for t in self.packages:
            _add(t)
        for t in self.routes:
            _add(t)
            # Also pin leaf segment for fuzzy lexical (revoke from /tokens/revoke).
            leaf = t.rstrip("/").rsplit("/", 1)[-1]
            if leaf and "{" not in leaf and len(leaf) >= 3:
                _add(leaf)
        for t in self.calls:
            _add(t)
        for t in self.dotted_fields:
            _add(t)
        for t in self.identifiers:
            _add(t)
        for t in self.paths:
            _add(t)
        for path, line in self.stack_frames:
            _add(f"{path}:{line}")
            _add(path)
        return ordered[:limit]


def extract_query_literals(query: str) -> QueryLiterals:
    text = query or ""
    quoted = [m.group("body") for m in _QUOTED.finditer(text)]
    # Strip quotes from the working text for other extractors.
    stripped = _QUOTED.sub(" ", text)

    # Condition DSL requires >=2 colon segments (metadata.amount:gt:1000);
    # single-colon tokens (email:send) are scopes, not conditions.
    conditions = [c for c in _CONDITION_DSL.findall(stripped) if c.count(":") >= 2]
    scopes = _SCOPE_LIKE.findall(stripped)
    # Prefer full DSL conditions over truncated single-colon slices.
    condition_set = {c.lower() for c in conditions}
    scopes = [s for s in scopes if s.lower() not in condition_set and not any(
        c.lower().startswith(s.lower() + ":") or c.lower().endswith(":" + s.lower())
        for c in conditions
    )]

    constants = _CONST.findall(stripped)
    snakes = _SNAKE.findall(stripped)
    camels = _CAMEL.findall(stripped)
    paths = _PATH.findall(stripped)
    frames = [(m.group(1).replace("\\", "/"), int(m.group(2))) for m in _STACK.finditer(stripped)]
    packages = [
        m.group(1)
        for m in _HYPHEN_PKG.finditer(stripped)
        if m.group(1).count("-") >= 1 and not m.group(1).lower().startswith("http")
    ]
    routes = []
    for m in _ROUTE.finditer(stripped):
        route = m.group(1)
        # Drop bare extensions mistaken as routes.
        if route.count("/") >= 1 and not route.endswith((".py", ".js", ".ts", ".md")):
            routes.append(route)
    call_stop = {
        "if",
        "for",
        "while",
        "switch",
        "return",
        "def",
        "class",
        "function",
        "async",
        "await",
        "new",
        "print",
        "len",
        "str",
        "int",
        "list",
        "dict",
        "how",
        "what",
        "when",
        "where",
        "does",
        "with",
        "from",
        "like",
        "map",
        "maps",
    }
    calls = [
        m.group(1)
        for m in _CALL.finditer(stripped)
        if m.group(1).lower() not in call_stop
    ]
    dotted = [
        m.group(1)
        for m in _DOTTED.finditer(stripped)
        if not m.group(1).endswith((".py", ".js", ".ts", ".md", ".json"))
    ]

    # Drop ultra-common snake tokens that are not code identifiers.
    stop = {
        "to",
        "for",
        "and",
        "the",
        "with",
        "from",
        "like",
        "does",
        "how",
        "what",
        "when",
        "where",
        "required",
        "scope",
        "action",
        "name",
        "map",
        "maps",
        "sdk",
        "end",
        "to_end",
    }
    identifiers = [t for t in (*snakes, *camels) if t.lower() not in stop]

    # Filter hyphen packages that are prose (end-to-end already excluded by pattern needing word chars).
    pkg_stop = {"end-to-end", "out-of-the-box", "one-off", "re-evaluate", "pub-sub"}
    packages = [p for p in packages if p.lower() not in pkg_stop]

    all_literals: list[str] = []
    seen: set[str] = set()
    for term in (
        *quoted,
        *conditions,
        *scopes,
        *constants,
        *packages,
        *routes,
        *calls,
        *dotted,
        *identifiers,
        *paths,
    ):
        key = term.lower()
        if key in seen:
            continue
        seen.add(key)
        all_literals.append(term)

    return QueryLiterals(
        quoted=tuple(quoted),
        scopes=tuple(dict.fromkeys(scopes)),
        identifiers=tuple(dict.fromkeys(identifiers)),
        constants=tuple(dict.fromkeys(constants)),
        paths=tuple(dict.fromkeys(paths)),
        packages=tuple(dict.fromkeys(packages)),
        routes=tuple(dict.fromkeys(routes)),
        calls=tuple(dict.fromkeys(calls)),
        conditions=tuple(dict.fromkeys(conditions)),
        dotted_fields=tuple(dict.fromkeys(dotted)),
        stack_frames=tuple(frames),
        all_literals=tuple(all_literals),
    )


def zoekt_literal_query(term: str) -> str:
    """Escape a term for Zoekt literal matching."""
    cleaned = (term or "").strip()
    if not cleaned:
        return ""
    # Prefer substring regex for scope-like, DSL, routes, and path tokens.
    if ":" in cleaned or "/" in cleaned or cleaned.endswith((".py", ".js", ".ts", ".go")):
        escaped = re.escape(cleaned)
        return f"regex:{escaped}"
    # Escape Zoekt special chars inside quotes by using regex.
    if re.search(r"[^\w.\-]", cleaned):
        return f"regex:{re.escape(cleaned)}"
    return f'"{cleaned}"'
