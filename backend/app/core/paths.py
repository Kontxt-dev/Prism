from __future__ import annotations

import re
from pathlib import Path

# Docker/Linux cwd prefix accidentally applied to Windows paths via Path.resolve().
_DOCKER_WINDOWS_PATH = re.compile(r"^/[^/\\]+/([A-Za-z]:[\\/].*)$")


def is_windows_absolute_path(path: str) -> bool:
    if len(path) >= 2 and path[1] == ":" and path[0].isalpha():
        return True
    return path.startswith("\\\\") or path.startswith("//")


def repair_docker_corrupted_windows_path(path: str) -> str:
    match = _DOCKER_WINDOWS_PATH.match(path)
    if match is None:
        return path
    return match.group(1)


def normalize_windows_path(path: str) -> str:
    if len(path) >= 2 and path[1] == ":":
        return path[:2] + path[2:].replace("/", "\\")
    return path.replace("/", "\\")


def normalize_agent_host_path(path: str) -> str:
    """Store/send agent paths without Linux Path.resolve() mangling Windows paths."""
    cleaned = path.strip()
    if not cleaned:
        return cleaned

    cleaned = repair_docker_corrupted_windows_path(cleaned)
    if is_windows_absolute_path(cleaned):
        return normalize_windows_path(cleaned)

    return str(Path(cleaned).resolve())
