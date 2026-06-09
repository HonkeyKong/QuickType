#!/usr/bin/env python3
from __future__ import annotations

import importlib.util
import pathlib
import sys
from unittest import mock


ROOT = pathlib.Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "org.honkeykong.QuickType.sdPlugin" / "text_inserter.py"

spec = importlib.util.spec_from_file_location("text_inserter", PLUGIN)
text_inserter = importlib.util.module_from_spec(spec)
assert spec.loader is not None
sys.modules["text_inserter"] = text_inserter
spec.loader.exec_module(text_inserter)


def assert_equal(actual, expected):
    if actual != expected:
        raise AssertionError(f"expected {expected!r}, got {actual!r}")


def test_command_argv():
    assert_equal(text_inserter.command_for_backend("wtype", "🔥"), ["wtype", "🔥"])
    assert_equal(
        text_inserter.command_for_backend("xdotool", "🔥"),
        ["xdotool", "type", "--clearmodifiers", "🔥"],
    )
    assert_equal(
        text_inserter.command_for_backend("ydotool", "🔥"),
        ["ydotool", "type", "🔥"],
    )


def test_auto_backend_order():
    completed = mock.Mock(returncode=0, stderr="", stdout="")
    with mock.patch.dict(text_inserter.os.environ, {"XDG_SESSION_TYPE": "x11"}):
        with mock.patch.object(text_inserter.shutil, "which") as which:
            with mock.patch.object(text_inserter.subprocess, "run", return_value=completed) as run:
                which.side_effect = lambda name: "/usr/bin/" + name if name == "xdotool" else None
                used = text_inserter.insert_text("🔥", "auto")

    assert_equal(used, "xdotool")
    assert_equal(
        run.call_args.args[0],
        ["xdotool", "type", "--clearmodifiers", "🔥"],
    )


def test_auto_continues_after_xdotool_on_wayland():
    completed = mock.Mock(returncode=0, stderr="", stdout="")
    with mock.patch.dict(text_inserter.os.environ, {"XDG_SESSION_TYPE": "wayland"}):
        with mock.patch.object(text_inserter.shutil, "which") as which:
            with mock.patch.object(text_inserter.subprocess, "run", return_value=completed) as run:
                which.side_effect = lambda name: "/usr/bin/" + name if name in {"xdotool", "ydotool"} else None
                used = text_inserter.insert_text("abc", "auto")

    assert_equal(used, "ydotool")
    assert_equal(run.call_args_list[0].args[0], ["xdotool", "type", "--clearmodifiers", "abc"])
    assert_equal(run.call_args_list[1].args[0], ["ydotool", "type", "abc"])


def test_auto_prefers_ydotool_clipboard_for_wayland_emoji():
    completed = mock.Mock(returncode=0, stderr="", stdout="")
    copy_process = mock.Mock(returncode=0)
    copy_process.wait.return_value = 0

    with mock.patch.dict(text_inserter.os.environ, {"XDG_SESSION_TYPE": "wayland"}):
        with mock.patch.object(text_inserter.shutil, "which") as which:
            with mock.patch.object(text_inserter.subprocess, "Popen", return_value=copy_process) as popen:
                with mock.patch.object(text_inserter.subprocess, "run", return_value=completed) as run:
                    which.side_effect = (
                        lambda name: "/usr/bin/" + name
                        if name in {"wtype", "xdotool", "ydotool", "wl-copy"}
                        else None
                    )

                    used = text_inserter.insert_text("🔥", "auto")

                    assert_equal(used, "ydotool+wl-copy")
                    assert_equal(popen.call_args.args[0], ["wl-copy", "🔥"])
                    assert_equal(
                        run.call_args.args[0],
                        ["ydotool", "key", "29:1", "47:1", "47:0", "29:0"],
                    )


def test_ydotool_emoji_uses_clipboard_paste():
    completed = mock.Mock(returncode=0, stderr="", stdout="")
    copy_process = mock.Mock(returncode=0)
    copy_process.wait.return_value = 0
    copy_process.stderr.read.return_value = ""
    with mock.patch.object(text_inserter.shutil, "which") as which:
        with mock.patch.object(text_inserter.subprocess, "Popen", return_value=copy_process) as popen:
            with mock.patch.object(text_inserter.subprocess, "run", return_value=completed) as run:
                which.side_effect = lambda name: "/usr/bin/" + name if name in {"ydotool", "wl-copy"} else None
                used = text_inserter.insert_text("🔥", "ydotool")

    assert_equal(used, "ydotool+wl-copy")
    assert_equal(popen.call_args.args[0], ["wl-copy", "🔥"])
    assert_equal(
        run.call_args.args[0],
        ["ydotool", "key", "29:1", "47:1", "47:0", "29:0"],
    )


def test_missing_backend_error():
    with mock.patch.object(text_inserter.shutil, "which", return_value=None):
        try:
            text_inserter.insert_text("🔥", "wtype")
        except text_inserter.PluginError as exc:
            if "No usable text insertion backend found" not in str(exc):
                raise
        else:
            raise AssertionError("expected PluginError")


def main():
    test_command_argv()
    test_auto_backend_order()
    test_auto_continues_after_xdotool_on_wayland()
    test_auto_prefers_ydotool_clipboard_for_wayland_emoji()
    test_ydotool_emoji_uses_clipboard_paste()
    test_missing_backend_error()
    print("backend tests passed")


if __name__ == "__main__":
    main()
