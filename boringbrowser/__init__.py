"""Local and remote Python SDKs for isolated Chromium sessions."""

from typing import TYPE_CHECKING

from .settings import Error

if TYPE_CHECKING:
    from .client import Client
    from .driver import Driver, Session

__all__ = ["Client", "Driver", "Error", "Session"]


def __getattr__(name):
    # Importing HTTP helpers should not load a browser driver or vice versa.
    if name == "Client":
        from .client import Client

        return Client
    if name in ("Driver", "Session"):
        from . import driver

        return getattr(driver, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(set(globals()).union(__all__))
