import re
from dataclasses import dataclass, field

from app.core.enums import OutputStyle
from app.db.models.pipeline import Feedback
from app.schemas.feedback import FeedbackSignal

_STYLE_TOWARD_CONCISE: dict[OutputStyle, OutputStyle] = {
    OutputStyle.STEP_BY_STEP: OutputStyle.DETAILED,
    OutputStyle.DETAILED: OutputStyle.BALANCED,
    OutputStyle.BALANCED: OutputStyle.CONCISE,
    OutputStyle.CONCISE: OutputStyle.CONCISE,
}

_STYLE_TOWARD_DETAILED: dict[OutputStyle, OutputStyle] = {
    OutputStyle.CONCISE: OutputStyle.BALANCED,
    OutputStyle.BALANCED: OutputStyle.DETAILED,
    OutputStyle.DETAILED: OutputStyle.STEP_BY_STEP,
    OutputStyle.STEP_BY_STEP: OutputStyle.STEP_BY_STEP,
}

_VERBOSE_KEYWORDS = ("too long", "too verbose", "shorter", "concise", "brief")
_DETAIL_KEYWORDS = ("more detail", "explain more", "too short", "expand", "deeper")

_DOMAIN_KEYWORDS: dict[str, tuple[str, ...]] = {
    "python": ("python", "fastapi", "django", "pydantic"),
    "typescript": ("typescript", "tsx"),
    "react": ("react", "next.js", "nextjs", "jsx"),
    "backend": ("backend", "api", "rest"),
    "testing": ("pytest", "unit test", "unit tests", "tests"),
}

_RECURRING_CONSTRAINT_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"type hint", re.IGNORECASE), "Prefer explicit type hints"),
    (re.compile(r"unit test", re.IGNORECASE), "Include unit tests when adding features"),
    (re.compile(r"minimal change", re.IGNORECASE), "Prefer minimal, localized changes"),
)

_LOW_RATING_THRESHOLD = 2
_HIGH_RATING_THRESHOLD = 4
_RECURRING_PATTERN_MIN_MATCHES = 2
_LOW_RATING_PATTERN_MIN_COUNT = 3
_LEARNED_CONSTRAINT_PREFIX = "Learned from feedback:"


@dataclass
class DetectedPreferenceUpdates:
    output_style: OutputStyle | None = None
    domain_tags_add: list[str] = field(default_factory=list)
    constraints_append: list[str] = field(default_factory=list)

    def has_changes(self) -> bool:
        return bool(self.output_style or self.domain_tags_add or self.constraints_append)


def _normalize_text(value: str | None) -> str:
    return (value or "").strip().lower()


def _collect_edit_texts(signal: FeedbackSignal, recent_feedback: list[Feedback]) -> list[str]:
    texts = [_normalize_text(signal.user_edit)]
    texts.extend(_normalize_text(entry.user_edit) for entry in recent_feedback)
    return [text for text in texts if text]


def _detect_domain_tags(texts: list[str]) -> list[str]:
    tags: list[str] = []
    for tag, keywords in _DOMAIN_KEYWORDS.items():
        if any(keyword in text for text in texts for keyword in keywords):
            tags.append(tag)
    return tags


def _detect_style_from_keywords(text: str) -> OutputStyle | None:
    if any(keyword in text for keyword in _VERBOSE_KEYWORDS):
        return OutputStyle.CONCISE
    if any(keyword in text for keyword in _DETAIL_KEYWORDS):
        return OutputStyle.DETAILED
    return None


def _detect_recurring_constraints(texts: list[str]) -> list[str]:
    constraints: list[str] = []
    for pattern, constraint in _RECURRING_CONSTRAINT_PATTERNS:
        matches = sum(1 for text in texts if pattern.search(text))
        if matches >= _RECURRING_PATTERN_MIN_MATCHES:
            constraints.append(constraint)
    return constraints


def _count_low_ratings(signal: FeedbackSignal, recent_feedback: list[Feedback]) -> int:
    count = 1 if signal.user_rating is not None and signal.user_rating <= _LOW_RATING_THRESHOLD else 0
    count += sum(
        1
        for entry in recent_feedback
        if entry.user_rating is not None and entry.user_rating <= _LOW_RATING_THRESHOLD
    )
    return count


def analyze_feedback_patterns(
    current_style: OutputStyle,
    signal: FeedbackSignal,
    recent_feedback: list[Feedback],
) -> DetectedPreferenceUpdates:
    updates = DetectedPreferenceUpdates()
    edit_texts = _collect_edit_texts(signal, recent_feedback)
    current_edit = _normalize_text(signal.user_edit)

    updates.domain_tags_add = _detect_domain_tags(edit_texts)

    if current_edit:
        style_from_keywords = _detect_style_from_keywords(current_edit)
        if style_from_keywords is not None:
            updates.output_style = style_from_keywords

        if len(current_edit) >= 10:
            updates.constraints_append.append(f"{_LEARNED_CONSTRAINT_PREFIX} {signal.user_edit.strip()[:200]}")

    updates.constraints_append.extend(_detect_recurring_constraints(edit_texts))

    if signal.user_rating is not None and signal.user_rating <= _LOW_RATING_THRESHOLD:
        updates.output_style = _STYLE_TOWARD_CONCISE.get(
            updates.output_style or current_style,
            OutputStyle.CONCISE,
        )

    if _count_low_ratings(signal, recent_feedback) >= _LOW_RATING_PATTERN_MIN_COUNT:
        updates.output_style = OutputStyle.CONCISE

    if (
        signal.user_rating is not None
        and signal.user_rating >= _HIGH_RATING_THRESHOLD
        and signal.was_accepted is True
        and updates.output_style is None
    ):
        if current_edit:
            detailed_style = _detect_style_from_keywords(current_edit)
            if detailed_style == OutputStyle.DETAILED:
                updates.output_style = _STYLE_TOWARD_DETAILED[current_style]

    return updates
