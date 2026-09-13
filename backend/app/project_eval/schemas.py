"""Pydantic contracts for Kontxt App Eval."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

Scope = Literal["my_changes", "entire_project"]
RunStatus = Literal["queued", "running", "completed", "failed", "cancelled"]
Verdict = Literal["fail", "unknown"]
Severity = Literal["critical", "high", "medium", "low", "info"]
Area = Literal["honesty", "contract", "tests", "architecture", "security", "live", "mutation"]
Signal = Literal["oracle", "dual_agree", "mutation"]
Regression = Literal["new", "still_open", "known_open", "resolved"]
TriageStatus = Literal["open", "false_positive", "wontfix"]
CandidateKind = Literal[
    "changed_symbol",
    "diff_hunk",
    "error_handler",
    "empty_body",
    "test_unit",
    "prod_import",
    "http_entrypoint",
    "cli_entrypoint",
    "schema_symbol",
    "call_graph_slice",
    "stack_frame",
    "god_node",
    "surprising_edge",
    "unparsed_file",
]


class EvidenceSpan(BaseModel):
    path: str
    start_line: int
    end_line: int
    snippet: str = ""
    start_byte: int | None = None
    end_byte: int | None = None


class Candidate(BaseModel):
    kind: str
    path: str
    start_line: int
    end_line: int
    symbol_qname: str | None = None
    node_type: str | None = None
    extra: dict[str, Any] = Field(default_factory=dict)
    start_byte: int | None = None
    end_byte: int | None = None
    language: str | None = None


class FindingDraft(BaseModel):
    title: str = Field(max_length=120)
    body: str = Field(max_length=4000)
    severity: Severity
    area: Area
    verdict: Verdict
    candidate_kind: str | None = None
    evidence: list[EvidenceSpan] = Field(default_factory=list)
    how_to_verify: str
    stage: str = ""
    shape: str | None = None
    live_source: str | None = None
    signal: Signal | None = None
    fingerprint: str | None = None
    regression: Regression | None = None
    extra: dict[str, Any] = Field(default_factory=dict)

    @field_validator("how_to_verify")
    @classmethod
    def _nonempty_verify(cls, value: str) -> str:
        text = (value or "").strip()
        if not text:
            raise ValueError("how_to_verify is required")
        return text

    @field_validator("title")
    @classmethod
    def _title(cls, value: str) -> str:
        text = (value or "").strip()
        if not text:
            raise ValueError("title is required")
        return text[:120]


class CreateRunRequest(BaseModel):
    scope: Scope
    base_ref: str | None = None
    head_ref: str | None = None
    path_prefixes: list[str] | None = None
    force: bool = False


class TriageRequest(BaseModel):
    status: TriageStatus
    note: str | None = Field(default=None, max_length=2000)


class EnhanceHandoffRequest(BaseModel):
    finding_ids: list[str] | None = None


FINDINGS_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "body": {"type": "string"},
                    "severity": {
                        "type": "string",
                        "enum": ["critical", "high", "medium", "low", "info"],
                    },
                    "area": {
                        "type": "string",
                        "enum": [
                            "honesty",
                            "contract",
                            "tests",
                            "architecture",
                            "security",
                            "live",
                            "mutation",
                        ],
                    },
                    "verdict": {"type": "string", "enum": ["fail", "unknown"]},
                    "candidate_kind": {"type": "string"},
                    "how_to_verify": {"type": "string"},
                    "evidence": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "path": {"type": "string"},
                                "start_line": {"type": "integer"},
                                "end_line": {"type": "integer"},
                                "snippet": {"type": "string"},
                            },
                            "required": ["path", "start_line", "end_line"],
                        },
                    },
                },
                "required": [
                    "title",
                    "body",
                    "severity",
                    "area",
                    "verdict",
                    "how_to_verify",
                    "evidence",
                ],
            },
        }
    },
    "required": ["findings"],
}

VALIDATOR_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "decisions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "index": {"type": "integer"},
                    "keep": {"type": "boolean"},
                    "verdict": {"type": "string", "enum": ["fail", "unknown"]},
                    "reason": {"type": "string"},
                },
                "required": ["index", "keep", "verdict"],
            },
        }
    },
    "required": ["decisions"],
}

MAP_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "shapes": {"type": "array", "items": {"type": "string"}},
        "probe_urls": {"type": "array", "items": {"type": "string"}},
        "cli_commands": {"type": "array", "items": {"type": "string"}},
        "unparsed_languages": {"type": "array", "items": {"type": "string"}},
        "notes": {"type": "string"},
    },
    "required": ["shapes"],
}

EMD_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "equivalent": {"type": "string", "enum": ["yes", "no", "abstain"]},
        "reason": {"type": "string"},
    },
    "required": ["equivalent"],
}
