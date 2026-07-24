from alloist_enforce.policy import check_policy


def test_allows_when_scope_present():
    assert check_policy("send_email", ["email:send"])["allowed"] is True


def test_blocks_when_scope_missing():
    assert check_policy("send_email", [])["allowed"] is False
