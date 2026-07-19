from app.intelligence.hashing import normalize_newlines, sha256_hex
from app.intelligence.repository import IntelligenceRepository
from app.intelligence.store import IntelligenceStore


def test_normalized_hash_matches_windows_and_unix_line_endings():
    unix = b"def hello():\n    return True\n"
    windows = b"def hello():\r\n    return True\r\n"

    assert sha256_hex(normalize_newlines(unix)) == sha256_hex(normalize_newlines(windows))


def test_content_addressable_caches_round_trip(tmp_path):
    repository = IntelligenceRepository(IntelligenceStore(tmp_path / "intelligence.db"))
    vector = [0.1, 0.2, 0.3]

    repository.set_embedding_cache([("embed-hash", "test-model", vector)])
    repository.set_summary_cache([("summary-hash", "A stable summary")])

    assert repository.get_embedding_cache(
        ["embed-hash"], model="test-model"
    ) == {"embed-hash": vector}
    assert repository.get_embedding_cache(["embed-hash"], model="other-model") == {}
    assert repository.get_summary_cache(["summary-hash"]) == {
        "summary-hash": "A stable summary"
    }


def test_content_addressable_cache_limits_are_enforced(tmp_path, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "embedding_cache_max_entries", 1)
    monkeypatch.setattr(settings, "summary_cache_max_entries", 1)
    repository = IntelligenceRepository(IntelligenceStore(tmp_path / "intelligence.db"))

    repository.set_embedding_cache(
        [
            ("embed-a", "model", [0.1]),
            ("embed-b", "model", [0.2]),
        ]
    )
    repository.set_summary_cache(
        [
            ("summary-a", "First"),
            ("summary-b", "Second"),
        ]
    )

    assert len(repository.get_embedding_cache(["embed-a", "embed-b"], model="model")) == 1
    assert len(repository.get_summary_cache(["summary-a", "summary-b"])) == 1
