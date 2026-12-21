"""Small Home Assistant helpers shared across the integration."""
from __future__ import annotations

import logging
from typing import Any

from homeassistant.exceptions import HomeAssistantError

from .const import DOMAIN


def log_entity_error(logger: logging.Logger, entity: Any, what: str) -> None:
    """Log the exception being handled while an entity read its state.

    Entities stay resilient (the caller falls back to unknown or available),
    but the error mustn't vanish: the first failure of each property is a
    warning with the traceback, so a parsing bug gets reported. State is read
    on every update, so repeats go to debug instead of flooding the log. Call
    only from an ``except`` block.
    """
    seen: set[str] = entity.__dict__.setdefault("_logged_value_errors", set())
    name = getattr(entity, "entity_id", None) or getattr(entity, "unique_id", None)
    if what in seen:
        logger.debug("Error reading %s of %s", what, name, exc_info=True)
        return
    seen.add(what)
    logger.warning(
        "Error reading %s of %s; showing it as %s until the printer data "
        "makes sense again",
        what,
        name,
        "available" if what == "availability" else "unknown",
        exc_info=True,
    )


def translated_error(
    cls: type[HomeAssistantError], key: str, **placeholders: Any
) -> HomeAssistantError:
    """An error whose message comes from the "exceptions" section of strings.json.

    Home Assistant shows it in the user's language. Placeholders are turned
    into strings, as the translation layer expects.
    """
    return cls(
        translation_domain=DOMAIN,
        translation_key=key,
        translation_placeholders={name: str(value) for name, value in placeholders.items()},
    )


def error_reason(exc: BaseException) -> str:
    """What went wrong, for an error message. A timeout's message is empty."""
    return str(exc) or type(exc).__name__
