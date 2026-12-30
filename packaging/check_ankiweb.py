"""Exercise a locally built upload with Anki's installer in a temporary home."""
from io import BytesIO
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace


def check(path, home):
    os.environ.update(HOME=str(home), QT_QPA_PLATFORM="offscreen")
    import aqt
    from aqt.addons import AddonManager, InstallOk
    from aqt.qt import QAction, QApplication, QMenu
    from anki.utils import int_version, int_version_to_str
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from ankiagent.addon_package import ADDON_ID, addon_package

    data = path.read_bytes()
    if data != addon_package(ankiweb=True):
        raise ValueError("Upload does not match this checkout. Rebuild it before testing.")
    app = QApplication([])
    root = home / "addons21"
    root.mkdir()
    form = SimpleNamespace(actionAdd_ons=QAction(), menuTools=QMenu())
    pm = SimpleNamespace(addonFolder=lambda: str(root), profile={})
    aqt.mw = SimpleNamespace(form=form, pm=pm)
    mgr = AddonManager(aqt.mw)
    previous = mgr.install(BytesIO(addon_package()))
    assert isinstance(previous, InstallOk) and mgr.isEnabled(ADDON_ID)
    # Simulate the metadata override applied to downloads by code.
    module = "1115347001"
    result = mgr.install(BytesIO(data), manifest={"package": module})
    assert isinstance(result, InstallOk) and result.compatible, result
    assert result.conflicts == {ADDON_ID}
    assert not mgr.isEnabled(ADDON_ID) and mgr.isEnabled(module)
    addon = __import__(module)
    assert addon._live.token is None
    assert [a.text() for a in form.menuTools.actions()] == ["Anki Agent Live"]
    for helper in ("native_material", "native_workspace", "native_moves"):
        __import__(f"{module}.{helper}")
    assert not pm.profile
    addon._server.close()
    app.quit()
    print(f"Anki {int_version_to_str(int_version())} passed install, conflict, menu and import checks.")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without Python optimization to enable assertions.")
    # Keep the Unix socket path below macOS's length limit.
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        check(Path(sys.argv[1]), Path(tmp).resolve())
