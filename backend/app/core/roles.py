ROLE_RANK = {"owner": 4, "admin": 3, "member": 2, "viewer": 1}

ADMIN_ROLES = frozenset({"owner", "admin"})
MEMBER_ROLES = frozenset({"owner", "admin", "member", "viewer"})


def role_gte(role: str, min_role: str) -> bool:
    return ROLE_RANK.get(role, 0) >= ROLE_RANK.get(min_role, 0)
