"""Build a portable .app, verify it in isolation, and create drag-to-install files."""
from __future__ import annotations
import argparse
from contextlib import nullcontext
import hashlib
import json
from importlib.metadata import version
from release_checks import dependency_differences, read_pins
import os
from pathlib import Path
import platform
import plistlib
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
VERSION = (ROOT / "VERSION").read_text().strip()


def run(*args, **kwargs):
    subprocess.run([str(arg) for arg in args], check=True, **kwargs)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", type=Path, default=ROOT / "dist")
    parser.add_argument("--require-notarization", action="store_true")
    parser.add_argument("--local-preview", action="store_true",
                        help="Record installed dependency differences for an unreleasable local preview.")
    parser.add_argument("--work-dir", type=Path)
    parser.add_argument("--unmounted", action="store_true",
                        help="Create the local HFS+ preview image without attaching a disk device.")
    args = parser.parse_args()
    if sys.platform != "darwin":
        parser.error("Build Mac apps on a Mac of the target architecture.")
    identity = os.environ.get("MACOS_CODESIGN_IDENTITY")
    notary = os.environ.get("MACOS_NOTARY_PROFILE")
    if args.require_notarization and not (identity and notary):
        parser.error("Public release requires MACOS_CODESIGN_IDENTITY and MACOS_NOTARY_PROFILE.")
    if args.local_preview and (args.require_notarization or identity or notary):
        parser.error("Local previews require ad hoc signing and cannot be notarized.")
    dependencies = {name: version(name) for name in read_pins()}
    differences = dependency_differences(dependencies)
    if differences and not args.local_preview:
        parser.error("Install the pinned package versions for " + ", ".join(differences))
    output = args.output_dir.resolve()
    output.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(ROOT))
    from create_shortcut import build_app_icon
    build_app_icon(ROOT / "packaging" / "AppIcon.icns")
    work_context = nullcontext(str(args.work_dir.resolve())) if args.work_dir else tempfile.TemporaryDirectory(prefix="ankiagent-build-")
    with work_context as temporary:
        work = Path(temporary)
        work.mkdir(parents=True, exist_ok=True)
        os.environ["PYINSTALLER_CONFIG_DIR"] = str(work / "pyinstaller-cache")
        run(sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--workpath", work / "work",
            "--distpath", work / "dist", ROOT / "packaging" / "AnkiAgent.spec", cwd=ROOT)
        app = work / "dist" / "Anki Agent.app"
        with (app / "Contents" / "Info.plist").open("rb") as stream:
            if plistlib.load(stream)["CFBundleShortVersionString"] != VERSION:
                raise RuntimeError("Packaged app version does not match VERSION.")
        forbidden = {".env", "settings.json", "anki.db", "desktop.log", ".git"}
        assert not any(path.name in forbidden for path in app.rglob("*")), "Private files found in app"
        run("/usr/bin/codesign", "--verify", "--deep", "--strict", app)
        report = work / "smoke.json"
        environment = {name: value for name, value in os.environ.items()
                       if name not in ("DECK_PATH", "DECK_NAME", "GROQ_API_KEY", "OPENAI_API_KEY", "OPENROUTER_API_KEY", "PYTHONPATH")}
        environment["ANKIAGENT_DATA_DIR"] = str(work / "fresh-user")
        run(app / "Contents" / "MacOS" / "Anki Agent", "--smoke-test", "--report", report,
            cwd=work, env=environment)
        assert json.loads(report.read_text())["ok"]
        if notary:
            if not identity:
                raise RuntimeError("Notarization also needs a Developer ID signing identity.")
            archive = work / "notarization.zip"
            run("/usr/bin/ditto", "-c", "-k", "--sequesterRsrc", "--keepParent", app, archive)
            run("xcrun", "notarytool", "submit", archive, "--keychain-profile", notary, "--wait")
            run("xcrun", "stapler", "staple", app)
            run("xcrun", "stapler", "validate", app)
        stage = work / "installer"
        if stage.exists():
            shutil.rmtree(stage)
        stage.mkdir()
        shutil.copytree(app, stage / app.name, symlinks=True)
        (stage / "Applications").symlink_to("/Applications")
        (stage / "Start here.txt").write_text(
            "Welcome to Anki Agent\n\n"
            "1. Open Anki on this Mac and sync your cards. Get Anki at https://apps.ankiweb.net/\n"
            "2. Drag Anki Agent.app onto Applications, then open it from Applications.\n"
            "3. In Setup, paste your OpenRouter key. Click Get key if you need one.\n"
            "4. Choose your Anki profile and deck, then click Save & open deck.\n"
            "   You can skip semantic search and Ambient Tutor. Both can be added later.\n"
            "5. Choose a model and reasoning effort. Tutor searches before each reply.\n"
            "   See https://github.com/ajy25/anki-agent/blob/main/docs/PRICING.md for rates.\n\n"
            "Optional — find notes by meaning\n"
            "Choose Set up semantic search or open Tutor → Settings → Semantic search.\n"
            "Check the price before you build. OpenRouter embeds note fronts and backs.\n"
            "The index stays on your Mac and can update when you refresh your deck.\n\n"
            "Optional — get an explanation when you flip each card\n"
            "Choose Tutor → Ambient whenever you want to set this up. Click Install in Anki,\n"
            "confirm in Anki, then quit Anki with Command-Q and reopen it. Keep Anki Agent open.\n"
            "If prompted, update the add-on and restart Anki. Prepare one card ahead is on\n"
            "by default. When Anki shows a question, Tutor can send the current and likely\n"
            "next card to your model. Skipped predictions may use credits. Again and Undo\n"
            "can reuse completed replies at no extra charge.\n\n"
            "Optional — control Anki during review\n"
            "Install or update the same add-on in Tutor → Ambient. Restart Anki, then choose\n"
            "Tools → Anki Agent Live in Anki and open Tutor → Live in Desktop. Each profile\n"
            "remembers your choice. The closed-Anki workflow needs no add-on.\n\n"
            "Installing with an assistant?\n"
            "https://github.com/ajy25/anki-agent/blob/main/docs/DESKTOP_INSTALL.md\n\n"
            "Full setup guide and troubleshooting:\n"
            "https://github.com/ajy25/anki-agent/blob/main/docs/MAC_SETUP.md\n\n"
            + ("This build is signed and notarized.\n" if notary else
               "PREVIEW: This build has not been notarized by Apple.\n"
               "If macOS cannot verify the developer and you trust this download, try opening\n"
               "the installed app, then go to System Settings > Privacy & Security and\n"
               "click Open Anyway for Anki Agent. Confirm Open when asked.\n"
               "If the warning says the app is damaged or will damage your computer,\n"
               "stop and contact the maintainer. See the guide above for help.\n")
        )
        suffix = platform.machine()
        label = f"Anki-Agent-{VERSION}-macOS-{suffix}" + ("" if notary else "-preview")
        dmg, archive = output / f"{label}.dmg", output / f"{label}.zip"
        if args.unmounted:
            raw = work / "uncompressed.dmg"
            run("hdiutil", "makehybrid", "-hfs", "-hfs-volume-name", "Anki Agent", "-ov", "-o", raw, stage)
            run("hdiutil", "convert", raw, "-format", "UDZO", "-ov", "-o", dmg)
        else:
            run("hdiutil", "create", "-volname", "Anki Agent", "-srcfolder", stage,
                "-format", "UDZO", "-ov", dmg)
        run("hdiutil", "verify", dmg)
        run("/usr/bin/ditto", "-c", "-k", "--sequesterRsrc", "--keepParent", stage / app.name, archive)
        if identity:
            run("codesign", "--force", "--sign", identity, "--timestamp", dmg)
        if notary:
            run("xcrun", "notarytool", "submit", dmg, "--keychain-profile", notary, "--wait")
            run("xcrun", "stapler", "staple", dmg)
            run("spctl", "--assess", "--type", "open", "--context", "context:primary-signature", dmg)
        try:
            revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT,
                stderr=subprocess.DEVNULL, text=True).strip()
            if subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT, text=True).strip():
                revision += "-dirty"
        except (OSError, subprocess.CalledProcessError):
            revision = None
        manifest = {"version": VERSION, "dependencies": dependencies, "source_revision": revision,
                    "architecture": suffix, "notarized": bool(notary),
                    "local_preview": args.local_preview, "dependency_differences": differences,
                    "smoke_test": json.loads(report.read_text()), "files": {}}
        for path in (dmg, archive):
            manifest["files"][path.name] = {"bytes": path.stat().st_size,
                "sha256": hashlib.file_digest(path.open("rb"), "sha256").hexdigest()}
        (output / f"{label}.json").write_text(json.dumps(manifest, indent=2))
        print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
