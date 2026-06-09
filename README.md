# QuickType for OpenDeck

Linux-focused OpenAction/OpenDeck plugin for inserting configured text into the currently focused application. The primary use case is assigning emoji to Stream Deck/OpenDeck buttons.

## Contents

- `org.honkeykong.QuickType.sdPlugin/manifest.json` - OpenAction/Stream Deck-compatible plugin manifest
- `org.honkeykong.QuickType.sdPlugin/text_inserter.py` - plugin runtime
- `org.honkeykong.QuickType.sdPlugin/pi/insert_text.html` - property inspector UI
- `tests/test_backend.py` - backend command selection tests

## Install in OpenDeck on Linux

1. Install at least one text injection backend:
   - Wayland wlroots compositors: `wtype`
   - X11: `xdotool`
   - GNOME/KDE Wayland fallback: `ydotool`, `ydotoold`, and `wl-clipboard`
2. Make the plugin script executable:
   ```bash
   chmod +x org.honkeykong.QuickType.sdPlugin/text_inserter.py
   ```
3. Open OpenDeck settings and click **Open config directory**.
4. Copy or symlink `org.honkeykong.QuickType.sdPlugin` into the `plugins` directory inside that config directory.
5. Restart OpenDeck.
6. Add **QuickType** -> **Insert Text** to a key.
7. Configure `text` and `backend` in the property inspector.

Acceptance test:

1. Set `text` to `🔥`.
2. Set `backend` to `auto`, or choose the backend that matches your session.
3. Focus a text editor.
4. Press the configured key.
5. The focused editor should receive `🔥`.

## Backend behavior

`auto` tries these commands in order:

1. `wtype <text>`
2. `xdotool type --clearmodifiers <text>`
3. `ydotool type <text>`

The plugin uses argv arrays through `subprocess.run(...)` and does not use `shell=True`.

On GNOME Wayland, emoji/non-ASCII text uses a practical `ydotool` fallback:

1. `wl-copy` receives the configured text on stdin.
2. `ydotool key 29:1 47:1 47:0 29:0` sends Ctrl+V.

If no backend command is installed, or a backend fails, the plugin logs a clear error and shows an alert indicator on the key.

## Wayland and Linux input notes

- `wtype` may work on wlroots-based Wayland compositors such as Sway, Wayfire, Hyprland, and river.
- GNOME Wayland and KDE Wayland may block synthetic input from tools like `wtype`.
- `xdotool` is for X11. It usually does not type into native Wayland windows.
- `ydotool` uses Linux uinput and may require the `ydotoold` daemon plus user/group permissions for `/dev/uinput`.
- `ydotool type` may report success for emoji while not inserting useful text. For emoji on GNOME Wayland, install `wl-clipboard` so the plugin can paste via `wl-copy` and `ydotool`.
- GNOME Wayland may show a one-time remote desktop/control permission prompt the first time the plugin triggers synthetic input. Allow it; denying the prompt prevents the button from inserting text.

## Local tests

Run the backend command construction tests:

```bash
python3 tests/test_backend.py
```

Manual backend smoke tests, run with a text editor focused:

```bash
wtype "🔥"
xdotool type --clearmodifiers "🔥"
ydotool type "🔥"
```

Use the command that matches your desktop session. Avoid running multiple smoke tests at once because they type into the focused window.

## OpenAction compatibility notes

OpenAction plugins are distributed as `.sdPlugin` directories containing a root `manifest.json`, executable/script entrypoint, icons, and optional property inspectors. OpenDeck starts compiled or script plugins with WebSocket registration arguments:

```text
-port <port> -pluginUUID <uuid> -registerEvent <event> -info <info>
```

This plugin implements that registration flow directly in Python using the standard library.
