"""Root conftest for the test suite.

``pysnapmaker`` is a plain-Python library nested in the integration, whose own
``__init__.py`` imports Home Assistant. Putting the integration folder on
``sys.path`` lets the library tests ``import pysnapmaker`` without Home
Assistant. The repo root is added too, so tests that do need Home Assistant can
``import custom_components.snapmaker_u1``.
"""
import os
import sys

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
INTEGRATION_DIR = os.path.join(REPO_ROOT, "custom_components", "snapmaker_u1")

for path in (REPO_ROOT, INTEGRATION_DIR):
    if path not in sys.path:
        sys.path.insert(0, path)

import importlib.util
from unittest.mock import MagicMock, patch

import pytest

# Modules that take Home Assistant's shared aiohttp session. The tests run
# against a MagicMock hass, where the real helper can't create one.
_SHARED_SESSION_USERS = (
    "custom_components.snapmaker_u1.config_flow",
    "custom_components.snapmaker_u1.coordinator",
)


@pytest.fixture(autouse=True)
def shared_session():
    """Stand-in for Home Assistant's shared aiohttp session (when HA is installed)."""
    if importlib.util.find_spec("homeassistant") is None:
        yield None
        return
    session = MagicMock(name="shared_session")
    patches = [
        patch(f"{module}.async_get_clientsession", return_value=session)
        for module in _SHARED_SESSION_USERS
    ]
    for p in patches:
        p.start()
    try:
        yield session
    finally:
        for p in patches:
            p.stop()
