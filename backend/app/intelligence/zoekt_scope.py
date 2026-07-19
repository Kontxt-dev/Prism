"""Project-scoped Zoekt repository naming helpers."""

from __future__ import annotations


def zoekt_repo_name(project_id: str) -> str:
    """Canonical Zoekt repo name for a Prism project index."""
    return f"prism-{project_id}"


def zoekt_repo_filter(project_id: str) -> str:
    """Zoekt query clause that restricts matches to one project's index."""
    return f"repo:^{zoekt_repo_name(project_id)}$"
