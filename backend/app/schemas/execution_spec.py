"""Execution spec / change plan schemas for the Prism control plane."""

from __future__ import annotations

from pydantic import BaseModel, Field


class ExecutionSpec(BaseModel):
    goal: str = ""
    constraints: list[str] = Field(default_factory=list)
    out_of_scope: list[str] = Field(default_factory=list)
    done_when: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    unknowns: list[str] = Field(default_factory=list)
    create: list[str] = Field(default_factory=list)
    modify: list[str] = Field(default_factory=list)
    read_anchors: list[str] = Field(default_factory=list)
    do_not_touch: list[str] = Field(default_factory=list)
    max_files: int = 4
    max_new_files: int = 2
    verify_steps: list[str] = Field(default_factory=list)
    approach: list[str] = Field(default_factory=list)
