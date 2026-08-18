class DomainError(Exception):
    def __init__(self, message: str, *, code: str = "domain_error") -> None:
        self.message = message
        self.code = code
        super().__init__(message)


class NotFoundError(DomainError):
    def __init__(self, resource: str, identifier: str) -> None:
        super().__init__(f"{resource} not found: {identifier}", code="not_found")
        self.resource = resource
        self.identifier = identifier


class UnauthorizedError(DomainError):
    def __init__(self, message: str = "Invalid or missing API key") -> None:
        super().__init__(message, code="unauthorized")


class ForbiddenError(DomainError):
    def __init__(self, message: str = "Access denied") -> None:
        super().__init__(message, code="forbidden")


class ConflictError(DomainError):
    def __init__(self, message: str) -> None:
        super().__init__(message, code="conflict")


class ValidationError(DomainError):
    def __init__(self, message: str) -> None:
        super().__init__(message, code="validation_error")


class AnchorAmbiguousError(ValidationError):
    """Raised when work anchor resolution has multiple ambiguous matches."""

    def __init__(self, message: str, candidates: list[dict] | None = None) -> None:
        super().__init__(message)
        self.candidates = candidates or []


class RateLimitError(DomainError):
    def __init__(
        self,
        message: str = "Rate limit exceeded",
        *,
        retry_after: int | None = None,
    ) -> None:
        super().__init__(message, code="rate_limit_exceeded")
        self.retry_after = retry_after
