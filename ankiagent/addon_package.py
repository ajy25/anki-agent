"""Build the optional add-on without importing the Desktop or MCP runtime."""
from io import BytesIO
import json
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

ADDON_NAME = "AnkiAgentAmbient.ankiaddon"
ADDON_ID = "ankiagent_ambient"  # Replace the previous add-on in place.
FILES = ("live.py", "live_addon.py", "native_moves.py", "native_workspace.py", "native_material.py")


def addon_package() -> bytes:
    archive = BytesIO()
    with ZipFile(archive, "w", ZIP_DEFLATED) as bundle:
        bundle.writestr("manifest.json", json.dumps({
            "name": "Anki Agent – Ambient Tutor and Live", "package": ADDON_ID,
            "human_version": "1.8.0",
        }))
        bundle.write(Path(__file__).with_name("ambient_addon.py"), "__init__.py")
        for name in FILES:
            bundle.write(Path(__file__).with_name(name), name)
    return archive.getvalue()


if __name__ == "__main__":
    import sys
    with Path(sys.argv[1] if len(sys.argv) > 1 else ADDON_NAME).open("xb") as out:
        out.write(addon_package())
