#!/usr/bin/env python3
"""OpenAction/OpenDeck plugin for inserting text on Linux."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import secrets
import shutil
import socket
import struct
import subprocess
import sys
import time
from dataclasses import dataclass
from typing import Any


DEFAULT_TEXT = "😀"
DEFAULT_BACKEND = "auto"
VALID_BACKENDS = ("auto", "wtype", "xdotool", "ydotool")
BACKEND_ORDER = ("wtype", "xdotool", "ydotool")
LOG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "text_inserter.log")


class PluginError(Exception):
    """Expected user/environment error."""


def command_for_backend(backend: str, text: str) -> list[str]:
    if backend == "wtype":
        return ["wtype", text]
    if backend == "xdotool":
        return ["xdotool", "type", "--clearmodifiers", text]
    if backend == "ydotool":
        return ["ydotool", "type", text]
    raise PluginError(f"Unsupported backend '{backend}'.")


def text_needs_clipboard_paste(text: str) -> bool:
    return any(ord(character) > 0x7F for character in text)


def paste_text_with_ydotool(text: str) -> None:
    if shutil.which("wl-copy") is None:
        raise PluginError(
            "ydotool cannot reliably type emoji/non-ASCII text directly on this "
            "desktop. Install wl-clipboard so the plugin can use wl-copy plus "
            "ydotool Ctrl+V."
        )

    copy_process = subprocess.Popen(
        ["wl-copy", text],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        copy_process.wait(timeout=0.5)
    except subprocess.TimeoutExpired:
        pass
    else:
        if copy_process.returncode != 0:
            detail = (copy_process.stderr.read() if copy_process.stderr else "").strip()
            raise PluginError("wl-copy failed" + (f" ({detail})" if detail else ""))

    time.sleep(0.1)

    paste_result = subprocess.run(
        ["ydotool", "key", "29:1", "47:1", "47:0", "29:0"],
        check=False,
        capture_output=True,
        text=True,
        timeout=5,
    )
    if paste_result.returncode != 0:
        detail = (paste_result.stderr or paste_result.stdout or "").strip()
        raise PluginError(
            "ydotool paste shortcut failed"
            + (f" ({detail})" if detail else "")
        )


def available_backend(backend: str) -> bool:
    return shutil.which(backend) is not None


def auto_backend_order(text: str) -> tuple[str, ...]:
    wayland_session = os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland"
    if wayland_session and text_needs_clipboard_paste(text):
        return ("ydotool", "wtype", "xdotool")
    return BACKEND_ORDER


def insert_text(text: str, backend: str = DEFAULT_BACKEND) -> str:
    if not isinstance(text, str):
        raise PluginError("Configured text must be a string.")
    if not text:
        return "none"
    if backend not in VALID_BACKENDS:
        raise PluginError(
            f"Unsupported backend '{backend}'. Expected one of: {', '.join(VALID_BACKENDS)}."
        )

    candidates = auto_backend_order(text) if backend == "auto" else (backend,)
    missing: list[str] = []
    failures: list[str] = []
    wayland_session = os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland"

    for candidate in candidates:
        if not available_backend(candidate):
            missing.append(candidate)
            continue

        if candidate == "ydotool" and text_needs_clipboard_paste(text):
            try:
                paste_text_with_ydotool(text)
            except PluginError as exc:
                failures.append(f"{candidate}: {exc}")
                continue
            return "ydotool+wl-copy"

        command = command_for_backend(candidate, text)
        try:
            completed = subprocess.run(
                command,
                check=False,
                capture_output=True,
                text=True,
                timeout=5,
            )
        except OSError as exc:
            failures.append(f"{candidate}: {exc}")
            continue
        except subprocess.TimeoutExpired:
            failures.append(f"{candidate}: command timed out")
            continue

        if completed.returncode == 0 and not (
            backend == "auto" and candidate == "xdotool" and wayland_session
        ):
            return candidate

        if completed.returncode == 0:
            failures.append(
                "xdotool: exited 0, but auto is continuing because this is a "
                "Wayland session and xdotool only controls X11/XWayland windows"
            )
            continue

        detail = (completed.stderr or completed.stdout or "").strip()
        failures.append(
            f"{candidate}: exited {completed.returncode}"
            + (f" ({detail})" if detail else "")
        )

    if missing and not failures:
        raise PluginError(
            "No usable text insertion backend found. Install one of: "
            + ", ".join(candidates)
            + "."
        )

    parts = []
    if missing:
        parts.append("missing commands: " + ", ".join(missing))
    if failures:
        parts.append("failed commands: " + "; ".join(failures))
    raise PluginError("Could not insert text; " + " | ".join(parts))


@dataclass
class OpenActionArgs:
    port: int
    plugin_uuid: str
    register_event: str
    info: str | None


class WebSocketClient:
    def __init__(self, port: int):
        self.port = port
        self.sock: socket.socket | None = None

    def connect(self) -> None:
        sock = socket.create_connection(("127.0.0.1", self.port), timeout=10)
        key = base64.b64encode(secrets.token_bytes(16)).decode("ascii")
        request = (
            "GET / HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{self.port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n"
            "\r\n"
        )
        sock.sendall(request.encode("ascii"))
        response = self._read_http_response(sock)
        if b" 101 " not in response.split(b"\r\n", 1)[0]:
            raise PluginError("OpenAction WebSocket handshake failed.")

        expected_accept = base64.b64encode(
            hashlib.sha1(
                (key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")
            ).digest()
        )
        if expected_accept not in response:
            raise PluginError("OpenAction WebSocket handshake returned an invalid key.")

        sock.settimeout(None)
        self.sock = sock

    def _read_http_response(self, sock: socket.socket) -> bytes:
        chunks: list[bytes] = []
        while b"\r\n\r\n" not in b"".join(chunks):
            chunk = sock.recv(4096)
            if not chunk:
                raise PluginError("OpenAction WebSocket closed during handshake.")
            chunks.append(chunk)
        return b"".join(chunks)

    def send_json(self, payload: dict[str, Any]) -> None:
        self.send_text(json.dumps(payload, separators=(",", ":")))

    def send_text(self, message: str) -> None:
        if self.sock is None:
            raise PluginError("WebSocket is not connected.")
        data = message.encode("utf-8")
        header = bytearray([0x81])
        if len(data) < 126:
            header.append(0x80 | len(data))
        elif len(data) < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", len(data)))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", len(data)))

        mask = secrets.token_bytes(4)
        masked = bytes(byte ^ mask[index % 4] for index, byte in enumerate(data))
        self.sock.sendall(bytes(header) + mask + masked)

    def receive_text(self) -> str | None:
        if self.sock is None:
            raise PluginError("WebSocket is not connected.")

        first = self._recv_exact(1)
        second = self._recv_exact(1)
        opcode = first[0] & 0x0F
        masked = bool(second[0] & 0x80)
        length = second[0] & 0x7F
        if length == 126:
            length = struct.unpack("!H", self._recv_exact(2))[0]
        elif length == 127:
            length = struct.unpack("!Q", self._recv_exact(8))[0]

        mask = self._recv_exact(4) if masked else b""
        payload = self._recv_exact(length) if length else b""
        if masked:
            payload = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))

        if opcode == 0x8:
            return None
        if opcode == 0x9:
            self._send_control(0xA, payload)
            return ""
        if opcode == 0xA:
            return ""
        if opcode != 0x1:
            return ""
        return payload.decode("utf-8")

    def _send_control(self, opcode: int, payload: bytes) -> None:
        if self.sock is None:
            return
        if len(payload) > 125:
            payload = payload[:125]
        mask = secrets.token_bytes(4)
        masked = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
        self.sock.sendall(bytes([0x80 | opcode, 0x80 | len(payload)]) + mask + masked)

    def _recv_exact(self, length: int) -> bytes:
        if self.sock is None:
            raise PluginError("WebSocket is not connected.")
        data = bytearray()
        while len(data) < length:
            chunk = self.sock.recv(length - len(data))
            if not chunk:
                raise PluginError("OpenAction WebSocket closed unexpectedly.")
            data.extend(chunk)
        return bytes(data)

    def close(self) -> None:
        if self.sock is not None:
            self.sock.close()
            self.sock = None


class QuickTypePlugin:
    def __init__(self, client: WebSocketClient, args: OpenActionArgs):
        self.client = client
        self.args = args
        self.settings_by_context: dict[str, dict[str, Any]] = {}

    def run(self) -> None:
        self.client.connect()
        self.client.send_json({"event": self.args.register_event, "uuid": self.args.plugin_uuid})
        self.log(f"QuickType registered as {self.args.plugin_uuid}")

        while True:
            raw = self.client.receive_text()
            if raw is None:
                break
            if not raw:
                continue
            try:
                event = json.loads(raw)
            except json.JSONDecodeError as exc:
                self.log(f"Could not decode OpenAction event: {exc}", error=True)
                continue
            self.handle_event(event)

    def handle_event(self, event: dict[str, Any]) -> None:
        event_name = event.get("event")
        context = event.get("context")

        if event_name == "willAppear" and isinstance(context, str):
            payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
            settings = payload.get("settings") if isinstance(payload.get("settings"), dict) else {}
            self.settings_by_context[context] = settings
            self.client.send_json({"event": "getSettings", "context": context})
            return

        if event_name == "didReceiveSettings" and isinstance(context, str):
            payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
            settings = payload.get("settings") if isinstance(payload.get("settings"), dict) else {}
            self.settings_by_context[context] = settings
            return

        if event_name != "keyDown":
            return

        payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
        settings = payload.get("settings") if isinstance(payload.get("settings"), dict) else {}
        if not settings and isinstance(context, str):
            settings = self.settings_by_context.get(context, {})
        text = settings.get("text", DEFAULT_TEXT)
        backend = settings.get("backend", DEFAULT_BACKEND)

        try:
            used_backend = insert_text(text, backend)
        except PluginError as exc:
            self.log(str(exc), error=True)
            if isinstance(context, str):
                self.client.send_json({"event": "showAlert", "context": context})
            return

        self.log(f"Inserted configured text with backend: {used_backend}")
        if isinstance(context, str):
            self.client.send_json({"event": "showOk", "context": context})

    def log(self, message: str, *, error: bool = False) -> None:
        prefix = "QuickType error: " if error else "QuickType: "
        full_message = prefix + message
        print(full_message, file=sys.stderr, flush=True)
        write_file_log(full_message)
        try:
            self.client.send_json(
                {"event": "logMessage", "payload": {"message": full_message}}
            )
        except Exception:
            pass


def parse_openaction_args(argv: list[str]) -> OpenActionArgs:
    parser = argparse.ArgumentParser(description="QuickType OpenAction plugin")
    parser.add_argument("-port", type=int, required=True)
    parser.add_argument("-pluginUUID", required=True)
    parser.add_argument("-registerEvent", required=True)
    parser.add_argument("-info")
    ns = parser.parse_args(argv)
    return OpenActionArgs(
        port=ns.port,
        plugin_uuid=ns.pluginUUID,
        register_event=ns.registerEvent,
        info=ns.info,
    )


def main(argv: list[str]) -> int:
    write_file_log("QuickType process starting: " + " ".join(argv))
    try:
        args = parse_openaction_args(argv)
        QuickTypePlugin(WebSocketClient(args.port), args).run()
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        message = f"QuickType fatal error: {exc}"
        print(message, file=sys.stderr, flush=True)
        write_file_log(message)
        return 1
    return 0


def write_file_log(message: str) -> None:
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as log_file:
            log_file.write(message + "\n")
    except OSError:
        pass


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
