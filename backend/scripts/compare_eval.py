#!/usr/bin/env python3
"""Compare evaluation results against baseline."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def compare_results(baseline_path: Path, current_path: Path, fail_on_regression: bool = False) -> None:
    """Compare current eval results against baseline.
    
    Args:
        baseline_path: Path to baseline results JSON
        current_path: Path to current results JSON
        fail_on_regression: Exit with error if metrics regressed
    """
    with open(baseline_path) as f:
        baseline = json.load(f)
    
    with open(current_path) as f:
        current = json.load(f)
    
    # Key metrics to track
    metrics = {
        "anchor_accuracy": "Anchor Accuracy",
        "mean_anchor_confidence": "Mean Anchor Confidence",
        "mean_recall_at_5": "Mean Recall@5",
        "mean_precision_at_1": "Mean Precision@1",
        "median_latency_ms": "Median Latency (ms)",
    }
    
    print("\n" + "="*70)
    print("EVALUATION COMPARISON")
    print("="*70)
    print(f"Baseline: {baseline_path}")
    print(f"Current:  {current_path}")
    print("="*70 + "\n")
    
    print(f"{'Metric':<30} {'Baseline':<12} {'Current':<12} {'Change':<12}")
    print("-"*70)
    
    regressions = []
    improvements = []
    
    for key, label in metrics.items():
        baseline_val = baseline.get(key, 0.0)
        current_val = current.get(key, 0.0)
        
        # For latency, lower is better
        if "latency" in key:
            delta = current_val - baseline_val
            pct_change = (delta / baseline_val * 100) if baseline_val else 0
            is_regression = delta > baseline_val * 0.05  # 5% slower
            is_improvement = delta < -baseline_val * 0.05
        else:
            delta = current_val - baseline_val
            pct_change = (delta / baseline_val * 100) if baseline_val else 0
            is_regression = delta < -0.05  # 5% drop
            is_improvement = delta > 0.05  # 5% improvement
        
        if is_regression:
            regressions.append((label, baseline_val, current_val, delta))
            status = "⚠️ REGRESSION"
        elif is_improvement:
            improvements.append((label, baseline_val, current_val, delta))
            status = "✓ IMPROVED"
        else:
            status = "→ unchanged"
        
        print(f"{label:<30} {baseline_val:<12.4f} {current_val:<12.4f} {delta:+.4f} ({pct_change:+.1f}%) {status}")
    
    print("-"*70 + "\n")
    
    if improvements:
        print("✓ IMPROVEMENTS:")
        for label, baseline_val, current_val, delta in improvements:
            print(f"  - {label}: {baseline_val:.4f} → {current_val:.4f} ({delta:+.4f})")
        print()
    
    if regressions:
        print("⚠️ REGRESSIONS:")
        for label, baseline_val, current_val, delta in regressions:
            print(f"  - {label}: {baseline_val:.4f} → {current_val:.4f} ({delta:+.4f})")
        print()
        
        if fail_on_regression:
            print("ERROR: Regressions detected. Failing CI.")
            sys.exit(1)
    else:
        print("✓ No regressions detected.\n")
    
    print("="*70 + "\n")


def main():
    parser = argparse.ArgumentParser(description="Compare evaluation results")
    parser.add_argument("--baseline", type=Path, required=True, help="Baseline results JSON")
    parser.add_argument("--current", type=Path, required=True, help="Current results JSON")
    parser.add_argument("--fail-on-regression", action="store_true", help="Exit with error if regression detected")
    args = parser.parse_args()
    
    compare_results(args.baseline, args.current, args.fail_on_regression)


if __name__ == "__main__":
    main()
