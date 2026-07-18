"""User domain model."""

class User:
    """Represents an authenticated user account."""

    def authenticate(self, password: str) -> bool:
        return bool(password)
