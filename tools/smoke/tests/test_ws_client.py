"""bridge_echo.WsClient on websockets (review U10): a local server stands in for the bridge."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator

import pytest
from websockets.sync.server import Server, ServerConnection, serve

from bridge_echo import WsClient


def _bridge(ws: ServerConnection) -> None:
    """Pings the client, then answers each JSON message with a binary frame and an echo."""
    ws.ping().wait(timeout=2.0)  # an unanswered ping would time out here
    ws.send(json.dumps({"t": "pinged"}))
    for raw in ws:
        msg = json.loads(raw)
        if msg.get("t") == "bye":
            ws.close()
            return
        ws.send(b"\x00\x01")  # binary: the client skips it
        ws.send(json.dumps({"t": "echo", "got": msg}))


@pytest.fixture
def server() -> Iterator[Server]:
    with serve(_bridge, "127.0.0.1", 0) as srv:
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        yield srv
        srv.shutdown()
        thread.join(timeout=2.0)


def _port(srv: Server) -> int:
    port: int = srv.socket.getsockname()[1]
    return port


def test_answers_the_bridges_ping_and_echoes(server: Server) -> None:
    ws = WsClient("127.0.0.1", port=_port(server))
    try:
        assert ws.wait_for("pinged", 2.0) == {"t": "pinged"}
        ws.send({"t": "hello", "v": 1})
        assert ws.recv(2.0) == {"t": "echo", "got": {"t": "hello", "v": 1}}
    finally:
        ws.close()


def test_recv_times_out_with_none(server: Server) -> None:
    ws = WsClient("127.0.0.1", port=_port(server))
    try:
        assert ws.wait_for("pinged", 2.0) is not None
        assert ws.recv(0.05) is None
    finally:
        ws.close()


def test_closed_by_the_bridge_is_a_connection_error(server: Server) -> None:
    ws = WsClient("127.0.0.1", port=_port(server))
    try:
        ws.wait_for("pinged", 2.0)
        ws.send({"t": "bye"})
        with pytest.raises(ConnectionError):
            for _ in range(10):
                ws.recv(1.0)
    finally:
        ws.close()


def test_refused_upgrade_is_a_connection_error(server: Server) -> None:
    with pytest.raises(OSError):
        WsClient("127.0.0.1", port=1)  # nothing listens there
