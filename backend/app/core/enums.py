from enum import StrEnum


class OutputStyle(StrEnum):
    CONCISE = "concise"
    BALANCED = "balanced"
    DETAILED = "detailed"
    STEP_BY_STEP = "step-by-step"


class ExpertiseLevel(StrEnum):
    BEGINNER = "beginner"
    INTERMEDIATE = "intermediate"
    SENIOR = "senior"


class ScopeMode(StrEnum):
    COMPANION = "companion"
    INDEXED = "indexed"
    GREENFIELD = "greenfield"


class ApprovalMode(StrEnum):
    AUTO = "auto"
    STEP = "step"
    FULL = "full"


class ProjectSource(StrEnum):
    MANUAL = "manual"
    BRIDGE = "bridge"


class IndexStatus(StrEnum):
    PENDING = "pending"
    INDEXING = "indexing"
    READY = "ready"
    FAILED = "failed"


class TaskStatus(StrEnum):
    CREATED = "created"
    PARSING = "parsing"
    CLARIFYING = "clarifying"
    SCOPING = "scoping"
    PLANNING = "planning"
    OPTIMIZING = "optimizing"
    AWAITING_APPROVAL = "awaiting_approval"
    EXECUTING = "executing"
    COMPLETED = "completed"
    FAILED = "failed"


class RunStatus(StrEnum):
    PENDING = "pending"
    AWAITING_APPROVAL = "awaiting_approval"
    APPROVED = "approved"
    EXECUTING = "executing"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class NodeType(StrEnum):
    INSPECT = "inspect"
    IMPLEMENT = "implement"
    VERIFY = "verify"


class NodeStatus(StrEnum):
    PENDING = "pending"
    AWAITING_APPROVAL = "awaiting_approval"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"


class RefactorLevel(StrEnum):
    NONE = "none"
    LIGHT = "light"
    FULL = "full"


class OutputFormat(StrEnum):
    CURSOR_SCOPED = "cursor_scoped"
    FULL_EXECUTION = "full_execution"


class BridgeEventType(StrEnum):
    WORKSPACE_OPENED = "workspace_opened"
    FILE_CHANGED = "file_changed"
    FILE_OPENED = "file_opened"
    GIT_COMMIT = "git_commit"
    PROMPT_FEEDBACK = "prompt_feedback"
    SELECTION_SHARED = "selection_shared"
