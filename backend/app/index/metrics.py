"""Metrics instrumentation for indexing queues.

Provides observable metrics for queue health monitoring:
- Queue lag (XPENDING count)
- Pending SET size (SCARD)  
- Batch latency (enqueue to completion time)
- DLQ depth (XLEN on dead letter queue)
"""
from __future__ import annotations

import time
from typing import Any
from uuid import UUID

from app.core.logging import get_logger
from app.infrastructure.redis_client import get_redis

logger = get_logger(__name__)

# Metric names follow Prometheus naming conventions
METRIC_QUEUE_LAG = "prism_structural_queue_lag_total"
METRIC_PENDING_SET_SIZE = "prism_structural_pending_set_size"
METRIC_DLQ_DEPTH = "prism_structural_dlq_depth_total"
METRIC_BATCH_LATENCY = "prism_structural_batch_latency_seconds"
METRIC_BATCH_PROCESSED = "prism_structural_batches_processed_total"
METRIC_BATCH_FAILED = "prism_structural_batches_failed_total"


def emit_metric(metric_name: str, value: float | int, labels: dict[str, Any] | None = None) -> None:
    """Emit a metric as structured log that can be scraped by Prometheus.
    
    Args:
        metric_name: Metric name (Prometheus format)
        value: Metric value
        labels: Optional labels dict
    """
    log_data = {
        "metric": metric_name,
        "value": value,
    }
    if labels:
        log_data.update(labels)
    
    logger.info("metrics.emit", **log_data)


async def measure_queue_lag(queue_name: str, group_name: str) -> int:
    """Measure queue lag as total pending messages across all consumers.
    
    Returns:
        Total pending message count
    """
    try:
        redis = get_redis()
        # XPENDING returns summary: [count, min_id, max_id, consumers]
        pending = await redis.xpending(queue_name, group_name)
        if not pending or len(pending) == 0:
            count = 0
        else:
            # First element is the total pending count
            count = int(pending[0]) if pending[0] is not None else 0
        
        emit_metric(
            METRIC_QUEUE_LAG,
            count,
            labels={"queue": queue_name, "group": group_name},
        )
        return count
    except Exception as exc:
        logger.warning("metrics.queue_lag_failed", queue=queue_name, error=str(exc))
        return 0


async def measure_pending_set_size(project_id: UUID, index_generation: int, pending_set_key: str) -> int:
    """Measure pending SET size for a project's index generation.
    
    Args:
        project_id: Project UUID
        index_generation: Index generation number
        pending_set_key: Redis key for the pending SET
        
    Returns:
        Pending SET cardinality
    """
    try:
        redis = get_redis()
        size = await redis.scard(pending_set_key)
        
        emit_metric(
            METRIC_PENDING_SET_SIZE,
            size,
            labels={
                "project_id": str(project_id),
                "index_generation": index_generation,
            },
        )
        return size
    except Exception as exc:
        logger.warning(
            "metrics.pending_set_size_failed",
            project_id=str(project_id),
            error=str(exc),
        )
        return 0


async def measure_dlq_depth(dlq_name: str) -> int:
    """Measure dead letter queue depth.
    
    Returns:
        Number of messages in DLQ
    """
    try:
        redis = get_redis()
        depth = await redis.xlen(dlq_name)
        
        emit_metric(
            METRIC_DLQ_DEPTH,
            depth,
            labels={"dlq": dlq_name},
        )
        return depth
    except Exception as exc:
        logger.warning("metrics.dlq_depth_failed", dlq=dlq_name, error=str(exc))
        return 0


class BatchLatencyTracker:
    """Track batch processing latency from enqueue to completion."""
    
    def __init__(self, project_id: UUID, batch_seq: int):
        self.project_id = project_id
        self.batch_seq = batch_seq
        self.start_time = time.time()
    
    def complete(self, success: bool = True) -> None:
        """Mark batch as completed and emit latency metric.
        
        Args:
            success: Whether batch processed successfully
        """
        elapsed = time.time() - self.start_time
        
        emit_metric(
            METRIC_BATCH_LATENCY,
            elapsed,
            labels={
                "project_id": str(self.project_id),
                "batch_seq": self.batch_seq,
                "success": success,
            },
        )
        
        if success:
            emit_metric(
                METRIC_BATCH_PROCESSED,
                1,
                labels={
                    "project_id": str(self.project_id),
                    "batch_seq": self.batch_seq,
                },
            )
        else:
            emit_metric(
                METRIC_BATCH_FAILED,
                1,
                labels={
                    "project_id": str(self.project_id),
                    "batch_seq": self.batch_seq,
                },
            )


async def collect_all_metrics() -> dict[str, Any]:
    """Collect all indexing queue metrics for health endpoint.
    
    Returns:
        Dict with all current metric values
    """
    from app.index.structural_queue import STRUCTURAL_QUEUE, STRUCTURAL_DLQ, STRUCTURAL_GROUP
    
    metrics = {}
    
    # Collect queue metrics
    try:
        queue_lag = await measure_queue_lag(STRUCTURAL_QUEUE, STRUCTURAL_GROUP)
        metrics["queue_lag"] = queue_lag
    except Exception as exc:
        logger.warning("metrics.collect_queue_lag_failed", error=str(exc))
        metrics["queue_lag"] = None
    
    # Collect DLQ metrics
    try:
        dlq_depth = await measure_dlq_depth(STRUCTURAL_DLQ)
        metrics["dlq_depth"] = dlq_depth
    except Exception as exc:
        logger.warning("metrics.collect_dlq_depth_failed", error=str(exc))
        metrics["dlq_depth"] = None
    
    # Collect queue length
    try:
        redis = get_redis()
        queue_len = await redis.xlen(STRUCTURAL_QUEUE)
        metrics["queue_length"] = queue_len
    except Exception as exc:
        logger.warning("metrics.collect_queue_length_failed", error=str(exc))
        metrics["queue_length"] = None
    
    return metrics
