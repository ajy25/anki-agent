"""Desktop setup must never replace an unverified or running app."""
import hashlib
import json
from pathlib import Path
import plistlib
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import install_desktop as installer


def release(version, preview=True):
    label = f"Anki-Agent-{version}-macOS-arm64" + ("-preview" if preview else "")
    return {"tag_name": "v" + version, "published_at": "2026-12-20", "draft": False,
            "prerelease": preview, "assets": [{"name": label + ext, "state": "uploaded"}
                                            for ext in (".zip", ".json")]}


class DesktopInstallTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.folder = self.root / "Test Applications"
        self.target = self.folder / installer.APP
        self.archive = self.root / "Anki-Agent-1.7.0-macOS-arm64-preview.zip"
        self.metadata = {"CFBundleIdentifier": installer.BUNDLE_ID, "CFBundleExecutable": "Anki Agent",
                         "CFBundleShortVersionString": "1.7.0"}
        with zipfile.ZipFile(self.archive, "w") as output:
            output.writestr(installer.APP + "/Contents/Info.plist", plistlib.dumps(self.metadata))
            output.writestr(installer.APP + "/Contents/MacOS/Anki Agent", b"binary")
            output.writestr(installer.APP + "/Contents/_CodeSignature/CodeResources", b"new")
        self.update_manifest()

    def update_manifest(self):
        self.manifest = self.archive.with_suffix(".json")
        self.manifest.write_text(json.dumps({
            "version": "1.7.0", "architecture": "arm64", "notarized": False,
            "smoke_test": {"ok": True, "architecture": "arm64"},
            "files": {self.archive.name: {"bytes": self.archive.stat().st_size,
                                         "sha256": hashlib.sha256(self.archive.read_bytes()).hexdigest()}}}))

    def install_old(self, version="1.6.1"):
        contents = self.target / "Contents"
        contents.mkdir(parents=True)
        (contents / "Info.plist").write_bytes(plistlib.dumps({**self.metadata, "CFBundleShortVersionString": version}))
        (contents / "old").touch()
        (contents / "MacOS").mkdir()
        (contents / "MacOS/Anki Agent").write_bytes(b"binary")
        (contents / "_CodeSignature").mkdir()
        (contents / "_CodeSignature/CodeResources").write_bytes(b"old")

    def fake_mac(self, command, *, check=False, **kwargs):
        if command[0] == "/usr/sbin/lsof":
            return subprocess.CompletedProcess(command, 1, b"", b"")
        self.assertTrue(check)
        if command[0] == "/usr/bin/ditto":
            with zipfile.ZipFile(command[-2]) as package:
                package.extractall(command[-1])
        else:
            self.assertEqual(command[:4], ["/usr/bin/codesign", "--verify", "--deep", "--strict"])

    def test_latest_public_complete_release_and_exact_tag(self):
        releases = [release("1.9.0"), release("1.10.0"), dict(release("1.11.0"), draft=True),
                    dict(release("2.0.0"), assets=[]), dict(release("3.0.0"), published_at=None)]
        self.assertEqual(installer.select_release(releases)[0], "1.10.0")
        self.assertEqual(installer.select_release(releases, "1.9.0")[0], "1.9.0")
        with self.assertRaises(ValueError):
            installer.select_release(releases, "1.11.0")

    def test_github_install_uses_matched_official_assets_and_does_not_launch(self):
        requests = []

        def fetch(url, path):
            requests.append(url)
            if path.name == "releases.json":
                path.write_text(json.dumps([release("1.7.0")]))
            else:
                path.write_bytes((self.root / path.name).read_bytes())

        with patch.object(installer, "download", side_effect=fetch), \
                patch.object(subprocess, "run", side_effect=self.fake_mac) as runner:
            self.assertEqual(installer.install(self.folder), self.target)
            self.assertEqual(runner.call_count, 3)
        self.assertEqual(installer.bundle_version(self.target), "1.7.0")
        base = "https://github.com/ajy25/anki-agent/releases/download/v1.7.0/"
        self.assertEqual(requests[1:], [base + self.manifest.name, base + self.archive.name])

    def test_bad_artifacts_fail_before_extraction(self):
        with patch.object(subprocess, "run") as run:
            with self.assertRaisesRegex(ValueError, "manifest"):
                installer.install(self.folder, archive=self.archive, requested="1.6.1")
            with zipfile.ZipFile(self.archive, "a") as output:
                output.writestr("../outside", "example")
            self.update_manifest()
            with self.assertRaisesRegex(ValueError, "path"):
                installer.install(self.folder, archive=self.archive)
            data = bytearray(self.archive.read_bytes())
            data[0] ^= 1
            self.archive.write_bytes(data)
            with self.assertRaisesRegex(ValueError, "checksum"):
                installer.install(self.folder, archive=self.archive)
            run.assert_not_called()
            self.assertFalse(self.target.exists())

    def test_protect_existing_install_and_skip_downgrades(self):
        self.install_old("1.8.0")
        with self.assertRaisesRegex(ValueError, "--replace"):
            installer.install(self.folder, archive=self.archive)
        with patch.object(subprocess, "check_output", return_value="1\n"), self.assertRaisesRegex(ValueError, "Quit"):
            installer.install(self.folder, archive=self.archive, replace=True)
        with patch.object(subprocess, "check_output", return_value="0\n"), self.assertRaisesRegex(ValueError, "newer"):
            installer.install(self.folder, archive=self.archive, replace=True)
        self.assertEqual(installer.bundle_version(self.target), "1.8.0")

    def test_upgrade_keeps_separate_copy_and_rolls_back_failed_verification(self):
        self.install_old()

        prior = self.rollback("previous")

        def fail_after_swap(command, *, check):
            self.fake_mac(command, check=check)
            if command[-1] == str(self.target):
                raise subprocess.CalledProcessError(1, command)

        with patch.object(subprocess, "check_output", return_value="0\n"):
            with patch.object(subprocess, "run", side_effect=fail_after_swap), \
                    self.assertRaises(subprocess.CalledProcessError):
                installer.install(self.folder, archive=self.archive, replace=True)
            self.assertEqual(installer.bundle_version(self.target), "1.6.1")
            self.assertTrue(prior.exists())
            self.assertEqual(list(self.folder.glob(".ankiagent-backup-*")), [prior])
            with patch.object(subprocess, "run", side_effect=self.fake_mac):
                installer.install(self.folder, archive=self.archive, replace=True)
        self.assertEqual(installer.bundle_version(self.target), "1.7.0")
        self.assertFalse((self.target / "Contents/old").exists())
        self.assertEqual(len(list(self.folder.glob(".ankiagent-backup-*/Anki Agent.app/Contents/old"))), 1)
        self.assertFalse(prior.exists())

    def rollback(self, suffix):
        backup = self.folder / (".ankiagent-backup-1.6.1-" + suffix)
        shutil.copytree(self.target, backup / installer.APP)
        return backup

    def test_upgrade_prunes_only_known_unused_rollback_bundles(self):
        self.install_old()
        old = self.rollback("12345678")
        unknown = self.rollback("anything-else")
        with_files = self.rollback("hasfiles")
        (with_files / "notes.txt").write_text("keep")
        alias = self.folder / ".ankiagent-backup-1.6.1-symlink1"
        alias.symlink_to(unknown, target_is_directory=True)
        broken = self.rollback("badplist")
        (broken / installer.APP / "Contents/Info.plist").write_bytes(plistlib.dumps([]))
        unsigned = self.rollback("unsigned")
        active = self.rollback("inuse123")
        def protected(command, **kwargs):
            if str(unsigned) in command[-1]:
                raise subprocess.CalledProcessError(1, command)
            if command[0] == "/usr/sbin/lsof" and str(active) in command[-1]:
                return subprocess.CompletedProcess(command, 0, b"111", b"")
            return self.fake_mac(command, **kwargs)
        with patch.object(subprocess, "check_output", return_value="0\n"), \
                patch.object(subprocess, "run", side_effect=protected):
            installer.install(self.folder, archive=self.archive, replace=True)
        self.assertFalse(old.exists())
        self.assertTrue(alias.is_symlink())
        for folder in (unknown, with_files, broken, unsigned, active):
            self.assertTrue((folder / installer.APP).is_dir())
        self.assertEqual(installer.bundle_version(self.target), "1.7.0")

    def test_identical_reinstall_retains_one_rollback(self):
        self.install_old()
        self.rollback("12345678")
        self.rollback("abcdefgh")
        with patch.object(subprocess, "run", side_effect=self.fake_mac):
            installer.prune_rollbacks(self.folder, "1.6.1", keep=None)
        self.assertEqual(len(list(self.folder.glob(".ankiagent-backup-*"))), 1)
        self.assertTrue(self.target.is_dir())

    def test_same_version_new_build_is_replaced_once(self):
        self.install_old("1.7.0")
        with patch.object(subprocess, "check_output", return_value="0\n"), \
                patch.object(subprocess, "run", side_effect=self.fake_mac):
            installer.install(self.folder, archive=self.archive, replace=True)
            self.assertFalse((self.target / "Contents/old").exists())
            inode = self.target.stat().st_ino
            installer.install(self.folder, archive=self.archive, replace=True)
            self.assertEqual(self.target.stat().st_ino, inode)
            self.assertEqual(len(list(self.folder.glob(".ankiagent-backup-*"))), 1)

    def test_target_swapped_during_staging_is_never_overwritten(self):
        self.install_old("1.7.0")

        def swap(command, *, check):
            self.fake_mac(command, check=check)
            if command[0] == "/usr/bin/ditto":
                self.target.rename(self.folder / "Original.app")
                self.install_old("1.7.0")

        with patch.object(subprocess, "check_output", return_value="0\n"), \
                patch.object(subprocess, "run", side_effect=swap), self.assertRaisesRegex(ValueError, "changed"):
            installer.install(self.folder, archive=self.archive, replace=True)
        self.assertTrue((self.target / "Contents/old").is_file())

    def test_remote_install_rejects_local_only_preview(self):
        self.manifest.write_text(json.dumps({**json.loads(self.manifest.read_text()), "local_preview": True}))
        with self.assertRaisesRegex(ValueError, "--archive"):
            installer.verify_archive(self.archive, None)
        self.assertEqual(installer.verify_archive(self.archive, None, local=True), ("1.7.0", False))

    def test_mismatched_bundle_or_symlink_cannot_be_replaced(self):
        self.folder.mkdir()
        self.target.symlink_to(self.root)
        with self.assertRaisesRegex(ValueError, "regular app"):
            installer.install(self.folder, archive=self.archive, replace=True)
        self.target.unlink()
        self.metadata["CFBundleIdentifier"] = "another.app"
        self.install_old()
        with self.assertRaisesRegex(ValueError, "Unrecognized"):
            installer.install(self.folder, archive=self.archive, replace=True)
