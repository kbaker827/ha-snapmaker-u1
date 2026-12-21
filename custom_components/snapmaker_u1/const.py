"""Constants for the Snapmaker U1 Home Assistant integration."""

DOMAIN = "snapmaker_u1"
MANUFACTURER = "Snapmaker"
MODEL = "U1"

CONF_HOST = "host"
CONF_PORT = "port"
CONF_API_KEY = "api_key"
CONF_REFRESH_INTERVAL = "refresh_interval"
CONF_SCAN_INTERVAL = "scan_interval"
CONF_TEMPERATURE_UNIT = "temperature_unit"
# Printer serial number: recognises a discovered printer at a new address
CONF_SERIAL = "serial_number"
# Config entries are printers unless entry_type says otherwise. A BIQU
# PopStatus light bar is its own entry, linked to a printer entry.
CONF_ENTRY_TYPE = "entry_type"
ENTRY_TYPE_POPSTATUS = "popstatus"
ENTRY_TYPE_POPKNOMI = "popknomi"
ACCESSORY_ENTRY_TYPES = (ENTRY_TYPE_POPSTATUS, ENTRY_TYPE_POPKNOMI)
CONF_PRINTER_ENTRY_ID = "printer_entry_id"
# hass.data key: entry_id -> PopStatusClient / PopKnomiClient
DATA_POPSTATUS = f"{DOMAIN}_popstatus"

# Unit used for every printer temperature. 3D printing works in °C, so that is
# the default even when Home Assistant itself is set to °F.
TEMP_UNIT_CELSIUS = "celsius"
TEMP_UNIT_FAHRENHEIT = "fahrenheit"
TEMP_UNIT_SYSTEM = "system"  # follow Home Assistant's unit system
DEFAULT_TEMPERATURE_UNIT = TEMP_UNIT_CELSIUS

# Config entry layout version (see async_migrate_entry in __init__.py):
# 1.2 keys printer entity unique IDs and the device on the entry ID instead of
# the host; 1.3 drops the space from runout sensor unique IDs; 1.4 keys the
# printer's config entry on its serial number instead of host and port.
CONFIG_ENTRY_VERSION = 1
CONFIG_ENTRY_MINOR_VERSION = 4

DEFAULT_PORT = 80
DEFAULT_REFRESH_INTERVAL = 0  # seconds
DEFAULT_SCAN_INTERVAL = 30  # seconds

def is_popstatus_entry(entry) -> bool:
    """True for a PopStatus config entry (False for a printer)."""
    return entry.data.get(CONF_ENTRY_TYPE) == ENTRY_TYPE_POPSTATUS


def is_popknomi_entry(entry) -> bool:
    """True for a PopKnomi status display entry."""
    return entry.data.get(CONF_ENTRY_TYPE) == ENTRY_TYPE_POPKNOMI


def is_accessory_entry(entry) -> bool:
    """True for a BIQU accessory entry (PopStatus, PopKnomi), not a printer."""
    return entry.data.get(CONF_ENTRY_TYPE) in ACCESSORY_ENTRY_TYPES


def unique_id_prefix(entry) -> str:
    """Prefix of every printer entity's unique ID: the config entry ID.

    Entity IDs used to start with the printer's host, so a new IP address
    (DHCP, or Reconfigure) orphaned every entity. The entry ID never changes.
    """
    return f"{entry.entry_id}_"


def printer_device_identifier(entry) -> tuple[str, str]:
    """Device registry identifier of a printer (stable across IP changes)."""
    return (DOMAIN, entry.entry_id)


def pause_failed_issue_id(entry) -> str:
    """Repair issue raised when Pause at Layer could not pause the print."""
    return f"pause_at_layer_failed_{entry.entry_id}"


def printer_moved_issue_id(entry) -> str:
    """Repair issue: the printer was announced at a new address, not followed."""
    return f"printer_moved_{entry.entry_id}"
