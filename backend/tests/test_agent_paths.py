from pathlib import Path

from app.core.paths import (
    normalize_agent_host_path,
    normalize_windows_path,
    repair_docker_corrupted_windows_path,
)


def test_preserves_windows_path():
    raw = r"C:\Users\Abhijeet Ayush\Desktop\stardust"
    assert normalize_agent_host_path(raw) == raw


def test_preserves_windows_path_with_forward_slashes():
    raw = "C:/Users/Dev/project"
    assert normalize_agent_host_path(raw) == r"C:\Users\Dev\project"


def test_repairs_docker_corrupted_windows_path():
    corrupted = r"/app/C:\Users\Abhijeet Ayush\Desktop\stardust"
    assert repair_docker_corrupted_windows_path(corrupted) == r"C:\Users\Abhijeet Ayush\Desktop\stardust"
    assert normalize_agent_host_path(corrupted) == r"C:\Users\Abhijeet Ayush\Desktop\stardust"


def test_resolves_unix_paths(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    assert normalize_agent_host_path(str(repo)) == str(repo.resolve())


def test_normalize_windows_path_drive():
    assert normalize_windows_path("D:/code/app") == r"D:\code\app"
