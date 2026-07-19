from app.service import UserService


def test_login_success():
    service = UserService()
    assert service.login("alice", "secret") is True
