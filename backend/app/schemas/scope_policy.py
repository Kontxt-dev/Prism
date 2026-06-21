from pydantic import BaseModel, Field

from app.core.enums import OutputFormat, ScopeMode
from app.schemas.user_preference import ChangeBudget


class ScopePolicy(BaseModel):
    mode: ScopeMode
    change_budget: ChangeBudget
    architecture_changes: bool = False
    max_prompts: int = Field(..., ge=1, le=20)
    output_format: OutputFormat
