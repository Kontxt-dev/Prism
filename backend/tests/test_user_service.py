from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.core.exceptions import ConflictError, NotFoundError, UnauthorizedError
from app.db.models.user import User
from app.services.user_service import UserService


@pytest.fixture
def user_repository() -> AsyncMock:
    return AsyncMock()


@pytest.fixture
def user_service(user_repository: AsyncMock) -> UserService:
    return UserService(user_repository)


@pytest.mark.asyncio
async def test_register_account_creates_user(user_service: UserService, user_repository: AsyncMock):
    user_repository.get_by_email.return_value = None
    created = User(email="dev@example.com", is_active=True, full_name="Dev User")
    created.id = uuid4()
    user_repository.create_account.return_value = created

    user = await user_service.register_account(
        email="  Dev@Example.com  ",
        password="securepass123",
        full_name="Dev User",
        company=None,
        job_title=None,
        terms_version="2025-06-21",
    )

    user_repository.get_by_email.assert_awaited_once_with("dev@example.com")
    user_repository.create_account.assert_awaited_once()
    assert user.email == "dev@example.com"


@pytest.mark.asyncio
async def test_register_account_rejects_duplicate_email(
    user_service: UserService, user_repository: AsyncMock
):
    user_repository.get_by_email.return_value = User(email="dev@example.com", is_active=True)

    with pytest.raises(ConflictError, match="already exists"):
        await user_service.register_account(
            email="dev@example.com",
            password="securepass123",
            full_name="Dev User",
            company=None,
            job_title=None,
            terms_version="2025-06-21",
        )

    user_repository.create_account.assert_not_awaited()


@pytest.mark.asyncio
async def test_login_returns_user(user_service: UserService, user_repository: AsyncMock):
    from app.core.security import hash_password

    user = User(
        email="dev@example.com",
        is_active=True,
        password_hash=hash_password("securepass123"),
    )
    user.id = uuid4()
    user_repository.get_by_email.return_value = user

    result_user = await user_service.login(email="dev@example.com", password="securepass123")

    assert result_user is user


@pytest.mark.asyncio
async def test_login_rejects_invalid_password(user_service: UserService, user_repository: AsyncMock):
    from app.core.security import hash_password

    user = User(
        email="dev@example.com",
        is_active=True,
        password_hash=hash_password("securepass123"),
    )
    user.id = uuid4()
    user_repository.get_by_email.return_value = user

    with pytest.raises(UnauthorizedError, match="Invalid email or password"):
        await user_service.login(email="dev@example.com", password="wrong-password")


@pytest.mark.asyncio
async def test_get_by_id_returns_user(user_service: UserService, user_repository: AsyncMock):
    user_id = uuid4()
    user = User(email="dev@example.com", is_active=True)
    user.id = user_id
    user_repository.get_by_id.return_value = user

    result = await user_service.get_by_id(str(user_id))

    assert result is user
    user_repository.get_by_id.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_by_id_returns_none(user_service: UserService, user_repository: AsyncMock):
    user_repository.get_by_id.return_value = None

    result = await user_service.get_by_id(str(uuid4()))

    assert result is None


@pytest.mark.asyncio
async def test_get_by_id_for_user_returns_user_only_for_owner(
    user_service: UserService, user_repository: AsyncMock
):
    user_id = uuid4()
    user = User(email="dev@example.com", is_active=True)
    user.id = user_id
    user_repository.get_by_id.return_value = user

    result = await user_service.get_by_id_for_user(str(user_id), user_id)

    assert result is user


@pytest.mark.asyncio
async def test_get_by_id_for_user_returns_none_for_other_owner(
    user_service: UserService, user_repository: AsyncMock
):
    user_id = uuid4()
    user = User(email="dev@example.com", is_active=True)
    user.id = user_id
    user_repository.get_by_id.return_value = user

    result = await user_service.get_by_id_for_user(str(user_id), uuid4())

    assert result is None


@pytest.mark.asyncio
async def test_issue_api_key_returns_plaintext_once(
    user_service: UserService, user_repository: AsyncMock
):
    user_id = uuid4()
    user = User(email="dev@example.com", is_active=True)
    user.id = user_id
    user_repository.get_by_id.return_value = user
    updated = User(email="dev@example.com", is_active=True)
    updated.id = user_id
    updated.api_key_prefix = "prism_sk_ab"
    user_repository.set_api_key.return_value = updated

    result_user, api_key = await user_service.issue_api_key(str(user_id))

    assert result_user is updated
    assert api_key.startswith("prism_sk_")
    user_repository.set_api_key.assert_awaited_once()
    call_kwargs = user_repository.set_api_key.await_args.kwargs
    assert call_kwargs["api_key_hash"] != api_key
    assert call_kwargs["api_key_prefix"] == api_key[:12]


@pytest.mark.asyncio
async def test_issue_api_key_rejects_unknown_user(
    user_service: UserService, user_repository: AsyncMock
):
    user_repository.get_by_id.return_value = None

    with pytest.raises(NotFoundError):
        await user_service.issue_api_key(str(uuid4()))

    user_repository.set_api_key.assert_not_awaited()


@pytest.mark.asyncio
async def test_issue_api_key_rejects_already_issued(
    user_service: UserService, user_repository: AsyncMock
):
    user = User(email="dev@example.com", is_active=True, api_key_hash="hashed")
    user.id = uuid4()
    user_repository.get_by_id.return_value = user

    with pytest.raises(ConflictError, match="already been issued"):
        await user_service.issue_api_key(str(user.id))

    user_repository.set_api_key.assert_not_awaited()


@pytest.mark.asyncio
async def test_authenticate_by_api_key_returns_user(
    user_service: UserService, user_repository: AsyncMock
):
    from app.core.security import generate_api_key, hash_api_key

    api_key = generate_api_key()
    user = User(
        email="dev@example.com",
        is_active=True,
        api_key_hash=hash_api_key(api_key),
        api_key_prefix=api_key[:12],
    )
    user.id = uuid4()
    user_repository.get_by_api_key_prefix.return_value = user

    result = await user_service.authenticate_by_api_key(api_key)

    assert result is user


@pytest.mark.asyncio
async def test_authenticate_by_api_key_returns_none_for_invalid_key(
    user_service: UserService, user_repository: AsyncMock
):
    from app.core.security import generate_api_key, hash_api_key

    api_key = generate_api_key()
    user = User(
        email="dev@example.com",
        is_active=True,
        api_key_hash=hash_api_key(api_key),
        api_key_prefix=api_key[:12],
    )
    user_repository.get_by_api_key_prefix.return_value = user

    result = await user_service.authenticate_by_api_key(generate_api_key())

    assert result is None
