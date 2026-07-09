"""Unit tests for host ↔ container path mapping."""
from __future__ import annotations

from app.services.path_mapper import PathMapper


def test_to_container_maps_host_prefix():
    mapper = PathMapper("/Users/alice/projects/app", "/workspace")
    assert mapper.to_container("/Users/alice/projects/app") == "/workspace"
    assert mapper.to_container("/Users/alice/projects/app/src/main.py") == "/workspace/src/main.py"


def test_to_host_inverts_mapping():
    mapper = PathMapper("/Users/alice/projects/app", "/workspace")
    assert mapper.to_host("/workspace/src/main.py") == "/Users/alice/projects/app/src/main.py"


def test_is_under_mount():
    mapper = PathMapper("/Users/alice/projects", "/workspace")
    assert mapper.is_under_mount("/Users/alice/projects/myapp") is True
    assert mapper.is_under_mount("/tmp/other") is False


def test_needs_remote_index_when_container_path_unreadable(tmp_path):
    mapper = PathMapper(str(tmp_path / "host"), "/workspace")
    assert mapper.needs_remote_index(str(tmp_path / "host" / "proj"), "/workspace") is True


def test_to_relative_strips_host_root():
    mapper = PathMapper("/Users/alice/projects/app", "/workspace")
    rel = mapper.to_relative(
        "/Users/alice/projects/app",
        "/Users/alice/projects/app/src/main.py",
    )
    assert rel == "src/main.py"


def test_cross_device_windows_path_passthrough():
    """Bridge on Windows + backend in Docker: host path stays as-is for remote index."""
    mapper = PathMapper("/workspace", "/workspace")
    host = "C:/Users/dev/stardust"
    assert mapper.to_container(host) == host
    assert mapper.needs_remote_index(host, host) is True
