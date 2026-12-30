"""Build the optional add-on without importing the Desktop or MCP runtime."""
from io import BytesIO
import json
from pathlib import Path
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

ADDON_NAME = "AnkiAgentAmbient.ankiaddon"
ADDON_ID = "ankiagent_ambient"  # Replace the previous add-on in place.
ANKIWEB_PACKAGE = "ankiagent_web"
VERSION = "1.8.0"
FILES = ("live.py", "live_addon.py", "native_moves.py", "native_workspace.py", "native_material.py")


def addon_package(*, ankiweb=False) -> bytes:
    source = Path(__file__).resolve().parent
    manifest = {
        "name": "Anki Agent – Ambient Tutor and Live", "package": ADDON_ID,
        "human_version": VERSION,
    }
    if ankiweb:
        # Anki replaces the package with its numeric ID on download. Prevent
        # the sideloaded copy from also subscribing to the same review hooks.
        manifest.update(package=ANKIWEB_PACKAGE, conflicts=[ADDON_ID],
                        name="Anki Agent - Live MCP and Ambient AI Tutor",
                        min_point_version=250904)
    files = {
        "manifest.json": json.dumps(manifest).encode(),
        "LICENSE": (source.parent / "LICENSE").read_bytes(),
        "__init__.py": (source / "ambient_addon.py").read_bytes(),
        **{name: (source / name).read_bytes() for name in FILES},
    }
    archive = BytesIO()
    with ZipFile(archive, "w") as bundle:
        for name, content in files.items():
            # Fixed timestamps and permissions keep rebuilds reproducible.
            info = ZipInfo(name)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            bundle.writestr(info, content, compress_type=ZIP_DEFLATED)
    return archive.getvalue()


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ankiweb", action="store_true", help="Build the AnkiWeb upload")
    parser.add_argument("output", type=Path, nargs="?")
    args = parser.parse_args()
    output = args.output or Path(f"AnkiAgent-{VERSION}.ankiaddon" if args.ankiweb else ADDON_NAME)
    package = addon_package(ankiweb=args.ankiweb)
    with output.open("xb") as out:
        out.write(package)
