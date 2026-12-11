"""Request-local interaction adapter for the Metro Mobiles web frontend."""

from contextlib import contextmanager
from contextvars import ContextVar


_interaction = ContextVar("metro_mobile_interaction", default=None)


def current_interaction():
    return _interaction.get()


@contextmanager
def use_interaction(interaction):
    token = _interaction.set(interaction)
    try:
        yield
    finally:
        _interaction.reset(token)
