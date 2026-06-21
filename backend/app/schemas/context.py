from uuid import UUID

from pydantic import BaseModel

from app.core.enums import ApprovalMode, ExpertiseLevel, OutputStyle, ScopeMode
from app.schemas.change_budget import ChangeBudget


class UserPreferences(BaseModel):
    """Layer 3 context: permanent user policy loaded on every run."""

    output_style: OutputStyle
    expertise_level: ExpertiseLevel
    preferred_model: str | None
    domain_tags: list[str]
    custom_constraints: str | None
    manual_domain_tags: list[str] = []
    learned_domain_tags: list[str] = []
    manual_constraints: str | None = None
    learned_constraints: str | None = None
    default_mode: ScopeMode
    default_approval_mode: ApprovalMode
    change_budget: ChangeBudget


class RunContext(BaseModel):
    run_id: UUID
    session_id: UUID | None = None
    user_id: UUID
    project_id: UUID | None = None
    original_input: str = ""
    user_preferences: UserPreferences
    scope_policy: "ScopePolicy"

    def optimizer_style_hints(self) -> list[str]:
        hints = [
            f"Output style: {self.user_preferences.output_style.value}",
            f"Expertise level: {self.user_preferences.expertise_level.value}",
        ]
        if self.user_preferences.manual_constraints:
            hints.append(self.user_preferences.manual_constraints)
        if self.user_preferences.learned_constraints:
            hints.append(self.user_preferences.learned_constraints)
        return hints

    def scope_guard_constraints(self) -> list[str]:
        budget = self.scope_policy.change_budget
        constraints = [
            f"Mode: {self.scope_policy.mode.value}",
            f"Max files to edit: {budget.max_files_to_edit}",
            f"Max new files: {budget.max_new_files}",
            f"Refactor level: {budget.refactor_level.value}",
        ]
        if budget.must_follow_existing:
            constraints.append("Must follow existing patterns")
        if not self.scope_policy.architecture_changes:
            constraints.append("Architecture changes forbidden")
        return constraints


from app.schemas.scope_policy import ScopePolicy  # noqa: E402

RunContext.model_rebuild()
