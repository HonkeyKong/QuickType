#!/usr/bin/env python3
from __future__ import annotations

import base64
import hashlib
import json
import pathlib
import socket
import struct
import subprocess
import sys
import threading
from unittest import mock


ROOT = pathlib.Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "org.honkeykong.iextinserter.sdPlugin" / "text_inserter.py"


def recv_exact(conn: socket.socket, length: int) -> bytes:
    data = bytearray()
    while len(data) < length:
        chunk = conn.recv(length - len(data))
        if not chunk:
            raise RuntimeError("socket closed")
        data.extend(chunk)
    return bytes(data)


def read_frame(conn: socket.socket) -> dict:
    first = recv_exact(conn, 1)[0]
    second = recv_exact(conn, 1)[0]
    opcode = first & 0x0F
    if opcode == 0x8:
        return {"event": "closed"}
    length = second & 0x7F
    if length == 126:
        length = struct.unpack("!H", recv_exact(conn, 2))[0]
    elif length == 127:
        length = struct.unpack("!Q", recv_exact(conn, 8))[0]
    mask = recv_exact(conn, 4) if second & 0x80 else b""
    payload = recv_exact(conn, length) if length else b""
    if mask:
        payload = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
    return json.loads(payload.decode("utf-8"))


def send_frame(conn: socket.socket, payload: dict) -> None:
    data = json.dumps(payload).encode("utf-8")
    header = bytearray([0x81])
    if len(data) < 126:
        header.append(len(data))
    elif len(data) < 65536:
        header.append(126)
        header.extend(struct.pack("!H", len(data)))
    else:
        header.append(127)
        header.extend(struct.pack("!Q", len(data)))
    conn.sendall(bytes(header) + data)


def server(sock: socket.socket, received: list[dict]) -> None:
    conn, _ = sock.accept()
    with conn:
        request = b""
        while b"\r\n\r\n" not in request:
            request += conn.recv(4096)
        key_line = next(
            line for line in request.split(b"\r\n") if line.lower().startswith(b"sec-websocket-key:")
        )
        key = key_line.split(b":", 1)[1].strip().decode("ascii")
        accept = base64.b64encode(
            hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")).digest()
        )
        conn.sendall(
            b"HTTP/1.1 101 Switching Protocols\r\n"
            b"Upgrade: websocket\r\n"
            b"Connection: Upgrade\r\n"
            b"Sec-WebSocket-Accept: " + accept + b"\r\n\r\n"
        )
        received.append(read_frame(conn))
        send_frame(
            conn,
            {
                "event": "keyDown",
                "context": "ctx-1",
                "payload": {"settings": {"text": "🔥", "backend": "wtype"}},
            },
        )
        for _ in range(3):
            received.append(read_frame(conn))


def main() -> int:
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    port = listener.getsockname()[1]
    received: list[dict] = []
    thread = threading.Thread(target=server, args=(listener, received), daemon=True)
    thread.start()

    command = [
        str(PLUGIN),
        "-port",
        str(port),
        "-pluginUUID",
        "org.honkeykong.QuickType",
        "-registerEvent",
        "registerPlugin",
        "-info",
        "{}",
    ]
    with mock.patch("subprocess.run"):
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        thread.join(timeout=5)
        process.terminate()
        process.wait(timeout=5)
    finally:
        listener.close()
        if process.poll() is None:
            process.kill()

    if not received or received[0] != {
        "event": "registerPlugin",
        "uuid": "org.honkeykong.QuickType",
    }:
        raise AssertionError(f"unexpected registration: {received!r}")

    print("openaction smoke test connected and registered")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
