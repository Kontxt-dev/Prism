from uuid import UUID

from pydantic import BaseModel, Field

from app.core.enums import ApprovalMode, OutputStyle, ScopeMode
from app.schemas.change_budget import ChangeBudget


class ProjectPreferenceUpdateRequest(BaseModel):
    output_style: OutputStyle | None = None
    default_mode: ScopeMode | None = None
    default_approval_mode: ApprovalMode | None = None
    change_budget: ChangeBudget | None = None
    constraints: str | None = Field(default=None, max_length=4000)


class ProjectPreferenceResponse(BaseModel):
    project_id: UUID
    output_style: OutputStyle | None
    default_mode: ScopeMode | None
    default_approval_mode: ApprovalMode | None
    change_budget: ChangeBudget | None
    constraints: str | None
