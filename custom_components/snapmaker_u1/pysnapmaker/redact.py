"""Strip credentials from camera URLs before they are shown or logged.

Some webcam URLs carry a user name and password (``http://user:pw@host/...``).
They must not reach state attributes (readable by every Home Assistant user
and stored by the recorder), the log, or diagnostics. Kept free of Home
Assistant imports so the client library can use it too.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit, urlunsplit

# Same marker Home Assistant's diagnostics use (homeassistant.components.diagnostics.REDACTED)
REDACTED = "**REDACTED**"

# scheme://<userinfo>@ anywhere in a string, e.g. inside an exception message
_USERINFO_RE = re.compile(r"([A-Za-z][A-Za-z0-9+.-]*://)[^/\s@?#]+@")


def redact_url(url: Any) -> Any:
    """A URL without the user name and password some webcam URLs carry."""
    if not isinstance(url, str) or "@" not in url:
        return url
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return REDACTED
    if not (parts.username or parts.password):
        return url
    host = parts.hostname or ""
    if ":" in host:
        host = f"[{host}]"
    netloc = f"{REDACTED}@{host}" + (f":{port}" if port else "")
    return urlunsplit(parts._replace(netloc=netloc))


def redact_urls(text: Any) -> Any:
    """Text with the credentials of every URL in it replaced."""
    if not isinstance(text, str) or "@" not in text:
        return text
    return _USERINFO_RE.sub(rf"\1{REDACTED}@", text)
