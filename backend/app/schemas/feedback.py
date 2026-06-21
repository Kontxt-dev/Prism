from pydantic import BaseModel, Field


class FeedbackSignal(BaseModel):
    """Input for F02.5 preference learning (invoked from F15 post-feedback hook)."""

    user_rating: int | None = Field(default=None, ge=1, le=5)
    user_edit: str | None = Field(default=None, max_length=4000)
    was_accepted: bool | None = None
