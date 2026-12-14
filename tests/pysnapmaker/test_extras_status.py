"""Bed mesh, timelapse, tangle factor, host load, storage and cloud downloads."""
from unittest.mock import AsyncMock, MagicMock

import pytest

from pysnapmaker import SnapmakerAuthError, SnapmakerClient
from pysnapmaker import extras_status as ex
from pysnapmaker.models import HostStats, SnapmakerPrinterData, Webcam


@pytest.fixture
def data():
    return SnapmakerPrinterData()


# --- parsers ------------------------------------------------------------------------


def test_bed_mesh(data):
    ex.update_bed_mesh(data, {"profile_name": "default", "mesh_matrix": [[0.12, -0.03], [0.05, 0.31]]})

    assert data.bed_mesh.profile == "default"
    assert data.bed_mesh.range == 0.34
    assert data.bed_mesh.points == 4


def test_no_mesh_loaded(data):
    # Klipper's status before a mesh is loaded
    ex.update_bed_mesh(data, {"profile_name": "", "mesh_matrix": [[]]})

    assert (data.bed_mesh.profile, data.bed_mesh.range, data.bed_mesh.points) == (None, None, 0)


def test_timelapse(data):
    ex.update_timelapse(data, {"is_active": True})

    assert data.timelapse_recording is True


@pytest.mark.parametrize(
    ("name", "index"),
    [
        ("filament_entangle_detect e0_filament", 0),
        ("filament_entangle_detect e3_filament", 3),
        ("filament_entangle_detect other", None),
        ("filament_motion_sensor e0_filament", None),
    ],
)
def test_tangle_sensor_index(name, index):
    assert ex.tangle_sensor_index(name) == index


def test_tangle_factor(data):
    ex.update_tangle_factor(data, 2, {"detect_factor": 1.5})
    ex.update_tangle_factor(data, 2, {"detect_factor": None})

    assert data.tangle_factors == {2: 1.5}


def test_host_load():
    host = HostStats()
    params = [{"system_cpu_usage": {"cpu": 12.6, "cpu0": 30.0}, "system_memory": {"total": 1000, "available": 600, "used": 400}}]

    assert ex.update_host_load(host, params)
    assert (host.cpu_usage, host.memory_usage) == (13.0, 40.0)
    assert not ex.update_host_load(host, params)


def test_host_load_ignores_missing_values():
    host = HostStats()

    assert not ex.update_host_load(host, [{"system_memory": {"total": 0, "used": 0}}])
    assert not ex.update_host_load(host, [])


def test_userdata_space():
    host = HostStats()

    assert ex.update_userdata_space(host, {"state": "success", "free_space": 2048, "total_space": 4096, "units": "MiB"})
    assert (host.storage_free, host.storage_total) == (2048 * 1024 * 1024, 4096 * 1024 * 1024)
    assert not ex.update_userdata_space(host, {"state": "error"})
    assert not ex.update_userdata_space(host, {"free_space": 1, "total_space": 0})


def test_cloud_download_progress(data):
    ex.update_cloud_download(data, [{"state": "downloading", "percent": 40, "path": "a.gcode", "auto_start": True}])
    ex.update_cloud_download(data, [{"state": "ready", "auto_start": True}])

    download = data.cloud_download
    assert (download.state, download.percent, download.path, download.auto_start) == ("ready", 100, "a.gcode", True)


def test_cloud_download_error(data):
    ex.update_cloud_download(data, [{"state": "check_error", "message": "checksum error", "path": "b.gcode"}])

    assert data.cloud_download.message == "checksum error"
    assert data.cloud_download.percent is None


def test_unreadable_cloud_event_is_ignored(data):
    ex.update_cloud_download(data, [{"percent": 3}])

    assert data.cloud_download is None


# --- client -----------------------------------------------------------------------------


@pytest.fixture
def client():
    client = SnapmakerClient("192.0.2.10", 80)
    client._get = AsyncMock()
    client._post = AsyncMock(return_value={})
    client.execute_gcode = AsyncMock()
    return client


async def _discover(client, objects):
    client._get.return_value = {"result": {"objects": objects}}
    await client._discover_dynamic_objects()


async def test_new_objects_are_subscribed(client):
    await _discover(client, ["bed_mesh", "timelapse", "filament_entangle_detect e1_filament", "extruder"])

    fields = client._object_fields()
    assert fields["bed_mesh"] == ["profile_name", "mesh_matrix", "profiles"]
    assert fields["timelapse"] is None
    assert "filament_entangle_detect e1_filament" in fields
    assert client.has_tangle_sensor(1)
    assert not client.has_tangle_sensor(0)


