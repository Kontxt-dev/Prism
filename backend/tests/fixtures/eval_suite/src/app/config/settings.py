# Application settings (config localization target)

DATABASE_URL = "sqlite:///./app.db"
SESSION_TTL_SECONDS = 3600
FEATURE_PAYMENT_RETRY = True


def get_session_ttl() -> int:
    """Return configured session TTL seconds."""
    return SESSION_TTL_SECONDS


def is_payment_retry_enabled() -> bool:
    return FEATURE_PAYMENT_RETRY
