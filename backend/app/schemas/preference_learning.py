from pydantic import BaseModel

from app.core.enums import OutputStyle


class PreferenceLearningResult(BaseModel):
    applied: bool
    output_style: OutputStyle | None = None
    domain_tags_added: list[str] = []
    constraints_added: list[str] = []
    skipped_reason: str | None = None
