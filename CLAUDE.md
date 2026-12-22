# CLAUDE.md — ha-snapmaker-u1

Home Assistant custom integration for the Snapmaker U1 3D printer (Klipper/Moonraker), distributed via HACS. Python.

## Layout

- `custom_components/snapmaker_u1/` — the integration code
- `tests/` — pytest suite (~300 tests)
- `docs/` — documentation
- `brand/` — integration icon/logo assets
- `.github/workflows/` — CI: hassfest, HACS validation, pytest

## Running tests

- `pytest` from the repo root (config in `pytest.ini`: `testpaths = tests`, `asyncio_mode = auto`)

## Compatibility

- Minimum Home Assistant version is declared in `hacs.json` — keep it there. hassfest rejects a minimum version in the manifest.
- The minimum is the Home Assistant version CI tests (the `homeassistant==` pin in `tests/requirements.txt`); `tests/test_manifest.py` enforces that they match. Bump both together, deliberately. Don't add compatibility shims for older releases.

## Hard rules (learned the hard way — do not regress)

- Never list `aiohttp` in the manifest requirements; it ships with Home Assistant and hassfest rejects it.
- Keep the `stream` dependency declared in the manifest so the RTSP camera works on installs without `default_config`.
- A rejected API key (HTTP 401 from Moonraker) raises `ConfigEntryAuthFailed` at setup and during fallback polling, and the reauth flow asks for a new key. HTTP 403 stays an ordinary error — Moonraker uses it for problems a new key cannot fix.
- Entity commands (button/number/switch/select) raise `HomeAssistantError` when a printer command fails or the printer is not connected. Never log-and-report-success. Update entity state only after the command succeeds.
- Snapmaker-only Klipper objects (machine state, defect detection, RFID, feeders, cavity fan, print preferences) are parsed in `pysnapmaker/snapmaker_status.py` (bed mesh, timelapse, tangle factor, host load, cloud downloads in `pysnapmaker/extras_status.py`), not in the already-large `client.py`; their entities live in `definitions_firmware.py` and `firmware_controls.py`.
- `tests/test_platform_setup.py` runs every platform's `async_setup_entry` against a fully featured U1 and reads every entity's state; add new objects to its `OBJECTS`/`STATUS` when adding entities.
- Integration services do the same through `_run_command` in `__init__.py`: `ValueError` becomes `ServiceValidationError`, anything else `HomeAssistantError`.
- Printer entity unique IDs and the device identifier use the config entry ID (`unique_id_prefix`, `printer_device_identifier` in `const.py`), never the host: a new IP address must not orphan entities. Entries older than 1.2 are migrated in `async_migrate_entry`.
- A printer's *config entry* unique ID is its serial number (1.4 migration; learnt at setup if unknown), so the same printer can't be added twice and a dismissed discovery stays dismissed after an IP change. `snapmaker_u1_<host>_<port>` is only a fallback for a printer that reports no serial. A printer with an API key announced at a new address is not followed: it raises the fixable `printer_moved` repair issue (`repairs.py`).
- Config flows that change a loaded entry save with `_async_update_and_finish`, not `async_update_reload_and_abort`: the entry's update listener already reloads it, and Home Assistant stops allowing the double reload in 2026.12.
- Set a nozzle temperature with `SET_HEATER_TEMPERATURE HEATER=extruderN`; `T<n>` physically changes tools on the U1.

## Conventions

- Conventional commit prefixes (`fix:`, `docs:`, `chore:`) with a detailed body explaining *why*, not just what.
- Work lands through pull requests; bump the integration version in the manifest when behavior changes.
- Fixes that also apply to sibling printer integrations (e.g. ha-bambulab) are worth porting — several 1.17.0 fixes came from there.
