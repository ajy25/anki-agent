"""Desktop app with first-run setup and an optional global shortcut.

The bundled app needs no Python or environment file. Developers can run
`python launcher.py`; their legacy .env settings remain available.
"""

import logging
import os
from pathlib import Path
import subprocess
import sys
import threading

from dotenv import load_dotenv
import webview
from webview.menu import Menu, MenuAction
from werkzeug.serving import make_server

if not getattr(sys, "frozen", False):
    load_dotenv(Path(__file__).resolve().parent / ".env")

from ankiagent.desktop import DesktopManager, create_desktop_app
from ankiagent.hotkeys import NativeHotkey

load_dotenv()

# A click on a header control must never start the frameless window's drag
# handler. Only the header background itself is a drag target.
webview.settings["DRAG_REGION_DIRECT_TARGET_ONLY"] = True

HOTKEY = os.environ.get("HOTKEY", "<ctrl>+<alt>+<space>")
# Tutor mode is the launcher's default experience — a multi-turn tutor that
# grounds its answers in the student's deck (agentic card search + citations).
# The chat-history preference controls whether hiding/reopening starts fresh.
URL = ""


window = None
visible = True
manager = None
hotkey_listener = None


def open_model_picker():
    if window:
        window.evaluate_js("document.getElementById('model-select')?.focus();")


def settings_menu():
    return [Menu("Settings", [MenuAction("API key & Anki deck…", open_setup),
        MenuAction("AI model…", open_model_picker),
        MenuAction("Tutor settings…", open_tutor_settings)])]


def open_tutor_settings():
    if window:
        window.evaluate_js("if (window.openTutorSettings) { window.openTutorSettings(); } "
                           "else { window.location.href = '/?mode=tutor&settings=tutor'; }")


def open_setup():
    if window:
        window.load_url(URL.split("?", 1)[0] + "setup")


def create_server(application, root: Path):
    # Reuse this user's local origin so WebKit remembers model preferences.
    port_file = root / "desktop-port"
    try:
        port = int(port_file.read_text())
        if not 1024 <= port <= 65535:
            port = 0
    except (OSError, ValueError):
        port = 0
    try:
        server = make_server("127.0.0.1", port, application, threaded=True)
    except SystemExit:
        if not port:
            raise
        server = make_server("127.0.0.1", 0, application, threaded=True)
    port_file.write_text(str(server.server_port))
    return server


MIN_WINDOW_SIZE = (360, 400)


