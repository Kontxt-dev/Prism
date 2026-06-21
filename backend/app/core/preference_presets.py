from dataclasses import dataclass

from app.core.enums import ApprovalMode, ExpertiseLevel, OutputStyle, PreferencePresetId, RefactorLevel, ScopeMode

MAX_LEARNED_CONSTRAINT_LINES = 10
MAX_MERGED_DOMAIN_TAGS = 20
MIN_LEARNING_INTERVAL_SECONDS = 60


@dataclass(frozen=True)
class PreferencePreset:
    id: PreferencePresetId
    label: str
    description: str
    output_style: OutputStyle
    expertise_level: ExpertiseLevel
    default_mode: ScopeMode
    default_approval_mode: ApprovalMode
    change_budget: "ChangeBudget"


def _change_budget(**kwargs) -> "ChangeBudget":
    from app.schemas.change_budget import ChangeBudget

    return ChangeBudget(**kwargs)


PRESET_CATALOG: dict[PreferencePresetId, PreferencePreset] = {
    PreferencePresetId.MINIMAL_FIX: PreferencePreset(
        id=PreferencePresetId.MINIMAL_FIX,
        label="Minimal fix",
        description="Smallest possible change set for bug fixes.",
        output_style=OutputStyle.CONCISE,
        expertise_level=ExpertiseLevel.INTERMEDIATE,
        default_mode=ScopeMode.COMPANION,
        default_approval_mode=ApprovalMode.STEP,
        change_budget=_change_budget(
            max_files_to_edit=2,
            max_new_files=0,
            refactor_level=RefactorLevel.NONE,
            must_follow_existing=True,
            architecture_changes=False,
        ),
    ),
    PreferencePresetId.FEATURE_WORK: PreferencePreset(
        id=PreferencePresetId.FEATURE_WORK,
        label="Feature work",
        description="Balanced mode for adding features to an existing codebase.",
        output_style=OutputStyle.BALANCED,
        expertise_level=ExpertiseLevel.INTERMEDIATE,
        default_mode=ScopeMode.INDEXED,
        default_approval_mode=ApprovalMode.STEP,
        change_budget=_change_budget(
            max_files_to_edit=5,
            max_new_files=1,
            refactor_level=RefactorLevel.LIGHT,
            must_follow_existing=True,
            architecture_changes=False,
        ),
    ),
    PreferencePresetId.GREENFIELD_BUILD: PreferencePreset(
        id=PreferencePresetId.GREENFIELD_BUILD,
        label="Greenfield build",
        description="Full execution mode for building from scratch.",
        output_style=OutputStyle.STEP_BY_STEP,
        expertise_level=ExpertiseLevel.SENIOR,
        default_mode=ScopeMode.GREENFIELD,
        default_approval_mode=ApprovalMode.FULL,
        change_budget=_change_budget(
            max_files_to_edit=10,
            max_new_files=3,
            refactor_level=RefactorLevel.FULL,
            must_follow_existing=False,
            architecture_changes=True,
        ),
    ),
}


def list_preset_responses():
    from app.schemas.user_preference import PreferencePresetResponse

    return [
        PreferencePresetResponse(id=preset.id.value, label=preset.label, description=preset.description)
        for preset in PRESET_CATALOG.values()
    ]
