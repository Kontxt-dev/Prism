"""Baseline comparison for offline eval regression detection."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.intelligence.eval.runner import EvalReport


@dataclass
class MetricDelta:
    name: str
    baseline: float
    current: float
    delta: float
    regressing: bool


@dataclass
class CompareResult:
    ok: bool
    regressions: list[MetricDelta] = field(default_factory=list)
    improvements: list[MetricDelta] = field(default_factory=list)
    unchanged: list[MetricDelta] = field(default_factory=list)

    def summary(self) -> str:
        lines = [
            f"compare ok={self.ok} regressions={len(self.regressions)} "
            f"improvements={len(self.improvements)}"
        ]
        for item in self.regressions:
            lines.append(
                f"  REGRESS {item.name}: {item.baseline:.4f} → {item.current:.4f} ({item.delta:+.4f})"
            )
        for item in self.improvements:
            lines.append(
                f"  IMPROVE {item.name}: {item.baseline:.4f} → {item.current:.4f} ({item.delta:+.4f})"
            )
        return "\n".join(lines)


_CORE_METRICS = (
    "avg_symbol_precision",
    "avg_symbol_recall",
    "avg_symbol_mrr",
    "avg_file_recall",
    "class_accuracy",
)


def load_baseline(path: Path | str) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def save_baseline(path: Path | str, report: EvalReport | dict[str, Any]) -> None:
    payload = report.to_dict() if isinstance(report, EvalReport) else report
    slim = {
        "suite_name": payload.get("suite_name"),
        "suite_version": payload.get("suite_version"),
        "mode": payload.get("mode"),
        "case_count": payload.get("case_count"),
        "avg_symbol_precision": payload.get("avg_symbol_precision"),
        "avg_symbol_recall": payload.get("avg_symbol_recall"),
        "avg_symbol_mrr": payload.get("avg_symbol_mrr"),
        "avg_file_recall": payload.get("avg_file_recall"),
        "class_accuracy": payload.get("class_accuracy"),
        "by_class": payload.get("by_class") or {},
    }
    Path(path).write_text(json.dumps(slim, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def compare_reports(
    baseline: EvalReport | dict[str, Any],
    current: EvalReport | dict[str, Any],
    *,
    abs_tolerance: float = 0.02,
    relative_floor: dict[str, float] | None = None,
) -> CompareResult:
    """
    Fail when any core metric drops by more than abs_tolerance below baseline,
    or falls under an optional absolute floor.
    """
    base = baseline.to_dict() if isinstance(baseline, EvalReport) else baseline
    cur = current.to_dict() if isinstance(current, EvalReport) else current
    floors = relative_floor or {}

    regressions: list[MetricDelta] = []
    improvements: list[MetricDelta] = []
    unchanged: list[MetricDelta] = []

    for name in _CORE_METRICS:
        b = float(base.get(name) or 0.0)
        c = float(cur.get(name) or 0.0)
        delta = c - b
        floor = floors.get(name)
        below_floor = floor is not None and c < floor
        regressing = (delta < -abs_tolerance) or below_floor
        item = MetricDelta(name=name, baseline=b, current=c, delta=delta, regressing=regressing)
        if regressing:
            regressions.append(item)
        elif delta > abs_tolerance:
            improvements.append(item)
        else:
            unchanged.append(item)

    base_classes = base.get("by_class") or {}
    cur_classes = cur.get("by_class") or {}
    for qc, base_stats in base_classes.items():
        cur_stats = cur_classes.get(qc) or {}
        b = float(base_stats.get("file_recall") or 0.0)
        c = float(cur_stats.get("file_recall") or 0.0)
        delta = c - b
        name = f"by_class.{qc}.file_recall"
        regressing = delta < -abs_tolerance
        item = MetricDelta(name=name, baseline=b, current=c, delta=delta, regressing=regressing)
        if regressing:
            regressions.append(item)
        elif delta > abs_tolerance:
            improvements.append(item)
        else:
            unchanged.append(item)

    return CompareResult(
        ok=not regressions,
        regressions=regressions,
        improvements=improvements,
        unchanged=unchanged,
    )
