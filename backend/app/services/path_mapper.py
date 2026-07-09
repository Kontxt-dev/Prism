"""PathMapper — translate between host (Bridge) paths and container paths.

The Bridge runs on the user's Mac and sends paths like:
    /Users/alice/projects/myapp

The backend (in Docker) mounts that directory as:
    /workspace  (or WORKSPACE_CONTAINER_PATH)

So host_path=/Users/alice/projects/myapp → container_path=/workspace

For multi-project support we anchor on the longest matching prefix.
"""
from __future__ import annotations

import os
from pathlib import Path, PurePosixPath

from app.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)


class PathMapper:
    """Stateless helper — use the module-level singleton `path_mapper`."""

    def __init__(self, host_root: str, container_root: str) -> None:
        self._host = host_root.rstrip("/")
        self._container = container_root.rstrip("/")

    @property
    def host_root(self) -> str:
        return self._host

    @property
    def container_root(self) -> str:
        return self._container

    def is_configured(self) -> bool:
        return bool(self._host and self._container)

    def to_container(self, host_path: str) -> str:
        """Convert a host path to the equivalent container path."""
        if not self.is_configured():
            return host_path
        host_path = host_path.rstrip("/")
        if host_path == self._host:
            return self._container
        if host_path.startswith(self._host + "/"):
            rel = host_path[len(self._host) + 1:]
            return self._container + "/" + rel
        # Cross-device / different OS path — return as-is (remote indexing via Bridge).
        log_fn = logger.debug if _is_cross_device_path(host_path, self._host) else logger.warning
        log_fn("path_mapper.out_of_mount", host_path=host_path, host_root=self._host)
        return host_path

    def to_host(self, container_path: str) -> str:
        """Convert a container path back to the host path."""
        if not self.is_configured():
            return container_path
        container_path = container_path.rstrip("/")
        if container_path == self._container:
            return self._host
        if container_path.startswith(self._container + "/"):
            rel = container_path[len(self._container) + 1:]
            return self._host + "/" + rel
        logger.warning("path_mapper.out_of_container", container_path=container_path, container_root=self._container)
        return container_path

    def project_container_root(self, host_project_root: str) -> str:
        """Return the container path for a project's root directory."""
        return self.to_container(host_project_root)

    def is_under_mount(self, host_path: str) -> bool:
        """True when host_path is inside the configured workspace mount."""
        if not self.is_configured():
            return True
        host_path = host_path.rstrip("/\\")
        host_root = self._host.rstrip("/\\")
        if host_path == host_root:
            return True
        sep = "/" if "/" in host_root else os.sep
        return host_path.startswith(host_root + sep)

    def is_local_accessible(self, root_path: str) -> bool:
        """True when the backend can read files at root_path on this machine."""
        try:
            return os.path.isdir(root_path)
        except OSError:
            return False

    def to_relative(self, workspace_root: str, file_path: str) -> str:
        """Normalize file_path to be relative to workspace_root (host or container)."""
        if not file_path:
            return ""
        normalized = file_path.replace("\\", "/").lstrip("/")
        candidates = [workspace_root, self._host, self._container]
        for root in candidates:
            if not root:
                continue
            root_slash = root.replace("\\", "/").rstrip("/")
            path_slash = file_path.replace("\\", "/")
            if path_slash == root_slash:
                return ""
            prefix = root_slash + "/"
            if path_slash.startswith(prefix):
                return path_slash[len(prefix):].lstrip("/")
        if not file_path.startswith(("/", "\\")):
            return normalized
        return normalized

    def needs_remote_index(self, host_root: str, container_root: str) -> bool:
        """True when indexing must be performed by the Bridge (cross-device)."""
        if not self.is_under_mount(host_root):
            return True
        return not self.is_local_accessible(container_root)


def _is_cross_device_path(host_path: str, configured_host_root: str) -> bool:
    """True when paths look like different machines/OS roots (expected for remote Bridge)."""
    hp = host_path.replace("\\", "/")
    root = configured_host_root.replace("\\", "/")
    windows_path = len(hp) >= 2 and hp[1] == ":"
    unix_root = root.startswith("/") and not (len(root) >= 2 and root[1] == ":")
    if windows_path and unix_root:
        return True
    unix_path = hp.startswith("/") and not windows_path
    windows_root = len(root) >= 2 and root[1] == ":"
    return unix_path and windows_root


def _build_default_mapper() -> PathMapper:
    host = settings.workspace_host_path or ""
    container = settings.workspace_container_path or "/workspace"
    if not host:
        # Running outside Docker (local dev) — paths are same
        host = container
    return PathMapper(host_root=host, container_root=container)


path_mapper: PathMapper = _build_default_mapper()
