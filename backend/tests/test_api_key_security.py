from app.core.security import (
    API_KEY_PREFIX,
    STORED_PREFIX_LENGTH,
    extract_stored_prefix,
    generate_api_key,
    hash_api_key,
    verify_api_key,
)


def test_generate_api_key_has_expected_prefix():
    api_key = generate_api_key()

    assert api_key.startswith(API_KEY_PREFIX)
    assert len(api_key) > len(API_KEY_PREFIX) + 20


def test_extract_stored_prefix_returns_first_twelve_chars():
    api_key = generate_api_key()

    assert extract_stored_prefix(api_key) == api_key[:STORED_PREFIX_LENGTH]
    assert len(extract_stored_prefix(api_key)) == STORED_PREFIX_LENGTH


def test_hash_and_verify_api_key():
    api_key = generate_api_key()
    key_hash = hash_api_key(api_key)

    assert key_hash != api_key
    assert verify_api_key(api_key, key_hash) is True
    assert verify_api_key("wrong-key", key_hash) is False
