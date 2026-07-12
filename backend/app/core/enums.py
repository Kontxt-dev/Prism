from enum import StrEnum


class IndexStatus(StrEnum):
    PENDING = "pending"
    INDEXING_STRUCTURAL = "indexing_structural"
    READY_STRUCTURAL = "ready_structural"
    INDEXING_SEMANTIC = "indexing_semantic"
    READY_SEMANTIC = "ready_semantic"
    FAILED = "failed"


class RecordStatus(StrEnum):
    ACTIVE = "active"
    TOMBSTONED = "tombstoned"


class SymbolKind(StrEnum):
    FUNCTION = "function"
    CLASS = "class"
    METHOD = "method"
    INTERFACE = "interface"
    VARIABLE = "variable"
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