def _fit_to_screen(window):
    """Place the initial window beside Anki before Cocoa first displays it."""
    if sys.platform != "darwin":
        return
    from AppKit import NSScreen
    native = window.native
    screen = native.screen() or NSScreen.mainScreen()
    if screen is None:
        return
    # visibleFrame already excludes the Dock and menu bar. Set origin and
    # size together in screen coordinates, including on a secondary display.
    (x, y), (width, height) = screen.visibleFrame()
    half = max(MIN_WINDOW_SIZE[0], int(width // 2))
    native.setFrame_display_(((x + width - half, y), (half, height)), False)


def _close_chat_window():
    """Apply the chat-history preference before hiding the window."""
    if not window:
        return
    try:
        window.evaluate_js(
            "if(window.handleChatWindowClose){window.handleChatWindowClose();}"
        )
    except Exception:
        pass


def toggle():
    global visible
    if not window:
        return
    if visible:
        _close_chat_window()
        window.hide()
        visible = False
    else:
        window.show()
        window.evaluate_js(
            "const q=document.getElementById('q');"
            "if(q){q.focus();q.select();}"
            "const ti=document.getElementById('tutor-input');"
            "if(ti){ti.focus();}"
        )
        visible = True


def _ambient_package():
    from ankiagent.ambient import ADDON_NAME, addon_package
    package = manager.store.root / ADDON_NAME
    package.write_bytes(addon_package())
    return str(package)


class Api:
    def live_review(self, action, args):
        """Only expose specific reviewer actions to our own Desktop webview."""
        from ankiagent import live
        if (not manager or manager.status != "ready" or not window
                or not URL or (window.get_current_url() or "").split("?", 1)[0] != URL.split("?", 1)[0]
                or action not in live.READS + live.CONTROLS or not isinstance(args, dict)):
            return {"error": "Open Tutor to start a live review."}
        try:
            with manager.lock:
                if manager.status != "ready":
                    return {"error": "Wait for setup to finish."}
                return live.call(manager.config["deck_path"], manager.config.get("deck_name"), action, **args)
        except (TypeError, ValueError, OSError) as exc:
            return {"error": str(exc)}

    def open_ambient_addon(self):
        """Open only our bundled package in Anki's own confirmation dialog."""
        subprocess.run(["/usr/bin/open", "-a", "Anki", _ambient_package()], check=True, timeout=10)

    def reveal_ambient_addon(self):
        subprocess.run(["/usr/bin/open", "-R", _ambient_package()], check=True, timeout=10)

    def open_anki(self):
        subprocess.run(["/usr/bin/open", "-a", "Anki"], check=True, timeout=10)

    def choose_collection(self):
        if not window:
            return None
        directory = Path.home() / "Library" / "Application Support" / "Anki2"
        result = window.create_file_dialog(webview.OPEN_DIALOG,
            directory=str(directory if directory.exists() else Path.home()),
            allow_multiple=False, file_types=("Anki collection (*.anki2)",))
        return str(result[0]) if result else None

    def hide(self):
        global visible
        if window and visible:
            _close_chat_window()
            window.hide()
            visible = False

    def toggle(self):
        toggle()


def _schedule_on_main(callback):
    from PyObjCTools import AppHelper
    AppHelper.callAfter(callback)


def _hotkey_pressed():
    # evaluate_js waits for WebKit; keep the Cocoa event callback nonblocking.
    threading.Thread(target=toggle, daemon=True).start()


def _apply_hotkey():
    global hotkey_listener
    try:
        enabled = manager and manager.config.get("enable_hotkey")
        if hotkey_listener:
            if enabled:
                return  # Saving unchanged settings should not restart the shortcut.
            hotkey_listener.stop()
            hotkey_listener = None
        if enabled:
            hotkey_listener = NativeHotkey(HOTKEY, _hotkey_pressed).start()
    except Exception:
        hotkey_listener = None
        logging.getLogger(__name__).exception("Could not enable the optional shortcut")


def update_hotkey():
    # Backend preparation calls this from a worker. Native registration belongs
    # on the Cocoa main queue, including after saving settings.
    _schedule_on_main(_apply_hotkey)


def main():
    global window, manager, URL
    # Load the dispatch helper on the UI thread before starting setup workers.
    from PyObjCTools import AppHelper
    manager = DesktopManager()
    manager.store.root.mkdir(parents=True, exist_ok=True, mode=0o700)
    application, _ = create_desktop_app(manager)
    server = create_server(application, manager.store.root)
    URL = f"http://127.0.0.1:{server.server_port}/?mode=tutor"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    window = webview.create_window(
        "Anki Agent",
        URL,
        js_api=Api(),
        # Allow a narrow Tutor window next to Anki during review.
        width=640,
        height=720,
        min_size=MIN_WINDOW_SIZE,
        frameless=not getattr(sys, "frozen", False),
        # easy_drag hijacks the click-drag that should resize a frameless
        # window, which made resizing snap back. It's off; the top bar is a
        # `pywebview-drag-region` (see index.html) so you can still move the
        # window by dragging its header.
        easy_drag=False,
        resizable=True,
        background_color="#111",
    )
    window.events.before_show += _fit_to_screen
    manager.on_ready = update_hotkey
    manager.startup()
    try:
        webview.start(
            icon=str(Path(__file__).resolve().parent / "ankiagent" / "static" / "icon.svg"),
            menu=settings_menu(), private_mode=False,
            storage_path=str(manager.store.root / "webview"))
    finally:
        if hotkey_listener:
            hotkey_listener.stop()
        server.shutdown()


if __name__ == "__main__":
    main()
