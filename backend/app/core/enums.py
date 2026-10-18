from enum import StrEnum


class IndexStatus(StrEnum):
    PENDING = "pending"
    INDEXING_STRUCTURAL = "indexing_structural"
    READY_STRUCTURAL = "ready_structural"
    INDEXING_SEMANTIC = "indexing_semantic"
    READY_SEMANTIC = "ready_semantic"
    FAILED = "failed"
    CANCELLED = "cancelled"


class RecordStatus(StrEnum):
    ACTIVE = "active"
    TOMBSTONED = "tombstoned"


class SymbolKind(StrEnum):
    FUNCTION = "function"
    CLASS = "class"
    METHOD = "method"
    INTERFACE = "interface"
    VARIABLE = "variable"
    CONSTANT = "constant"
    MODULE = "module"


class EdgeType(StrEnum):
    IMPORTS = "imports"
    CALLS = "calls"
    USES = "uses"
    CONTAINS = "contains"
    INHERITS = "inherits"
    METHOD = "method"
    TESTS = "tests"
    ROUTE_HANDLES = "route_handles"
    EXTENDS = "extends"
    IMPLEMENTS = "implements"
    EXPORTS = "exports"


class EdgeConfidence(StrEnum):
    EXTRACTED = "extracted"
    INFERRED = "inferred"
    AMBIGUOUS = "ambiguous"


class ProjectSource(StrEnum):
    MANUAL = "manual"
    AGENT = "agent"
    GITHUB = "github"


class ProjectMode(StrEnum):
    GITHUB_ONLY = "github_only"
    AGENT_ONLY = "agent_only"
    HYBRID = "hybrid"


class FileStream(StrEnum):
    REMOTE = "remote"
    LOCAL = "local"


class WorkEntityType(StrEnum):
    WORK_ITEM = "work_item"
    EPIC = "epic"
    DOCUMENT = "document"
    COMMENT = "comment"
    REQUIREMENT = "requirement"
    DECISION = "decision"
    CONSTRAINT = "constraint"
    MILESTONE = "milestone"
    PERSON = "person"
    LOG = "log"
    ALERT = "alert"


class WorkRelationType(StrEnum):
    PARENT_OF = "parent_of"
    BLOCKS = "blocks"
    BLOCKED_BY = "blocked_by"
    RELATES_TO = "relates_to"
    SPECIFIED_IN = "specified_in"
    DECIDED_IN = "decided_in"
    COMMENT_ON = "comment_on"
    LOGS_TO = "logs_to"
    MONITORED_BY = "monitored_by"


class ContextRelationType(StrEnum):
    IMPLEMENTS = "implements"
    MENTIONS = "mentions"
    TARGETS_MODULE = "targets_module"
    TESTED_BY = "tested_by"
    HISTORICALLY_CHANGED = "historically_changed"


class ContextTargetType(StrEnum):
    CODE_SYMBOL = "code_symbol"
    CODE_FILE = "code_file"
    CODE_COMMUNITY = "code_community"


class RelationSource(StrEnum):
    EXPLICIT = "explicit"
    INFERRED = "inferred"
    SEMANTIC = "semantic"
    HISTORICAL = "historical"
    STRUCTURAL = "structural"
    USER_CONFIRMED = "user_confirmed"


class SyncStatus(StrEnum):
    PENDING = "pending"
    SYNCING = "syncing"
    READY = "ready"
    FAILED = "failed"


class SyncJobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class IndexJobType(StrEnum):
    GITHUB_INDEX = "github_index"
    LOCAL_SCAN = "local_scan"


class IndexJobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    SKIPPED = "skipped"


class TimelineEventType(StrEnum):
    STATUS_CHANGE = "status_change"
    DESCRIPTION_EDIT = "description_edit"
    COMMENT_ADDED = "comment_added"
    LINK_ADDED = "link_added"
    ENTITY_CREATED = "entity_created"
    ENTITY_TOMBSTONED = "entity_tombstoned"


class WorkProvider(StrEnum):
    JIRA = "jira"
    LINEAR = "linear"
    NOTION = "notion"
    ELASTICSEARCH = "elasticsearch"
    SPLUNK = "splunk"
    GRAFANA = "grafana"
