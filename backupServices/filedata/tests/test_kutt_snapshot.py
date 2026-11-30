import os
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path


IMAGE = os.environ.get("KUTT_BACKUP_TEST_IMAGE")
RESTORE = Path(__file__).resolve().parents[3] / "knowledgeServices/kutt/restore.sh"


@unittest.skipUnless(IMAGE, "Set KUTT_BACKUP_TEST_IMAGE to a built backup image")
class KuttSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / "source"
        self.backups = self.root / "backups"
        self.source.mkdir()
        self.backups.mkdir()
        rclone = self.root / "rclone"
        rclone.write_text(
            "#!/bin/sh\n"
            'if [ "$1" = listremotes ]; then echo dropbox:; fi\n'
            "exit 0\n"
        )
        rclone.chmod(0o755)

    def run_backup(self, mode="archive"):
        return subprocess.run(
            [
                "docker", "run", "--rm", "--network", "none",
                "-v", f"{self.source}:/backup-sources/kutt:ro",
                "-v", f"{self.backups}:/backups/kutt",
                "-v", f"{self.root / 'rclone'}:/usr/bin/rclone:ro",
                "-e", "KUTT_DROPBOX_PATH=/test",
                "-e", f"KUTT_BACKUP_MODE={mode}",
                "-e", "DISCORD_WEBHOOK_URL=",
                "-e", "GPG_PASSPHRASE=temporary-test-passphrase",
                IMAGE, "/usr/local/bin/backup-script.sh", "kutt",
            ],
            text=True,
            capture_output=True,
            check=False,
        )

    def test_live_wal_database_is_snapshotted(self):
        db = sqlite3.connect(self.source / "data.sqlite")
        self.addCleanup(db.close)
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("CREATE TABLE links (target TEXT)")
        db.execute("INSERT INTO links VALUES ('https://example.com')")
        db.commit()
        self.assertTrue((self.source / "data.sqlite-wal").exists())

        result = self.run_backup()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        archives = list(self.backups.glob("*.tar.zst.gpg"))
        self.assertEqual(len(archives), 1)
        extracted = subprocess.run(
            [
                "docker", "run", "--rm", "--network", "none",
                "-v", f"{self.backups}:/backups:ro",
                IMAGE, "bash", "-o", "pipefail", "-c",
                'printf "%s\\n" temporary-test-passphrase | '
                'gpg --batch --yes --passphrase-fd 0 -d "$1" | '
                "zstd -d | tar -xOf - ./data.sqlite",
                "extract", f"/backups/{archives[0].name}",
            ],
            capture_output=True,
            check=True,
        )
        snapshot = self.root / "snapshot.sqlite"
        snapshot.write_bytes(extracted.stdout)
        with sqlite3.connect(snapshot) as restored:
            self.assertEqual(
                restored.execute("SELECT target FROM links").fetchall(),
                [("https://example.com",)],
            )
            self.assertEqual(restored.execute("PRAGMA integrity_check").fetchone(), ("ok",))

    def test_missing_database_and_sync_mode_fail_without_archive(self):
        missing = self.run_backup()
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("database is missing", missing.stdout)
        rejected = self.run_backup("sync-crypt")
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn("requires archive mode", rejected.stdout)
        self.assertEqual(list(self.backups.iterdir()), [])

    def test_invalid_database_fails_without_archive(self):
        (self.source / "data.sqlite").write_text("not a database")
        result = self.run_backup()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("snapshot failed", result.stdout)
        self.assertEqual(list(self.backups.iterdir()), [])

    def test_restore_checks_backup_and_replaces_database(self):
        with sqlite3.connect(self.source / "data.sqlite") as db:
            db.execute("CREATE TABLE knex_migrations (id INTEGER)")
            db.execute("INSERT INTO knex_migrations VALUES (42)")
        result = self.run_backup()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        archive = next(self.backups.glob("*.tar.zst.gpg"))
        shutil.copy(RESTORE, self.root / "restore.sh")
        docker = self.root / "docker"
        docker.write_text(
            "#!/bin/sh\n"
            'echo "$*" >> /work/docker-calls\n'
            'if [ "$1" = ps ] && [ -n "$FAKE_BACKUP_RUNNING" ]; then echo running; fi\n'
            'if [ "$1" = run ]; then cat > /work/restored.tar; fi\n'
            "exit 0\n"
        )
        docker.chmod(0o755)
        command = [
            "docker", "run", "--rm", "-i", "--network", "none",
            "-v", f"{self.root}:/work",
            "-v", f"{docker}:/usr/local/bin/docker:ro",
            "-e", "PASSPHRASE=temporary-test-passphrase",
            "-e", "FAKE_BACKUP_RUNNING=1",
            IMAGE, "/work/restore.sh", f"/work/backups/{archive.name}",
        ]
        blocked = subprocess.run(command, input="y\n", text=True, capture_output=True)
        self.assertNotEqual(blocked.returncode, 0)
        self.assertIn("Stop filedata-backup", blocked.stderr)
        self.assertNotIn("compose down", (self.root / "docker-calls").read_text())

        command[command.index("FAKE_BACKUP_RUNNING=1")] = "FAKE_BACKUP_RUNNING="
        restored = subprocess.run(command, input="y\n", text=True, capture_output=True)
        self.assertEqual(restored.returncode, 0, restored.stdout + restored.stderr)
        calls = (self.root / "docker-calls").read_text()
        self.assertIn("compose down", calls)
        self.assertIn("compose up -d", calls)
        extracted = subprocess.run(
            ["tar", "-xOf", str(self.root / "restored.tar"), "data.sqlite"],
            capture_output=True, check=True,
        )
        snapshot = self.root / "restored.sqlite"
        snapshot.write_bytes(extracted.stdout)
        with sqlite3.connect(snapshot) as db:
            self.assertEqual(db.execute("SELECT id FROM knex_migrations").fetchone(), (42,))