async def test_tangle_factor_status_and_command(client):
    await _discover(client, ["filament_entangle_detect e1_filament"])
    await client._process_status({"filament_entangle_detect e1_filament": {"detect_factor": 2.0}})

    await client.set_tangle_factor(1, 1.25)

    assert client.data.tangle_factors == {1: 2.0}
    client.execute_gcode.assert_awaited_once_with(
        "SET_FILAMENT_ENTANGLE_DETECT_FACTOR SENSOR=e1_filament DETECT_FACTOR=1.25"
    )


@pytest.mark.parametrize(("index", "factor"), [(0, 1.0), (1, 0.4), (1, 6.0)])
async def test_bad_tangle_factor_is_refused(client, index, factor):
    await _discover(client, ["filament_entangle_detect e1_filament"])

    with pytest.raises(ValueError):
        await client.set_tangle_factor(index, factor)


async def test_host_load_is_passed_on_at_most_every_30_seconds(client, monkeypatch):
    callback = AsyncMock()
    client.register_callback(callback)
    now = [1000.0]
    monkeypatch.setattr("pysnapmaker.client.time.monotonic", lambda: now[0])

    async def report(cpu):
        await client._handle_ws_message(
            {"method": "notify_proc_stat_update", "params": [{"cpu_temp": 50.0, "system_cpu_usage": {"cpu": cpu}}]}
        )

    await report(10)  # first: the temperature is new
    now[0] += 5
    await report(20)  # load changed, too soon
    now[0] += 30
    await report(30)

    assert callback.await_count == 2
    assert client.data.host.cpu_usage == 30.0


async def test_cloud_download_notification(client):
    callback = AsyncMock()
    client.register_callback(callback)

    await client._handle_ws_message(
        {"method": "notify_file_pull_progress", "params": [{"state": "downloading", "percent": 10, "path": "x.gcode"}]}
    )

    assert client.data.cloud_download.percent == 10
    callback.assert_awaited_once()


async def test_storage_from_snapmakers_call(client):
    client._post.return_value = {"result": {"state": "success", "free_space": 10, "total_space": 20}}

    await client.fetch_host_stats()
    await client.fetch_host_stats()

    assert client.data.host.storage_free == 10 * 1024 * 1024
    client._get.assert_not_awaited()  # no file list


async def test_storage_falls_back_to_the_file_list_once(client):
    import aiohttp

    client._post.side_effect = aiohttp.ClientResponseError(MagicMock(), (), status=404)
    client._get.return_value = {"result": {"disk_usage": {"free": 5, "total": 9}}}

    await client.fetch_host_stats()
    await client.fetch_host_stats()

    assert client.data.host.storage_free == 5
    client._post.assert_awaited_once()


async def test_storage_call_passes_on_a_rejected_key(client):
    client._post.side_effect = SnapmakerAuthError("401")

    with pytest.raises(SnapmakerAuthError):
        await client.fetch_host_stats()


async def test_removed_cameras_reload_to_the_default(client):
    client._webcams = [Webcam("USB", "/s", "/m", primary=True)]
    reload = MagicMock()
    client.register_objects_changed_callback(reload)
    client._get.return_value = {"result": {"webcams": []}}

    await client._check_webcams_changed()

    reload.assert_called_once()
    assert client._webcams == []
    # Not the removed camera's URLs
    assert client.webcams[0].stream_url == "http://192.0.2.10/webcam/stream.mjpg"


async def test_busy_printer_tries_the_storage_call_again(client):
    import aiohttp

    client._get.return_value = {"result": {"disk_usage": {"free": 5, "total": 9}}}
    client._post.side_effect = [
        aiohttp.ClientResponseError(MagicMock(), (), status=503),
        {"result": {"state": "success", "free_space": 1, "total_space": 2}},
    ]

    await client.fetch_host_stats()
    assert client.data.host.storage_free == 5
    await client.fetch_host_stats()
    assert client.data.host.storage_free == 1024 * 1024


async def test_load_change_after_the_window_is_still_passed_on(client, monkeypatch):
    callback = AsyncMock()
    client.register_callback(callback)
    now = [1000.0]
    monkeypatch.setattr("pysnapmaker.client.time.monotonic", lambda: now[0])

    async def report(cpu):
        await client._handle_ws_message(
            {"method": "notify_proc_stat_update", "params": [{"system_cpu_usage": {"cpu": cpu}}]}
        )

    await report(10)  # passed on
    now[0] += 5
    await report(20)  # too soon
    now[0] += 30
    await report(20)  # unchanged since the last message, but not yet passed on

    assert callback.await_count == 2
