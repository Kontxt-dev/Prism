import secrets

import bcrypt

API_KEY_PREFIX = "prism_sk_"
STORED_PREFIX_LENGTH = 12


def generate_api_key() -> str:
    return f"{API_KEY_PREFIX}{secrets.token_urlsafe(32)}"


def extract_stored_prefix(api_key: str) -> str:
    return api_key[:STORED_PREFIX_LENGTH]


def hash_api_key(api_key: str) -> str:
    hashed = bcrypt.hashpw(api_key.encode("utf-8"), bcrypt.gensalt())
    return hashed.decode("utf-8")


def verify_api_key(api_key: str, api_key_hash: str) -> bool:
    return bcrypt.checkpw(api_key.encode("utf-8"), api_key_hash.encode("utf-8"))
