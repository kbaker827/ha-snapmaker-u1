"""Checks on manifest.json and hacs.json.

The camera offers an RTSP stream (Extended Firmware) through Home Assistant's
``stream`` component. Without ``stream`` as a dependency, installs that don't
use ``default_config:`` fail with "does not support play stream service".
"""
import json
import os

REPO_ROOT = os.path.join(os.path.dirname(__file__), "..")
MANIFEST_PATH = os.path.join(REPO_ROOT, "custom_components", "snapmaker_u1", "manifest.json")
HACS_PATH = os.path.join(REPO_ROOT, "hacs.json")


def _load(path: str) -> dict:
    with open(path, encoding="utf-8") as file:
        return json.load(file)


def test_manifest_declares_stream_dependency_for_rtsp_camera():
    assert "stream" in _load(MANIFEST_PATH)["dependencies"]


def test_manifest_dependencies_are_sorted_and_unique():
    dependencies = _load(MANIFEST_PATH)["dependencies"]

    assert dependencies == sorted(set(dependencies))


def test_manifest_has_no_keys_hassfest_rejects():
    # hassfest's custom integration schema has no "homeassistant" key; the
    # minimum Home Assistant version belongs in hacs.json.
    assert "homeassistant" not in _load(MANIFEST_PATH)


def test_manifest_keys_are_in_hassfest_order():
    keys = list(_load(MANIFEST_PATH))

    assert keys[:2] == ["domain", "name"]
    assert keys[2:] == sorted(keys[2:])


def test_manifest_links_issue_tracker_for_hacs():
    assert _load(MANIFEST_PATH)["issue_tracker"].endswith("/issues")


def test_hacs_declares_minimum_home_assistant_version():
    assert _load(HACS_PATH)["homeassistant"]


def test_manifest_does_not_list_home_assistant_core_requirements():
    # hassfest rejects requirements Home Assistant already ships with.
    requirements = _load(MANIFEST_PATH)["requirements"]

    assert not [r for r in requirements if r.split(">")[0].split("=")[0] == "aiohttp"]


def test_manifest_discovers_u1_over_mdns():
    # Snapmaker's Moonraker advertises _snapmaker._tcp with machine_type
    # "Snapmaker U1"; hassfest wants matcher values in lower case.
    assert _load(MANIFEST_PATH)["zeroconf"] == [
        {
            "type": "_snapmaker._tcp.local.",
            "properties": {"machine_type": "snapmaker u1*"},
        }
    ]


def test_hacs_minimum_is_the_home_assistant_version_ci_tests():
    # The minimum used to be 2024.1 while CI only ever ran the pinned release,
    # so nothing checked that the declared minimum worked. Bump both together.
    requirements = os.path.join(REPO_ROOT, "tests", "requirements.txt")
    with open(requirements, encoding="utf-8") as file:
        pins = [
            line.split("#", 1)[0].strip()
            for line in file
            if line.startswith("homeassistant==")
        ]

    assert pins == [f"homeassistant=={_load(HACS_PATH)['homeassistant']}"]


def test_manifest_names_an_owner_type_and_logger():
    manifest = _load(MANIFEST_PATH)

    assert manifest["codeowners"] == ["@kbaker827"]
    # One config entry per printer (or accessory), each a single device
    assert manifest["integration_type"] == "device"
    # The bundled Moonraker client logs under its own namespace
    assert manifest["loggers"] == ["custom_components.snapmaker_u1.pysnapmaker"]
