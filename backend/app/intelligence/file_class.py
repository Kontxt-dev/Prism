"""Classify source files as production / test / vendor / generated."""

from __future__ import annotations

import re

from app.intelligence.test_paths import is_test_file

_VENDOR_RE = re.compile(
    r"(^|/)("
    r"node_modules|vendor|third[_-]?party|external|"
    r"\.venv|venv|site-packages|dist-packages|"
    r"bower_components|jspm_packages"
    r")(/|$)",
    re.IGNORECASE,
)

_GENERATED_PATH_RE = re.compile(
    r"(^|/)("
    r"generated|gen|__generated__|_generated|"
    r"\.pb\.go|\.pb\.cc|\.pb\.h|"
    r"autogen|auto[_-]?generated"
    r")(/|$)",
    re.IGNORECASE,
)

_GENERATED_NAME_RE = re.compile(
    r"("
    r"\.generated\.|"
    r"_generated\."
    r"|_pb2\.py$"
    r"|\.g\.dart$"
    r"|_grpc\.py$"
    r")",
    re.IGNORECASE,
)


def classify_file(path: str) -> str:
    """Return file_class: production | test | vendor | generated."""
    normalized = path.replace("\\", "/")
    if _VENDOR_RE.search(normalized):
        return "vendor"
    if _GENERATED_PATH_RE.search(normalized) or _GENERATED_NAME_RE.search(normalized):
        return "generated"
    if is_test_file(normalized):
        return "test"
    return "production"
