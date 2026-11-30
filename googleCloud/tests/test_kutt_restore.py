import io
import os
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "knowledgeServices/kutt/restore.sh"
TRANSPORT = ROOT / "googleCloud/restore-service.sh"


class KuttGcpRestoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.work = Path(self.temp.name)
        archive = self.work / "source.tar"
        with tarfile.open(archive, "w") as tar:
            data = b"fixture database"
            info = tarfile.TarInfo("./data.sqlite")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        self.env = {
            **os.environ,
            "PATH": f"{self.work}:{os.environ['PATH']}",
            "FIXTURE": str(self.work),
            "PASSPHRASE": "test-passphrase",
            "KUTT_JWT_SECRET": "test-jwt",
        }
        self.stub("rclone", """
echo "$*" >> "$FIXTURE/rclone-calls"
case "$1" in
  lsf) [[ "${NO_BACKUP:-0}" != 1 ]] || exit 0
       printf '%s\\n' kutt_2025-01-01_00-00-00.tar.zst.gpg \\
         unrelated.tar.zst.gpg kutt_2025-02-01_00-00-00.tar.zst.gpg ;;
  copyto) cp "$FIXTURE/source.tar" "$3" ;;
  *) exit 1 ;;
esac
""")
        self.stub("gpg", 'cat "$FIXTURE/source.tar"')
        self.stub("zstd", "cat")
        self.stub("sqlite3", """
if [[ "${BAD_DATABASE:-0}" == 1 ]]; then echo corrupt; exit 0; fi
if [[ "$*" == *integrity_check* ]]; then echo ok; else echo 1; fi
""")
        self.stub("docker", """
echo "$*" >> "$FIXTURE/docker-calls"
case "$1" in
  info|network|exec|start) ;;
  compose)
    if [[ -n "${EXPECTED_JWT:-}" ]]; then
      [[ "${KUTT_JWT_SECRET:-}" == "$EXPECTED_JWT" ]]
    fi ;;
  volume)
    if [[ "$2" == inspect && "${VOLUME_EXISTS:-0}" != 1 ]]; then exit 1; fi ;;
  ps)
    if [[ "$*" == *filedata-backup* && ! -f "$FIXTURE/stopped" ]]; then echo backup; fi
    if [[ "$*" == *'/kutt$'* && "${KUTT_EXISTS:-0}" == 1 ]]; then echo kutt; fi ;;
  stop) touch "$FIXTURE/stopped" ;;
  run) cat >/dev/null; [[ "${FAIL_RESTORE:-0}" != 1 ]] ;;
  *) exit 1 ;;
esac
""")

    def stub(self, name, body):
        path = self.work / name
        path.write_text(f"#!/usr/bin/env bash\nset -euo pipefail\n{body}\n")
        path.chmod(0o755)

    def run_restore(self, mode, **env):
        return subprocess.run(
            ["bash", str(SCRIPT), mode], env={**self.env, **env},
            text=True, capture_output=True, check=False, timeout=15,
        )

    def test_force_restores_valid_backup_and_resumes_scheduler(self):
        result = self.run_restore("--force", VOLUME_EXISTS="1")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        calls = (self.work / "docker-calls").read_text()
        self.assertLess(calls.index("stop filedata-backup"), calls.index("compose down"))
        self.assertIn("compose up -d", calls)
        self.assertIn("exec kutt node", calls)
        self.assertIn("start filedata-backup", calls)

    def test_if_missing_leaves_existing_volume_untouched(self):
        result = self.run_restore("--if-missing", VOLUME_EXISTS="1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("stop filedata-backup", (self.work / "docker-calls").read_text())

    def test_if_missing_restores_without_prompt_when_absent(self):
        result = self.run_restore("--if-missing")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("compose up -d", (self.work / "docker-calls").read_text())

    def test_if_missing_rejects_existing_container_without_volume(self):
        result = self.run_restore("--if-missing", KUTT_EXISTS="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("container exists", result.stderr)
        self.assertNotIn("stop filedata-backup", (self.work / "docker-calls").read_text())

    def test_selects_latest_backup_from_requested_dropbox_path(self):
        result = self.run_restore("--force", DROPBOX_PATH="/App_acc/kutt")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(
            "copyto dropbox:/App_acc/kutt/kutt_2025-02-01_00-00-00.tar.zst.gpg",
            (self.work / "rclone-calls").read_text(),
        )

    def test_invalid_or_missing_backup_fails_before_stopping(self):
        for env in ({"NO_BACKUP": "1"}, {"BAD_DATABASE": "1"}):
            with self.subTest(env=env):
                result = self.run_restore("--force", **env)
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn("stop filedata-backup", (self.work / "docker-calls").read_text())

    def test_restore_failure_resumes_scheduler_and_fails(self):
        result = self.run_restore("--force", FAIL_RESTORE="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("start filedata-backup", (self.work / "docker-calls").read_text())

    def test_transport_runs_complete_remote_restore(self):
        self.stub(
            "gcloud",
            'for arg in "$@"; do command="$arg"; done\n'
            'unset KUTT_JWT_SECRET\nexec bash -c "$command"',
        )
        self.stub("sudo", 'exec "$@"')
        self.stub("jq", 'echo "{}"')
        env = {
            **self.env,
            "SERVICE": "kutt",
            "FORCE": "true",
            "VM_NAME": "test-vm",
            "PROJECT_ID": "test-project",
            "ZONE": "test-zone",
            "DROPBOX_AUTH_TOKEN": "fixture-access",
            "DROPBOX_REFRESH_TOKEN": "fixture-refresh",
            "GPG_PASSPHRASE": "fixture-passphrase",
            "KUTT_JWT_SECRET": 'fixture-$jwt-\'"\\value',
            "EXPECTED_JWT": 'fixture-$jwt-\'"\\value',
        }
        result = subprocess.run(
            [str(TRANSPORT)], cwd=ROOT, env=env, text=True,
            capture_output=True, check=False, timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Kutt restored and responding", result.stdout)
        for value in (
            "fixture-access", "fixture-refresh", "fixture-passphrase",
            env["KUTT_JWT_SECRET"],
        ):
            self.assertNotIn(value, result.stdout + result.stderr)
