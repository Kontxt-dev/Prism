from app.core.enums import OutputFormat, RefactorLevel, ScopeMode
from app.schemas.change_budget import ChangeBudget

CHANGE_BUDGET_VERSION = 1

DEFAULT_CHANGE_BUDGET = ChangeBudget(
    max_files_to_edit=3,
    max_new_files=0,
    refactor_level=RefactorLevel.NONE,
    must_follow_existing=True,
    architecture_changes=False,
)

MODE_MAX_PROMPTS: dict[ScopeMode, int] = {
    ScopeMode.COMPANION: 3,
    ScopeMode.INDEXED: 5,
    ScopeMode.GREENFIELD: 8,
}


def output_format_for_mode(mode: ScopeMode) -> OutputFormat:
    if mode == ScopeMode.GREENFIELD:
        return OutputFormat.FULL_EXECUTION
    return OutputFormat.CURSOR_SCOPED
