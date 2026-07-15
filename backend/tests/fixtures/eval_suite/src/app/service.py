from app.models.user import User


class UserService:
    """Handles user login and session management."""

    def login(self, username: str, password: str) -> bool:
        user = User()
        return user.authenticate(password)
