from app.core.exceptions import ValidationError
from app.schemas.intent import ParsedIntent


def merge_clarification_answers(intent: ParsedIntent, answers: dict[str, str]) -> ParsedIntent:
    pending = list(intent.missing_info)
    merged_clarifications = dict(intent.clarifications)

    for question, answer in answers.items():
        normalized_question = question.strip()
        normalized_answer = answer.strip()

        if not normalized_answer:
            raise ValidationError(f"Answer cannot be empty for question: {question}")

        if normalized_question not in pending:
            raise ValidationError(f"Unknown clarification question: {question}")

        merged_clarifications[normalized_question] = normalized_answer
        pending.remove(normalized_question)

    return intent.model_copy(
        update={
            "missing_info": pending,
            "clarifications": merged_clarifications,
        }
    )
