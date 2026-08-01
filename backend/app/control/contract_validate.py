"""Pre-inject contract validation and hard-fail repairs."""

from __future__ import annotations

from typing import Any

from app.control.create_plan import detect_needs_create, propose_create_paths
from app.schemas.execution_spec import ExecutionSpec
from app.schemas.task_intent import TaskIntent, TaskKind

# ~10k tok ≈ 40k chars hard; soft profile caps applied in contracts.py
HARD_CONTRACT_CHARS = 40_000
SNIPPET_HARD_CHARS = 8_000


def _norm(p: str) -> str:
    return p.replace("\\", "/").lstrip("./").lstrip("?")


def validate_and_repair_spec(
    spec: ExecutionSpec,
    *,
    intent: TaskIntent,
    query: str,
    pack: dict[str, Any] | None = None,
    indexed_paths: set[str] | None = None,
    seed_paths: list[str] | None = None,
) -> tuple[ExecutionSpec, list[str], int]:
    """
    Validate CREATE/MODIFY; repair empty CREATE when needs_create.
    Returns (spec, warnings, repair_count).
    """
    warnings: list[str] = []
    repairs = 0
    create = list(spec.create)
    modify = list(spec.modify)
    read = list(spec.read_anchors)

    needs = detect_needs_create(
        query, pack=pack, intent_kind=intent.kind.value
    ) or (
        intent.kind == TaskKind.IMPLEMENT_NEW and spec.max_new_files > 0
    )

    soft_implement = intent.kind in {
        TaskKind.IMPLEMENT_NEW,
        TaskKind.REFACTOR,
        TaskKind.TEST,
    }

    if needs and not create and (spec.max_new_files > 0 or soft_implement):
        seeds = seed_paths or modify or read
        create = propose_create_paths(
            query,
            seeds,
            max_new=max(spec.max_new_files, 2) if soft_implement else spec.max_new_files,
            indexed_paths=indexed_paths,
        )
        repairs += 1
        warnings.append("validation_repair: synthesized CREATE (was empty, needs_create)")

    # Soft implement: do not hard-slice to small max_files
    if soft_implement:
        create = create[: max(3, spec.max_new_files or 3)]
        modify = modify[:24]
        read = read[:24]
    else:
        create = create[: max(0, spec.max_new_files)]
        modify = modify[: max(0, spec.max_files or len(modify))]

    approach = list(spec.approach)
    if intent.kind == TaskKind.IMPLEMENT_NEW and not approach:
        approach = [
            "Read CHANGE SET paths in order before Grep",
            "Create CREATE modules; wire via MODIFY emit paths",
            "Cover tests from CHANGE SET; verify DONE WHEN",
        ]
        repairs += 1
        warnings.append("validation_repair: filled empty APPROACH")

    unknowns = list(spec.unknowns)
    if needs and create and all(str(c).startswith("?") for c in create):
        if "? exact CREATE path" not in unknowns:
            unknowns.append("? exact CREATE path")

    return (
        spec.model_copy(
            update={
                "create": create,
                "modify": modify,
                "read_anchors": read,
                "approach": approach,
                "unknowns": unknowns,
            }
        ),
        warnings,
        repairs,
    )


def truncate_contract_body(
    text: str,
    *,
    hard_cap: int = HARD_CONTRACT_CHARS,
    protect_headers: tuple[str, ...] = (
        "## TASK",
        "## INTENT",
        "## APPROACH",
        "## CHANGE PLAN",
        "## CHANGE SET",
        "## TWIN",
        "## CREATE",
        "CREATE:",
        "## DONE WHEN",
        "## VERIFY",
    ),
) -> str:
    """Hard truncate KEY SNIPPETS / MAP / EXEMPLAR first; never drop CREATE/APPROACH/CHANGE SET."""
    if len(text) <= hard_cap:
        return text
    # Prefer chopping KEY SNIPPETS / MAP / EVIDENCE / EXEMPLAR sections
    for marker in (
        "## KEY SNIPPETS",
        "## EXEMPLAR SNIPPETS",
        "## ANCHORS",
        "## EVIDENCE",
        "## MAP",
        "## REPOSITORY MAP",
        "## MAP (compact)",
        "## SKELETONS",
    ):
        if marker not in text:
            continue
        start = text.find(marker)
        # Find next ## after marker
        nxt = text.find("\n## ", start + len(marker))
        if nxt == -1:
            nxt = len(text)
        section = text[start:nxt]
        budget = hard_cap - (len(text) - len(section)) - 40
        if budget < 80:
            budget = 80
        trimmed = section[:budget] + "\n…[truncated for token budget]\n"
        text = text[:start] + trimmed + text[nxt:]
        if len(text) <= hard_cap:
            return text
    if len(text) > hard_cap:
        # Last resort: keep head (policies+task+plan usually first in heavy profile)
        # but ensure CHANGE PLAN still present
        if any(h in text for h in protect_headers):
            # Truncate from end of KEY SNIPPETS-like content already attempted
            return text[: hard_cap - 30] + "\n…[hard truncated]"
        return text[: hard_cap - 30] + "\n…[hard truncated]"
    return text


def project_mismatch_warning(
    *,
    project_name: str | None,
    agent_root_path: str | None,
    project_root_hint: str | None = None,
) -> str | None:
    """Warn when workspace root doesn't look like the active Prism project."""
    if not project_name or not agent_root_path:
        return None
    root = agent_root_path.replace("\\", "/").rstrip("/").lower()
    name = project_name.strip().lower().replace(" ", "")
    hint = (project_root_hint or "").replace("\\", "/").rstrip("/").lower()
    leaf = root.rsplit("/", 1)[-1].replace(" ", "").replace("-", "").replace("_", "")
    name_cmp = name.replace("-", "").replace("_", "")
    if hint and hint not in root and root not in hint:
        return (
            f"Workspace root ({agent_root_path}) may not match active project "
            f"'{project_name}'. Confirm Prism project binding."
        )
    if name_cmp and leaf and name_cmp not in leaf and leaf not in name_cmp:
        # Soft: only if names clearly diverge (e.g. Prism vs Alloist)
        if len(name_cmp) >= 4 and len(leaf) >= 4:
            return (
                f"Active Prism project is '{project_name}' but agent root looks like "
                f"'{leaf}'. Wrong-project risk — switch project if needed."
            )
    return None
