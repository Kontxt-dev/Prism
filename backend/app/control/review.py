"""Post-hoc overbuild / Ponytail-style diff review."""

from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass
class DiffReviewResult:
    delete_candidates: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    summary: str = ""
    overbuild_score: float = 0.0


_ABSTRACTION = re.compile(
    r"\b(Base[A-Z]\w+|Abstract\w+|Factory|Manager|Helper|Util(s)?|Wrapper)\b"
)
_NEW_FILE = re.compile(r"^\+\+\+ b/(.+)$", re.M)
_ADDED_LINES = re.compile(r"^\+(?!\+\+)", re.M)


def review_diff(diff_text: str, *, max_files_hint: int = 4) -> DiffReviewResult:
    """
    Heuristic overbuild reviewer: flag new abstraction layers, excess new files,
    and large +line counts for delete/simplify candidates.
    """
    text = diff_text or ""
    new_files = _NEW_FILE.findall(text)
    added = len(_ADDED_LINES.findall(text))
    delete_candidates: list[str] = []
    warnings: list[str] = []

    for path in new_files:
        if path.startswith("/dev/null"):
            continue
        base = path.rsplit("/", 1)[-1]
        if _ABSTRACTION.search(base) or _ABSTRACTION.search(path):
            delete_candidates.append(path)
            warnings.append(f"New abstraction-looking file: {path}")
        elif any(x in path.lower() for x in ("util", "helper", "wrapper", "manager", "factory")):
            delete_candidates.append(path)
            warnings.append(f"Possible unnecessary indirection: {path}")

    if len(new_files) > max_files_hint:
        warnings.append(
            f"New file count {len(new_files)} exceeds hint {max_files_hint} — prefer fold into existing"
        )
        for path in new_files[max_files_hint:]:
            if path not in delete_candidates:
                delete_candidates.append(path)

    score = 0.0
    if added > 200:
        score += 0.4
        warnings.append(f"Large addition ({added} +lines) — check Ponytail ladder")
    if len(new_files) > 2:
        score += 0.3
    if delete_candidates:
        score += 0.2
    score = min(1.0, score)

    summary = (
        f"review: +lines={added} new_files={len(new_files)} "
        f"delete_candidates={len(delete_candidates)} overbuild={score:.2f}"
    )
    return DiffReviewResult(
        delete_candidates=delete_candidates,
        warnings=warnings,
        summary=summary,
        overbuild_score=score,
    )
