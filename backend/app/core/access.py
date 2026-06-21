from uuid import UUID

from app.core.exceptions import ForbiddenError
from app.db.models.user import User


def require_same_user(current_user: User, resource_user_id: UUID) -> None:
    if current_user.id != resource_user_id:
        raise ForbiddenError("You do not have access to this resource")
