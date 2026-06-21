from pydantic import BaseModel, Field

from app.core.enums import RefactorLevel


class ChangeBudget(BaseModel):
    max_files_to_edit: int = Field(..., ge=1, le=50)
    max_new_files: int = Field(..., ge=0, le=20)
    refactor_level: RefactorLevel
    must_follow_existing: bool = True
    architecture_changes: bool = False
