"""Section-level checks for enhance-prompt canvases (not Q&A claim splitting)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from app.intelligence.answer_verifier import _CITATION_RE, _MARKDOWN_PATH_RE
from app.intelligence.task_kind import CHANGE_EXISTING, DEBUG, IMPLEMENT_NEW, is_non_code_path

_ROOT_CAUSE_RE = re.compile(r"(?im)^##\s+Root Cause\b")
_OPEN_Q_RE = re.compile(r"(?im)^##\s+Open Questions\b")
_ALREADY_EXISTS_RE = re.compile(
    r"\b(already exists|currently implemented|the (feature|api|endpoint) (is|lives) in|"
    r"existing implementation of this feature)\b",
    re.IGNORECASE,
)
_FILES_SECTION_RE = re.compile(
    r"(?im)^##\s+Files Likely Touched\b.*?(?=^##\s|\Z)",
    re.DOTALL,
)
_CONTEXT_SECTION_RE = re.compile(
    r"(?im)^##\s+Context\b.*?(?=^##\s|\Z)",
    re.DOTALL,
)
_PROPOSED_HINT_RE = re.compile(
    r"\b(proposed|new to create|to create \(proposed\)|new file)\b",
    re.IGNORECASE,
)
_ANALOG_CHANNELS = frozenset(
    {
        "read_file",
        "scaffold_seam",
        "scaffold_manifest",
        "manifest",
        "scaffold_shared",
        "scaffold_docs",
        "scaffold_listing",
    }
)


@dataclass
class CanvasVerification:
    ok: bool
    violations: list[str] = field(default_factory=list)
    stripped: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "violations": self.violations,
            "stripped": self.stripped,
            "status": "verified_complete" if self.ok else "canvas_violations",
        }


def _content_paths(symbols: list[dict[str, Any]]) -> set[str]:
    out: set[str] = set()
    for row in symbols or []:
        path = str(row.get("file_path") or "").replace("\\", "/")
        if not path or is_non_code_path(path):
            continue
        channels = row.get("match_channels") or []
        code = (row.get("code") or row.get("chunk_text") or "").strip()
        is_content = "read_file" in channels or row.get("kind") == "file_read"
        if is_content and code:
            out.add(path)
            out.add(path.rsplit("/", 1)[-1])
        if any(
            c in channels
            for c in ("scaffold_seam", "scaffold_manifest", "manifest", "scaffold_docs")
        ):
            out.add(path)
            out.add(path.rsplit("/", 1)[-1])
    return out


def _analog_dirs(symbols: list[dict[str, Any]], listing_dirs: list[str] | None) -> set[str]:
    dirs: set[str] = set()
    for d in listing_dirs or []:
        if d:
            dirs.add(d.replace("\\", "/").rstrip("/"))
    for row in symbols or []:
        path = str(row.get("file_path") or "").replace("\\", "/")
        channels = row.get("match_channels") or []
        if "scaffold_listing" in channels and path:
            dirs.add(path.rstrip("/"))
        if path and "/" in path and any(
            c in channels for c in ("read_file", "scaffold_seam", "scaffold_shared")
        ):
            dirs.add(path.rsplit("/", 1)[0])
    return dirs


def _cited_paths(text: str) -> list[tuple[str, int | None, int | None]]:
    found: list[tuple[str, int | None, int | None]] = []
    for match in _CITATION_RE.finditer(text or ""):
        start = int(match.group("start"))
        end = int(match.group("end") or start)
        found.append((match.group("path").replace("\\", "/"), start, end))
    for match in _MARKDOWN_PATH_RE.finditer(text or ""):
        path = match.group("path").replace("\\", "/")
        start = int(match.group("start")) if match.group("start") else None
        end = int(match.group("end")) if match.group("end") else start
        found.append((path, start, end))
    return found


def _has_manifest_span(symbols: list[dict[str, Any]]) -> bool:
    for row in symbols or []:
        channels = row.get("match_channels") or []
        path = str(row.get("file_path") or "").lower()
        if "scaffold_manifest" in channels or "manifest" in channels:
            return True
        base = path.rsplit("/", 1)[-1]
        if base in {
            "package.json",
            "requirements.txt",
            "pyproject.toml",
            "go.mod",
            "cargo.toml",
        }:
            return True
    return False


def verify_canvas(
    *,
    text: str,
    task_kind: str,
    symbols: list[dict[str, Any]] | None = None,
    listing_dirs: list[str] | None = None,
    seam_paths: list[str] | None = None,
    analog_present: bool | None = None,
) -> CanvasVerification:
    symbols = symbols or []
    violations: list[str] = []
    body = text or ""

    if task_kind == IMPLEMENT_NEW and _ROOT_CAUSE_RE.search(body):
        violations.append("Root Cause must be omitted for new-feature canvases.")

    if task_kind == DEBUG:
        if not _ROOT_CAUSE_RE.search(body) and not _OPEN_Q_RE.search(body):
            violations.append("Bug canvases need Root Cause or Open Questions.")

    if _ALREADY_EXISTS_RE.search(body) and task_kind == IMPLEMENT_NEW:
        violations.append("Canvas claims the feature already exists.")

    allowed = _content_paths(symbols)
    analog_dirs = _analog_dirs(symbols, listing_dirs)
    for path, _start, _end in _cited_paths(body):
        if is_non_code_path(path):
            continue
        base = path.rsplit("/", 1)[-1]
        parent = path.rsplit("/", 1)[0] if "/" in path else ""
        if path in allowed or base in allowed:
            if task_kind == IMPLEMENT_NEW and not _path_has_analog_channel(symbols, path):
                violations.append(f"Analog citation is not from analog/seam/manifest: {path}")
            continue
        parent_is_analog = bool(parent) and (
            parent in analog_dirs
            or any(parent == d or parent.startswith(d + "/") for d in analog_dirs)
        )
        # Unopened paths are allowed only as labeled proposals next to a listed analog dir.
        if parent_is_analog and _PROPOSED_HINT_RE.search(body):
            continue
        violations.append(f"Cited existing path not in retrieved content: {path}")

    has_analog = analog_present
    if has_analog is None:
        has_analog = any(
            "read_file" in (row.get("match_channels") or [])
            or row.get("kind") == "file_read"
            or "scaffold_shared" in (row.get("match_channels") or [])
            for row in symbols
        )
    has_seam = bool(seam_paths) or any(
        "scaffold_seam" in (row.get("match_channels") or []) for row in symbols
    )
    if task_kind == IMPLEMENT_NEW and not has_analog and not has_seam:
        if not _OPEN_Q_RE.search(body):
            violations.append(
                "Missing analog and registration seam — Open Questions is required."
            )

    lib_claim = re.search(
        r"\b(already (includes|has)|use (react query|lodash|express))\b", body, re.I
    )
    if lib_claim and not _has_manifest_span(symbols):
        violations.append("Library/manifest claim without a retrieved manifest.")

    if task_kind in {CHANGE_EXISTING, DEBUG}:
        section = _FILES_SECTION_RE.search(body)
        if section:
            for path, _start, _end in _cited_paths(section.group(0)):
                if is_non_code_path(path):
                    continue
                base = path.rsplit("/", 1)[-1]
                if path in allowed or base in allowed:
                    continue
                violations.append(f"Files Likely Touched includes unopened path: {path}")

    return CanvasVerification(ok=not violations, violations=violations)


def listing_dirs_from_context(context_data: dict[str, Any] | None) -> list[str]:
    """Analog/listing directories from retrieved context — not auto-read file paths."""
    dirs: list[str] = []
    data = context_data or {}
    for row in data.get("symbols") or []:
        path = str(row.get("file_path") or "").replace("\\", "/").rstrip("/")
        if not path:
            continue
        channels = row.get("match_channels") or []
        if "scaffold_listing" in channels:
            dirs.append(path)
            continue
        if "/" in path and (
            "read_file" in channels
            or row.get("kind") == "file_read"
            or "scaffold_seam" in channels
            or "scaffold_shared" in channels
        ):
            dirs.append(path.rsplit("/", 1)[0])
    return list(dict.fromkeys(dirs))


def _path_has_analog_channel(symbols: list[dict[str, Any]], path: str) -> bool:
    needle = path.replace("\\", "/")
    base = needle.rsplit("/", 1)[-1]
    for row in symbols or []:
        p = str(row.get("file_path") or "").replace("\\", "/")
        if p != needle and p.rsplit("/", 1)[-1] != base and not p.endswith("/" + needle):
            continue
        channels = set(row.get("match_channels") or [])
        if channels & _ANALOG_CHANNELS or row.get("kind") == "file_read":
            return True
    return False


def strip_canvas(draft: str, task: str, violations: list[str]) -> str:
    """Keep Task plus grounded Context plus Open Questions when verification still fails."""
    task_line = (task or "").strip() or "Complete the user's request using only retrieved evidence."
    ctx = ""
    match = _CONTEXT_SECTION_RE.search(draft or "")
    if match:
        ctx = match.group(0).strip() + "\n\n"
    q_items = "\n".join(f"- {v}" for v in violations[:8]) or "- Evidence was too thin to compose a full brief."
    return (
        f"## Task\n{task_line}\n\n"
        f"{ctx}"
        "## Open Questions\n"
        f"{q_items}\n"
    )


def should_persist_canvas_partial(*, cancelled: bool, verified_ok: bool) -> bool:
    """Cancelled or unverified canvas text must not be saved as the brief."""
    if cancelled:
        return False
    return bool(verified_ok)


def apply_canvas_edits(canvas: str, edits: list[dict[str, Any]]) -> str:
    text = canvas or ""
    for edit in edits or []:
        find = edit.get("find") or ""
        replace = edit.get("replace") or ""
        if not find:
            continue
        text = text.replace(find, replace, 1)
    return text
