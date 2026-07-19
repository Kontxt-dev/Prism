"""Payment processing client."""


def process_charge(order_id: str) -> bool:
    return bool(order_id)


def retry_payment(order_id: str) -> bool:
    """Retry a failed payment charge for the given order."""
    return process_charge(order_id)
