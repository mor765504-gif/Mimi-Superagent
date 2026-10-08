"""Status is a fresh read-only observation, not the install receipt."""
from .doctor import observe


def status(root):
    return observe(root)
