"""Minimal HA websocket client (standard library only) for Lovelace calls."""

from __future__ import annotations

import base64
import json
import os
import socket
import struct
import urllib.parse

DASHBOARD_URL_PATH = "alpha-ems"
BROKEN_CARD = {"type": "custom:alpha-ems-e2e-broken-card"}


class WebSocket:
    """Just enough RFC 6455 for HA's JSON websocket API (text frames, no fragments)."""

    def __init__(self, base_url: str, timeout: float = 30) -> None:
        parts = urllib.parse.urlsplit(base_url)
        self._sock = socket.create_connection((parts.hostname, parts.port), timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        self._sock.sendall(
            (
                f"GET /api/websocket HTTP/1.1\r\nHost: {parts.netloc}\r\n"
                "Upgrade: websocket\r\nConnection: Upgrade\r\n"
                f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
            ).encode()
        )
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = self._sock.recv(1)
            if not chunk:
                raise ConnectionError("websocket handshake failed")
            head += chunk
        if b" 101 " not in head.split(b"\r\n", 1)[0]:
            raise ConnectionError("websocket upgrade refused")
        self._next_id = 0

    def _read(self, size: int) -> bytes:
        data = b""
        while len(data) < size:
            chunk = self._sock.recv(size - len(data))
            if not chunk:
                raise ConnectionError("websocket closed")
            data += chunk
        return data

    def send(self, message: dict) -> None:
        self._send_frame(0x81, json.dumps(message).encode())

    def _send_frame(self, first_byte: int, payload: bytes) -> None:
        header = bytes([first_byte])
        if len(payload) < 126:
            header += bytes([0x80 | len(payload)])
        elif len(payload) < 65536:
            header += bytes([0x80 | 126]) + struct.pack(">H", len(payload))
        else:
            header += bytes([0x80 | 127]) + struct.pack(">Q", len(payload))
        mask = os.urandom(4)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self._sock.sendall(header + mask + masked)

    def receive(self) -> dict:
        while True:
            first, second = self._read(2)
            size = second & 0x7F
            if size == 126:
                size = struct.unpack(">H", self._read(2))[0]
            elif size == 127:
                size = struct.unpack(">Q", self._read(8))[0]
            payload = self._read(size)
            if first & 0x0F == 0x1:
                return json.loads(payload)
            if first & 0x0F == 0x9:  # ping: answer, or HA drops the idle client
                self._send_frame(0x8A, payload)
            if first & 0x0F == 0x8:
                raise ConnectionError("websocket closed by server")

    def command(self, message: dict) -> dict:
        self._next_id += 1
        self.send({**message, "id": self._next_id})
        while (reply := self.receive()).get("id") != self._next_id:
            pass
        if not reply.get("success", False):
            raise RuntimeError(f"{message['type']} failed: {reply.get('error')}")
        return reply.get("result")

    def close(self) -> None:
        self._sock.close()


def connect(base_url: str, access_token: str) -> WebSocket:
    ws = WebSocket(base_url)
    ws.receive()  # auth_required
    ws.send({"type": "auth", "access_token": access_token})
    if ws.receive().get("type") != "auth_ok":
        ws.close()
        raise PermissionError("websocket authentication failed")
    return ws


def get_config(ws: WebSocket, url_path: str = DASHBOARD_URL_PATH) -> dict:
    return ws.command({"type": "lovelace/config", "url_path": url_path, "force": True})


def view_paths(config: dict) -> list[str]:
    """URL segment per view: its ``path``, else its index."""
    return [str(v.get("path", i)) for i, v in enumerate(config.get("views", []))]


def add_broken_card(config: dict) -> dict:
    """Copy of ``config`` with one invalid-type card appended to the first view."""
    out = json.loads(json.dumps(config))
    views = out.setdefault("views", [{"title": "E2E"}])
    view = views[0]
    if "sections" in view:
        view["sections"].append({"type": "grid", "cards": [dict(BROKEN_CARD)]})
    else:
        view.setdefault("cards", []).append(dict(BROKEN_CARD))
    return out


def inject_broken_card(base_url: str, access_token: str) -> None:
    """Add one card of an invalid type to the managed dashboard via the Lovelace API."""
    ws = connect(base_url, access_token)
    try:
        config = add_broken_card(get_config(ws))
        ws.command(
            {
                "type": "lovelace/config/save",
                "url_path": DASHBOARD_URL_PATH,
                "config": config,
            }
        )
    finally:
        ws.close()


def set_language(base_url: str, access_token: str, language: str) -> None:
    """Set Home Assistant's own language (the dashboard titles follow it) and the
    user's frontend language (the rest of the UI)."""
    ws = connect(base_url, access_token)
    try:
        ws.command({"type": "config/core/update", "language": language})
        ws.command(
            {
                "type": "frontend/set_user_data",
                "key": "language",
                "value": {"language": language, "number_format": "language"},
            }
        )
    finally:
        ws.close()
