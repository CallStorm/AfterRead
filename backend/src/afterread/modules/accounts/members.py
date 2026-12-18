def can_disable(is_admin: bool, active_admins: int) -> bool:
    return not is_admin or active_admins > 1
