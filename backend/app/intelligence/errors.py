"""Intelligence-layer domain errors."""


class BatchSequenceGapError(ValueError):
    """Raised when an ingest batch would skip a contiguous sequence number."""

    def __init__(self, *, project_id: str, source_stream: str, expected: int, got: int) -> None:
        self.project_id = project_id
        self.source_stream = source_stream
        self.expected = expected
        self.got = got
        super().__init__(
            f"Batch sequence gap for project={project_id} stream={source_stream}: "
            f"expected {expected}, got {got}"
        )
