import time
from dataclasses import dataclass
from enum import StrEnum

from fastapi import Request

from app.core.security import STORED_PREFIX_LENGTH, extract_stored_prefix


class RateLimitScope(StrEnum):
    PUBLIC = "public"
    API_KEY = "api_key"
    USER = "user"


@dataclass(frozen=True, slots=True)
class RateLimitPolicy:
    name: str
    scope: RateLimitScope
    max_requests: int
    window_seconds: int

    @classmethod
    def register(cls, *, max_requests: int, window_seconds: int) -> "RateLimitPolicy":
        return cls("register", RateLimitScope.PUBLIC, max_requests, window_seconds)

    @classmethod
    def auth_read(cls, *, max_requests: int, window_seconds: int) -> "RateLimitPolicy":
        return cls("auth_read", RateLimitScope.API_KEY, max_requests, window_seconds)

    @classmethod
    def auth_write(cls, *, max_requests: int, window_seconds: int) -> "RateLimitPolicy":
        return cls("auth_write", RateLimitScope.API_KEY, max_requests, window_seconds)

    @classmethod
    def task_create(cls, *, max_requests: int, window_seconds: int) -> "RateLimitPolicy":
        return cls("task_create", RateLimitScope.USER, max_requests, window_seconds)

    @classmethod
    def llm_heavy(cls, *, max_requests: int, window_seconds: int) -> "RateLimitPolicy":
        return cls("llm_heavy", RateLimitScope.USER, max_requests, window_seconds)


@dataclass(frozen=True, slots=True)
class RateLimitResult:
    allowed: bool
    limit: int
    remaining: int
    reset_at: int


def client_ip(request: Request) -> str:
    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        return forwarded.split(",")[0].strip()
    if request.client is not None:
        return request.client.host
    return "unknown"


def resolve_rate_limit_key(request: Request, scope: RateLimitScope) -> str:
    if scope == RateLimitScope.USER:
        user = getattr(request.state, "user", None)
        if user is not None:
            return f"user:{user.id}"

    if scope in {RateLimitScope.API_KEY, RateLimitScope.USER}:
        auth = request.headers.get("Authorization", "")
        if auth.lower().startswith("bearer "):
            token = auth[7:].strip()
            if token:
                prefix = extract_stored_prefix(token) if len(token) >= STORED_PREFIX_LENGTH else token
                return f"key:{prefix}"

    return f"ip:{client_ip(request)}"


def current_window_keys(scope_key: str, window_seconds: int, now: float) -> tuple[str, str, int]:
    window_index = int(now // window_seconds)
    tagged = f"rl:swc:{{{scope_key}}}"
    current_key = f"{tagged}:{window_index}"
    previous_key = f"{tagged}:{window_index - 1}"
    reset_at = int((window_index + 1) * window_seconds)
    return current_key, previous_key, reset_at


SLIDING_WINDOW_COUNTER_LUA = """
local current_key = KEYS[1]
local previous_key = KEYS[2]
local now = tonumber(ARGV[1])
local window = tonumber(ARGV[2])
local limit = tonumber(ARGV[3])

local window_index = math.floor(now / window)
local window_start = window_index * window
local elapsed = now - window_start

local current_count = tonumber(redis.call('GET', current_key)) or 0
local previous_count = tonumber(redis.call('GET', previous_key)) or 0

local weight = (window - elapsed) / window
local weighted = (previous_count * weight) + current_count

if weighted >= limit then
  return {0, limit, 0, window_start + window}
end

local new_count = redis.call('INCR', current_key)
redis.call('EXPIRE', current_key, window * 2)

local new_weighted = (previous_count * weight) + new_count
local remaining = limit - math.floor(new_weighted)
if remaining < 0 then
  remaining = 0
end

return {1, limit, remaining, window_start + window}
"""


def evaluate_sliding_window_counter(
    *,
    current_count: int,
    previous_count: int,
    limit: int,
    window_seconds: int,
    now: float,
) -> RateLimitResult:
    current_key, _, reset_at = current_window_keys("local", window_seconds, now)
    _ = current_key
    window_start = int(now // window_seconds) * window_seconds
    elapsed = now - window_start
    weight = (window_seconds - elapsed) / window_seconds
    weighted = (previous_count * weight) + current_count

    if weighted >= limit:
        return RateLimitResult(allowed=False, limit=limit, remaining=0, reset_at=reset_at)

    new_count = current_count + 1
    new_weighted = (previous_count * weight) + new_count
    remaining = max(0, limit - int(new_weighted))
    return RateLimitResult(allowed=True, limit=limit, remaining=remaining, reset_at=reset_at)
