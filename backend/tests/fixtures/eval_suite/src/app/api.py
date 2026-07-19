"""HTTP routes for login and payments."""

from app.service import UserService
from app.payments.client import retry_payment


def handle_login(username: str, password: str) -> bool:
    return UserService().login(username, password)


def handle_retry_charge(order_id: str) -> bool:
    return retry_payment(order_id)
