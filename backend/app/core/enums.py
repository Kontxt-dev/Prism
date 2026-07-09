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
    INDEXING_FAST = "indexing_fast"
    INDEXING = "indexing"               # legacy alias
    INDEXING_DEEP = "indexing_deep"     # legacy — bulk deep removed
    READY_FAST = "ready_fast"
    READY = "ready"                     # legacy alias
    FAILED = "failed"


def is_index_ready(status: str | None) -> bool:
    """True when structural index is usable for synthesis/retrieval."""
    return status in (IndexStatus.READY_FAST, IndexStatus.READY, "ready_fast", "ready")


def is_indexing_status(status: str | None) -> bool:
    """True while a scan is in progress (including legacy status values)."""
    if not status:
        return False
    return status in (
        IndexStatus.PENDING,
        IndexStatus.INDEXING_FAST,
        IndexStatus.INDEXING,
        IndexStatus.INDEXING_DEEP,
        "pending",
        "indexing_fast",
        "indexing",
        "indexing_deep",
    )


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


class OnboardingTaskType(StrEnum):
    FIX = "fix"
    FEATURE = "feature"
    IMPROVE = "improve"
    GREENFIELD = "greenfield"


class IntentDomain(StrEnum):
    CODE = "code"
    WRITING = "writing"
    RESEARCH = "research"
    ANALYSIS = "analysis"


class ExistingCodeContext(StrEnum):
    CURSOR = "cursor"
    ELSEWHERE = "elsewhere"
    NONE = "none"


class CarefulnessLevel(StrEnum):
    MINIMAL = "minimal"
    NORMAL = "normal"
    REFACTOR_OK = "refactor_ok"


class ProjectConnectionChoice(StrEnum):
    SKIP = "skip"
    BRIDGE = "bridge"
    MANUAL = "manual"


class PreferenceChangeSource(StrEnum):
    MANUAL = "manual"
    ONBOARDING = "onboarding"
    LEARNING = "learning"
    PRESET = "preset"
    RESET_LEARNED = "reset_learned"
    RESET_DEFAULTS = "reset_defaults"
    PROJECT_OVERRIDE = "project_override"
    ONBOARDING_SKIP = "onboarding_skip"


class PreferencePresetId(StrEnum):
    MINIMAL_FIX = "minimal-fix"
    FEATURE_WORK = "feature-work"
    GREENFIELD_BUILD = "greenfield-build"


class ConnectionStatus(StrEnum):
    DISCONNECTED = "disconnected"
    PENDING = "pending"
    CONNECTED = "connected"
    ERROR = "error"


class ConnectorCategory(StrEnum):
    AI_ASSISTANT = "ai_assistant"
    DEV_TOOL = "dev_tool"
    OBSERVABILITY = "observability"


class ConnectorAvailability(StrEnum):
    AVAILABLE = "available"
    COMING_SOON = "coming_soon"
