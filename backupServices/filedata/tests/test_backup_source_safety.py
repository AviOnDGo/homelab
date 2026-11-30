import io
import os
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class BackupSourceSafetyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.calls = self.root / "calls"

        # Isolate test paths and external commands from the host's data and secrets.
        original = (ROOT / "filedata-backup-script.sh").read_text()
        self.assertIn('SOURCE_DIR="/backup-sources/${VOLUME_NAME}"', original)
        original = original.replace(
            'SOURCE_DIR="/backup-sources/${VOLUME_NAME}"',
            'SOURCE_DIR="${TEST_SOURCE_DIR}"',
        ).replace(
            "/run/secrets/gpg-passphrase", str(self.root / "no-gpg-secret")
        ).replace(
            'BACKUP_DIR="/backups/${VOLUME_NAME}"',
            'BACKUP_DIR="${TEST_BACKUP_DIR}"',
        )
        self.script = self.root / "backup.sh"
        self.script.write_text(original)

        for name in ("rclone", "tar", "zstd", "gpg", "curl"):
            command = self.bin / name
            command.write_text(
                "#!/bin/sh\n"
                f"echo '{name}' >> \"$TEST_CALLS\"\n"
                'if [ "$(basename "$0")" = curl ]; then '
                'printf "%s\\n" "$@" > "$TEST_NOTIFICATION"; fi\n'
                'if [ "$1" = listremotes ]; then echo test:; fi\n'
            )
            command.chmod(0o755)
        self.env = {
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "HOME": str(self.root),
            "TEST_CALLS": str(self.calls),
            "TEST_NOTIFICATION": str(self.root / "notification"),
            "SAMPLE_DROPBOX_PATH": "/test",
            "SAMPLE_SYNC_CRYPT_REMOTE": "test:/test",
            "SAMPLE_RETENTION_DAYS": "0",
            "DISCORD_WEBHOOK_URL": "https://example.invalid/test",
        }

    def run_backup(self, source, mode, name="sample"):
        return subprocess.run(
            ["bash", str(self.script), name],
            env={
                **self.env,
                "TEST_SOURCE_DIR": str(source),
                "TEST_BACKUP_DIR": str(self.root / "backups"),
                f"{name.upper()}_BACKUP_MODE": mode,
            },
            text=True,
            capture_output=True,
            check=False,
        )

    def test_existing_unmounted_directory_stops_both_modes(self):
        source = self.root / "source"
        source.mkdir()
        for mode in ("archive", "sync-crypt"):
            with self.subTest(mode=mode):
                result = self.run_backup(source, mode)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Source directory is not a mount point", result.stdout)
                self.assertEqual(self.calls.read_text().splitlines()[-1], "curl")
                notification = (self.root / "notification").read_text()
                self.assertIn("Source validation", notification)
                self.assertIn("Source directory is not a mount point", notification)
        self.assertEqual(self.calls.read_text().splitlines(), ["curl", "curl"])

    def test_missing_source_still_reports_failure(self):
        result = self.run_backup(self.root / "missing", "sync-crypt")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Source directory not found", result.stdout)
        self.assertEqual(self.calls.read_text().splitlines(), ["curl"])

    def test_mounted_source_reaches_sync(self):
        self.assertTrue(os.path.ismount("/proc"))
        result = self.run_backup("/proc", "sync-crypt")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Pure sync-crypt mirror completed successfully", result.stdout)
        self.assertEqual(self.calls.read_text().splitlines(), ["rclone", "rclone"])

    def test_mounted_source_reaches_archive_validation(self):
        self.env.pop("SAMPLE_DROPBOX_PATH")
        result = self.run_backup("/proc", "archive")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(
            "Required environment variable missing: SAMPLE_DROPBOX_PATH", result.stdout
        )
        self.assertNotIn("not a mount point", result.stdout)

    def test_archive_passphrase_is_not_interpreted_as_echo_options(self):
        zstd = self.bin / "zstd"
        zstd.write_text('#!/bin/sh\nwhile [ "$1" != -o ]; do shift; done\n: > "$2"\n')
        gpg = self.bin / "gpg"
        gpg.write_text('#!/bin/sh\ncat > "$HOME/passphrase-input"\nexit 1\n')
        self.env["GPG_PASSPHRASE"] = "-n"
        result = self.run_backup("/proc", "archive")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((self.root / "passphrase-input").read_text(), "-n\n")

    def prepare_archive_test(self, source):
        mountinfo = self.root / "mountinfo"
        mountinfo.write_text(f"1 0 0:1 / {source} rw - tmpfs tmpfs rw\n")
        self.script.write_text(
            self.script.read_text().replace("/proc/self/mountinfo", str(mountinfo))
        )
        for name in ("tar", "zstd"):
            (self.bin / name).unlink()
        (self.bin / "gpg").write_text(
            '#!/bin/sh\n'
            'while [ "$#" -gt 0 ]; do\n'
            '  if [ "$1" = -o ]; then shift; output="$1"; fi\n'
            '  input="$1"; shift\n'
            'done\n'
            'cp "$input" "$output"\n'
        )
        (self.bin / "rclone").write_text(
            '#!/bin/sh\nif [ "$1" = listremotes ]; then echo dropbox:; fi\n'
        )

    def archive_members(self, source, name):
        self.env[f"{name.upper()}_DROPBOX_PATH"] = "/test"
        result = self.run_backup(source, "archive", name)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        archive = next((self.root / "backups").glob(f"{name}_*.tar.zst.gpg"))
        data = subprocess.run(
            ["zstd", "-dc", str(archive)], capture_output=True, check=True
        ).stdout
        with tarfile.open(fileobj=io.BytesIO(data)) as tar:
            return set(tar.getnames())

    @unittest.skipUnless(
        shutil.which("zstd") and shutil.which("tar"), "tar and zstd required"
    )
    def test_pihole_archive_excludes_rebuildable_files_only(self):
        source = self.root / "source"
        (source / "listsCache" / "nested").mkdir(parents=True)
        (source / "other").mkdir()
        for name in (
            "gravity.db",
            "gravity.db-wal",
            "gravity.db-shm",
            "pihole-FTL.db",
            "pihole-FTL.db-wal",
            "pihole-FTL.db-shm",
            "pihole.toml",
            "gravity_old.db",
            "listsCache/list.domains",
            "listsCache/nested/list.etag",
            "other/gravity_old.db",
        ):
            (source / name).write_text(name)

        self.prepare_archive_test(source)
        for name in ("pihole", "sample"):
            with self.subTest(volume=name):
                members = self.archive_members(source, name)
                for retained in (
                    "./gravity.db",
                    "./gravity.db-wal",
                    "./gravity.db-shm",
                    "./pihole-FTL.db",
                    "./pihole-FTL.db-wal",
                    "./pihole-FTL.db-shm",
                    "./pihole.toml",
                    "./listsCache",
                    "./other/gravity_old.db",
                ):
                    self.assertIn(retained, members)
                for excluded in (
                    "./gravity_old.db",
                    "./listsCache/list.domains",
                    "./listsCache/nested/list.etag",
                ):
                    self.assertEqual(excluded in members, name != "pihole")

    @unittest.skipUnless(
        shutil.which("zstd") and shutil.which("tar"), "tar and zstd required"
    )
    def test_hermes_archive_excludes_rebuildable_data(self):
        source = self.root / "source"
        excluded = (
            "home/.cache/pip/http-v2/data",
            ".npm/_cacache/content/data",
            ".cache/hermes-pycache/nested/module.pyc",
            "scripts/whatsapp-bridge/node_modules/package/index.js",
            "scripts/whatsapp-bridge/node_modules/.hermes-pkg-hash",
        )
        retained = (
            "config.yaml",
            "home/.local/lib/python3.14/site-packages/playwright/module.py",
            ".playwright-browsers/chromium/browser",
            "scripts/whatsapp-bridge/package.json",
            "scripts/whatsapp-bridge/package-lock.json",
            "scripts/whatsapp-bridge/bridge.js",
            "whatsapp/session/creds.json",
            "platforms/whatsapp/session/credentials.json",
            "scripts/other/node_modules/package/index.js",
            "home/.cache/other/data",
            ".npm/other/data",
            ".cache/other/data",
        )
        for name in excluded + retained:
            path = source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(name)

        self.prepare_archive_test(source)
        for volume in ("hermes", "sample"):
            with self.subTest(volume=volume):
                members = self.archive_members(source, volume)
                for name in retained:
                    self.assertIn(f"./{name}", members)
                for name in excluded:
                    self.assertEqual(f"./{name}" in members, volume != "hermes")

    def test_pihole_sync_passes_matching_exclusions(self):
        source = self.root / "source"
        source.mkdir()
        mountinfo = self.root / "mountinfo"
        mountinfo.write_text(f"1 0 0:1 / {source} rw - tmpfs tmpfs rw\n")
        self.script.write_text(
            self.script.read_text().replace("/proc/self/mountinfo", str(mountinfo))
        )
        (self.bin / "rclone").write_text(
            '#!/bin/sh\n'
            'if [ "$1" = listremotes ]; then echo test:; else '
            'printf "%s\\n" "$@" > "$TEST_CALLS"; fi\n'
        )
        self.env["PIHOLE_SYNC_CRYPT_REMOTE"] = "test:/test"
        self.env["PIHOLE_RETENTION_DAYS"] = "0"
        result = self.run_backup(source, "sync-crypt", "pihole")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        args = self.calls.read_text().splitlines()
        self.assertIn("--exclude=/gravity_old.db", args)
        self.assertIn("--exclude=/listsCache/**", args)

    def test_hermes_sync_passes_matching_exclusions(self):
        source = self.root / "source"
        source.mkdir()
        mountinfo = self.root / "mountinfo"
        mountinfo.write_text(f"1 0 0:1 / {source} rw - tmpfs tmpfs rw\n")
        self.script.write_text(
            self.script.read_text().replace("/proc/self/mountinfo", str(mountinfo))
        )
        (self.bin / "rclone").write_text(
            '#!/bin/sh\n'
            'if [ "$1" = listremotes ]; then echo test:; else '
            'printf "%s\\n" "$@" > "$TEST_CALLS"; fi\n'
        )
        self.env["HERMES_SYNC_CRYPT_REMOTE"] = "test:/test"
        self.env["HERMES_RETENTION_DAYS"] = "0"
        result = self.run_backup(source, "sync-crypt", "hermes")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        args = self.calls.read_text().splitlines()
        for path in (
            "/home/.cache/pip/**",
            "/.npm/_cacache/**",
            "/.cache/hermes-pycache/**",
            "/scripts/whatsapp-bridge/node_modules/**",
        ):
            self.assertIn(f"--exclude={path}", args)


if __name__ == "__main__":
    unittest.main()
