"""Install the verified Anki Agent Desktop app on an Apple silicon Mac without launching it."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import platform
import plistlib
import posixpath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from typing import NamedTuple
import zipfile

REPOSITORY = "ajy25/anki-agent"
APP = "Anki Agent.app"
BUNDLE_ID = "org.ankiagent.desktop"
VERSION = re.compile(r"\d+\.\d+\.\d+")
ROLLBACK = re.compile(r"\.ankiagent-backup-(\d+\.\d+\.\d+)-[a-z0-9_]{8}")


def check_mac():
    if sys.platform == "darwin" and platform.machine() == "arm64":
        return
    # A Python interpreter running under Rosetta reports x86_64.
    if sys.platform != "darwin" or subprocess.check_output(
            ["/usr/sbin/sysctl", "-n", "hw.optional.arm64"], text=True).strip() != "1":
        raise ValueError("Anki Agent Desktop requires an Apple silicon Mac.")


def download(url: str, destination: Path):
    subprocess.run(["/usr/bin/curl", "-q", "--fail", "--silent", "--show-error", "--location",
                    "--proto", "=https", "--proto-redir", "=https", "--connect-timeout", "15",
                    "--max-time", "240", "--retry", "2", "--output", str(destination), url], check=True)


def select_release(releases, requested=None):
    """Include published previews. Require both assets on the same version tag."""
    if not isinstance(releases, list):
        raise ValueError("Unexpected GitHub release data.")
    choices = []
    for release in releases:
        if release.get("draft") or not release.get("published_at"):
            continue
        tag = release.get("tag_name", "")
        if not tag.startswith("v") or not VERSION.fullmatch(tag[1:]):
            continue
        version = tag[1:]
        if requested and version != requested:
            continue
        names = {a["name"] for a in release.get("assets", []) if a.get("state") == "uploaded"}
        for suffix in ("", "-preview"):
            label = f"Anki-Agent-{version}-macOS-arm64{suffix}"
            if {label + ".zip", label + ".json"} <= names:
                choices.append((tuple(map(int, version.split("."))), version, label))
                break
    if not choices:
        which = f" for version {requested}" if requested else ""
        raise ValueError(f"No published Mac app ZIP and matching manifest found{which}.")
    _, version, label = max(choices)
    return version, label


def get_release(folder: Path, requested: str | None):
    listing = folder / "releases.json"
    endpoint = f"https://api.github.com/repos/{REPOSITORY}/releases"
    download(endpoint + (f"/tags/v{requested}" if requested else "?per_page=100"), listing)
    data = json.loads(listing.read_bytes())
    version, label = select_release([data] if requested else data, requested)
    # Construct the official URLs ourselves, independent of URLs in the response.
    url = f"https://github.com/{REPOSITORY}/releases/download/v{version}/{label}"
    print(f"Downloading {label}…", flush=True)
    for suffix in (".json", ".zip"):
        download(url + suffix, folder / (label + suffix))
    return folder / (label + ".zip"), version


def verify_archive(archive: Path, requested: str | None, *, local=False):
    manifest = json.loads(archive.with_suffix(".json").read_bytes())
    if manifest.get("local_preview") and (not local or manifest.get("notarized")):
        raise ValueError("Local previews require an explicit local --archive.")
    version = manifest.get("version", "")
    notarized = manifest.get("notarized")
    smoke = manifest.get("smoke_test") or {}
    if (not VERSION.fullmatch(version) or (requested and version != requested)
            or manifest.get("architecture") != "arm64" or type(notarized) is not bool
            or smoke.get("ok") is not True or smoke.get("architecture") != "arm64"):
        raise ValueError("The Mac release manifest does not match the requested build or failed its smoke test.")
    name = f"Anki-Agent-{version}-macOS-arm64" + ("" if notarized else "-preview") + ".zip"
    info = manifest.get("files", {}).get(name, {})
    if archive.name != name or archive.stat().st_size != info.get("bytes"):
        raise ValueError("The ZIP name or size does not match the release manifest.")
    digest = hashlib.sha256()
    with archive.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    if digest.hexdigest() != info.get("sha256"):
        raise ValueError("The ZIP checksum does not match the release manifest.")
    with zipfile.ZipFile(archive) as package:
        for entry in package.infolist():
            path = PurePosixPath(entry.filename)
            if not path.parts or path.parts[0] not in (APP, "__MACOSX") or ".." in path.parts:
                raise ValueError("Unexpected path in app ZIP.")
            if stat.S_ISLNK(entry.external_attr >> 16):
                target = package.read(entry).decode("utf-8")
                resolved = posixpath.normpath(str(path.parent / target))
                if not resolved.startswith(APP + "/"):
                    raise ValueError("Unexpected external link in app ZIP.")
    return version, notarized


def bundle_version(app: Path):
    if app.is_symlink() or not app.is_dir():
        raise ValueError(f"Expected a regular app bundle at {app}.")
    with (app / "Contents/Info.plist").open("rb") as stream:
        info = plistlib.load(stream)
    if not isinstance(info, dict):
        raise ValueError(f"Unrecognized app at {app}.")
    version = info.get("CFBundleShortVersionString", "")
    if (info.get("CFBundleIdentifier") != BUNDLE_ID or info.get("CFBundleExecutable") != "Anki Agent"
            or not isinstance(version, str) or not VERSION.fullmatch(version)):
        raise ValueError(f"Unrecognized app at {app}.")
    return version


def verify_app(app: Path, version: str, notarized: bool):
    if bundle_version(app) != version:
        raise ValueError("The app version differs from the release manifest.")
    subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(app)], check=True)
    if notarized:
        subprocess.run(["/usr/sbin/spctl", "--assess", "--type", "execute", str(app)], check=True)


class InstalledBuild(NamedTuple):
    version: str
    device: int
    inode: int
    identity: str


def build_identity(app: Path):
    """Compare the signed executable and resource seal across same-version builds."""
    digest = hashlib.sha256()
    for relative in ("Info.plist", "MacOS/Anki Agent", "_CodeSignature/CodeResources"):
        with (app / "Contents" / relative).open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
    return digest.hexdigest()


def existing_build(app: Path, replace: bool):
    if not app.exists() and not app.is_symlink():
        return None
    version = bundle_version(app)
    if not replace:
        raise ValueError(f"Version {version} already exists at {app}. Quit the app and use --replace to upgrade.")
    # Ask AppKit only about our bundle, including launches through Finder.
    query = ('ObjC.import("AppKit"); '
             f'$.NSRunningApplication.runningApplicationsWithBundleIdentifier("{BUNDLE_ID}").count')
    running = subprocess.check_output(["/usr/bin/osascript", "-l", "JavaScript", "-e", query], text=True)
    if running.strip() != "0":
        raise ValueError("Quit Anki Agent with Command-Q and retry.")
    info = app.stat()
    return InstalledBuild(version, info.st_dev, info.st_ino, build_identity(app))


def prune_rollbacks(folder: Path, version: str, keep: Path | None):
    """Run only after verification. Preserve the last rollback on identical installs."""
    try:
        candidates = sorted(
            (p for p in folder.iterdir() if ROLLBACK.fullmatch(p.name) and p / APP != keep),
            key=lambda p: p.lstat().st_mtime_ns, reverse=True)
    except OSError as error:
        print(f"Could not check old app copies. {error}", file=sys.stderr)
        return
    for wrapper in candidates:
        app = wrapper / APP
        old = ROLLBACK.fullmatch(wrapper.name)[1]
        try:
            info = wrapper.lstat()
            if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
                    or tuple(map(int, old.split("."))) > tuple(map(int, version.split(".")))
                    or list(wrapper.iterdir()) != [app] or app.is_symlink()
                    or list(app.iterdir()) != [app / "Contents"]):
                continue
            verify_app(app, old, False)
            if keep is None:
                keep = app
                continue
            # AppKit checked for normal launches. Also protect a binary run from Terminal.
            busy = subprocess.run(["/usr/sbin/lsof", "-nP", "-t", "--", str(app / "Contents/MacOS/Anki Agent")],
                                  capture_output=True, timeout=5)
            if busy.returncode != 1 or busy.stdout or busy.stderr or wrapper.lstat() != info:
                continue
            shutil.rmtree(app)
            wrapper.rmdir()
        except (OSError, ValueError, plistlib.InvalidFileException, subprocess.SubprocessError) as error:
            print(f"Skipped old app copy at {wrapper}. {error}", file=sys.stderr)


def install(folder: Path, *, archive=None, requested=None, replace=False):
    folder = folder.expanduser().resolve()
    if folder.suffix.lower() == ".app":
        raise ValueError("Choose the folder that will contain Anki Agent.app.")
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / APP
    previous = existing_build(target, replace)
    backup = None
    with tempfile.TemporaryDirectory(prefix=".ankiagent-install-", dir=folder) as work:
        stage = Path(work)
        if archive is None:
            package, requested = get_release(stage, requested)
        else:
            source = archive.expanduser()
            package = stage / source.name
            shutil.copy2(source, package)
            shutil.copy2(source.with_suffix(".json"), package.with_suffix(".json"))
        version, notarized = verify_archive(package, requested, local=archive is not None)
        if previous and tuple(map(int, previous.version.split("."))) > tuple(map(int, version.split("."))):
            raise ValueError(f"Refusing to replace newer version {previous.version} with {version}.")
        unpacked = stage / "unpacked"
        subprocess.run(["/usr/bin/ditto", "-x", "-k", str(package), str(unpacked)], check=True)
        new = unpacked / APP
        verify_app(new, version, notarized)
        if existing_build(target, replace) != previous:
            raise ValueError("The installed copy changed during download. Retry after checking its location.")
        if previous:
            if previous.identity == build_identity(new):
                verify_app(target, version, notarized)
                prune_rollbacks(folder, version, keep=None)
                print(f"Verified the same Anki Agent {version} build already installed at {target}.")
                return target
            backup = Path(tempfile.mkdtemp(prefix=f".ankiagent-backup-{previous.version}-", dir=folder)) / APP
        try:
            if backup:
                target.rename(backup)
                print(f"Previous app saved at {backup}", flush=True)
            new.rename(target)
            verify_app(target, version, notarized)
        except BaseException:
            if not new.exists() and target.exists():
                target.rename(new)
            if backup and backup.exists() and not target.exists():
                backup.rename(target)
                print("Restored the previous app.", file=sys.stderr)
                try:
                    backup.parent.rmdir()
                except OSError:
                    pass
            raise
    if backup:
        prune_rollbacks(folder, version, keep=backup)
    kind = "notarized" if notarized else "preview, not notarized"
    print(f"Verified Anki Agent {version} ({kind}) at {target}")
    print("Open the app to continue setup. No changes were made to Anki or MCP.")
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--destination", type=Path, metavar="FOLDER", help="Install here. Omit to choose in Terminal.")
    parser.add_argument("--version", help="Exact published version, e.g. 1.7.1. Defaults to the newest Mac release.")
    parser.add_argument("--archive", type=Path, metavar="ZIP", help="Use a local app ZIP and matching JSON instead of GitHub.")
    parser.add_argument("--replace", action="store_true", help="Upgrade a closed app and keep its latest rollback copy.")
    args = parser.parse_args()
    version = args.version.removeprefix("v") if args.version else None
    if version is not None and not VERSION.fullmatch(version):
        parser.error("Expected a version such as 1.7.1.")
    try:
        check_mac()
        folder = args.destination
        if folder is None:
            if not sys.stdin.isatty():
                parser.error("Ask where to install and pass --destination FOLDER.")
            folder = Path(input("Install in which folder? [~/Applications] ").strip() or "~/Applications")
        install(folder, archive=args.archive, requested=version, replace=args.replace)
    except (ValueError, OSError, EOFError, plistlib.InvalidFileException, zipfile.BadZipFile,
            subprocess.CalledProcessError) as error:
        sys.exit(f"Anki Agent installation failed. {error}")


if __name__ == "__main__":
    main()
