"""camera.start_monitor wakes the stock firmware camera (issue #56).

Moonraker only accepts it over the WebSocket, so the client sends it there.
"""
import json
from unittest.mock import AsyncMock, MagicMock

import pytest

from pysnapmaker import SnapmakerClient


async def test_start_camera_monitor_sends_jsonrpc_over_websocket():
    client = SnapmakerClient("192.0.2.10", 80)
    ws = MagicMock(closed=False)
    ws.send_str = AsyncMock()
    client._ws = ws

    await client.start_camera_monitor()

    payload = json.loads(ws.send_str.await_args.args[0])
    assert payload["jsonrpc"] == "2.0"
    assert payload["method"] == "camera.start_monitor"
    # Snapmaker's repeater needs its own req_id (it logs an error without one)
    assert payload["params"] == {"domain": "lan", "interval": 0, "req_id": payload["id"]}
    assert isinstance(payload["id"], int)


@pytest.mark.parametrize("closed", [None, True])
async def test_start_camera_monitor_without_websocket_raises(closed):
    client = SnapmakerClient("192.0.2.10", 80)
    client._ws = None if closed is None else MagicMock(closed=True)

    with pytest.raises(ConnectionError):
        await client.start_camera_monitor()
