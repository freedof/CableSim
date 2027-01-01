"""Shared identity errors and validation. No implicit workspace principal."""


class AccessDenied(ValueError):
    """An operation is not permitted for the server's selected identity."""


class IdentityUnavailable(OSError):
    """The configured identity store could not verify its workspace or user."""


def display_name(value):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 40 or not value.isprintable():
        raise ValueError("显示名应为 1 至 40 个可见字符")
    return value.strip()
