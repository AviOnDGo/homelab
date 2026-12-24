import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Iterator


SCRIPT = Path(__file__).resolve().parents[1] / "restore.sh"
MOCK_COMMAND = """#!/usr/bin/env python3
import json
import os
import pathlib
import subprocess
import sys
import time
import types
from typing import Iterator

name = pathlib.Path(sys.argv[0]).name
args = sys.argv[1:]
root = pathlib.Path(os.environ["MOCK_ROOT"])
with (root / "commands").open("a") as log:
    log.write(json.dumps([name] + args) + "\\n")

if name == "timeout":
    try:
        result = subprocess.run(
            args[1:],
            capture_output=True,
            check=False,
            text=True,
            timeout=float(args[0][:-1]),
        )
    except subprocess.TimeoutExpired:
        sys.exit(124)
    sys.stdout.write(result.stdout)
    sys.stderr.write(result.stderr)
    sys.exit(result.returncode)
elif name == "docker":
    if args[0] == "ps":
        print("filedata-backup")
    elif args[:2] == ["volume", "inspect"]:
        sys.exit(0)
    elif args[0] == "inspect":
        if args[-1] == "paperless":
            if os.environ.get("UNHEALTHY_ONCE"):
                status_file = root / "unhealthy-status-seen"
                if status_file.exists():
                    print("healthy")
                else:
                    status_file.touch()
                    print("unhealthy")
            else:
                print("unhealthy" if os.environ.get("UNHEALTHY") else "healthy")
        else:
            print("false" if (root / "stopped").exists() else "true")
    elif args[0] == "stop" and args[1] == "filedata-backup":
        (root / "stopped").touch()
    elif args[0] == "start" and args[1] == "filedata-backup":
        (root / "stopped").unlink(missing_ok=True)
    elif args[0] == "cp":
        (pathlib.Path(args[2]) / "document.pdf").write_text("document")
    elif args[0] == "exec":
        command = args[2:]
        if args[1] == "-i":
            command = args[3:]
            sys.stdin.buffer.read()
        if command[:2] == ["rclone", "size"]:
            print('{"count": 1}')
        elif command[:2] == ["rclone", "lsf"]:
            print("paperless_2026-01-01_00-00-00.sql.zst.gpg")
        elif command[:2] == ["rclone", "cat"]:
            print("backup")
        elif command[0] == "mktemp":
            print("/tmp/mock-paperless-stage")
        elif command[0] == "psql" and "postgres" in command:
            print("1")
        elif command[0] == "document_thumbnails":
            if os.environ.get("THUMBNAIL_REPORTED_FAIL"):
                print("Failed document 42: parser failed")
            sys.exit(int(os.environ.get("THUMBNAIL_COMMAND_FAIL", "0")))
        elif command[0] == "/command/with-contenv":
            class Documents:
                def all(self) -> "Documents":
                    return self

                def iterator(self) -> Iterator[types.SimpleNamespace]:
                    path = root / "thumbnail.webp"
                    mode = os.environ.get("THUMBNAIL", "valid")
                    if mode != "missing":
                        path.write_bytes(b"image" if mode == "valid" else b"")
                    return iter([types.SimpleNamespace(pk=42, thumbnail_path=path)])

            models = types.ModuleType("documents.models")
            models.Document = types.SimpleNamespace(objects=Documents())
            sys.modules["documents"] = types.ModuleType("documents")
            sys.modules["documents.models"] = models
            exec(command[-1])
elif name == "gpg":
    print("dump")
elif name == "zstd":
    sys.stdout.buffer.write(sys.stdin.buffer.read())
elif name == "sleep" and os.environ.get("SLOW_SLEEP"):
    time.sleep(float(args[0]))
"""


class PaperlessRestoreTests(unittest.TestCase):
    def run_restore(
        self, *arguments: str, **settings: str
    ) -> tuple[subprocess.CompletedProcess[str], list[list[str]]]:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            for name in ("docker", "gpg", "zstd", "sleep", "timeout"):
                command = root / name
                command.write_text(MOCK_COMMAND)
                command.chmod(0o755)
            env = os.environ.copy()
            env.update(
                PATH=f"{root}:{env['PATH']}",
                MOCK_ROOT=str(root),
                PASSPHRASE="test",
                RCLONE_SOURCE="container",
                **settings,
            )
            result = subprocess.run(
                [str(SCRIPT), *arguments],
                input="y\n",
                text=True,
                capture_output=True,
                env=env,
                check=False,
            )
            command_log = root / "commands"
            commands = (
                [json.loads(line) for line in command_log.read_text().splitlines()]
                if command_log.exists()
                else []
            )
            return result, commands

    def test_regenerates_and_verifies_before_resuming_backup(self) -> None:
        result, commands = self.run_restore()
        self.assertEqual(result.returncode, 0, result.stderr)
        startup = next(i for i, cmd in enumerate(commands) if "up" in cmd)
        health = next(i for i, cmd in enumerate(commands) if cmd[-1] == "paperless" and "inspect" in cmd)
        health_timeout = next(cmd for cmd in commands if cmd[0] == "timeout")
        regenerate = commands.index(["docker", "exec", "paperless", "document_thumbnails"])
        verify = next(i for i, cmd in enumerate(commands) if "/command/with-contenv" in cmd)
        backup = commands.index(["docker", "start", "filedata-backup"])
        self.assertLess(startup, health)
        self.assertEqual(health_timeout[2:4], ["docker", "inspect"])
        self.assertLessEqual(int(health_timeout[1][:-1]), 300)
        self.assertLess(health, regenerate)
        self.assertLess(regenerate, verify)
        self.assertLess(verify, backup)

    def test_missing_or_empty_thumbnail_fails_without_resuming_backup(self) -> None:
        for thumbnail in ("missing", "empty"):
            with self.subTest(thumbnail=thumbnail):
                result, commands = self.run_restore(THUMBNAIL=thumbnail)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("document IDs: 42", result.stderr)
                self.assertNotIn(["docker", "start", "filedata-backup"], commands)

    def test_regeneration_failure_does_not_resume_backup(self) -> None:
        result, commands = self.run_restore(THUMBNAIL_COMMAND_FAIL="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("thumbnail regeneration failed", result.stderr)
        self.assertNotIn(["docker", "start", "filedata-backup"], commands)
        self.assertFalse(any("/command/with-contenv" in cmd for cmd in commands))

    def test_reported_document_failure_does_not_resume_backup(self) -> None:
        result, commands = self.run_restore(THUMBNAIL_REPORTED_FAIL="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("reported document thumbnail regeneration failures", result.stderr)
        self.assertNotIn(["docker", "start", "filedata-backup"], commands)
        self.assertFalse(any("/command/with-contenv" in cmd for cmd in commands))

    def test_transient_unhealthy_status_recovers(self) -> None:
        result, commands = self.run_restore(UNHEALTHY_ONCE="1", SLOW_SLEEP="1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(["docker", "exec", "paperless", "document_thumbnails"], commands)
        self.assertIn(["docker", "start", "filedata-backup"], commands)

    def test_unhealthy_application_times_out_without_regenerating_or_resuming(
        self,
    ) -> None:
        result, commands = self.run_restore(
            UNHEALTHY="1",
            SLOW_SLEEP="1",
            PAPERLESS_HEALTH_TIMEOUT_SECONDS="2",
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("did not become healthy within 2 seconds", result.stderr)
        self.assertNotIn(["docker", "exec", "paperless", "document_thumbnails"], commands)
        self.assertNotIn(["docker", "start", "filedata-backup"], commands)

    def test_check_only_does_not_regenerate_thumbnails(self) -> None:
        result, commands = self.run_restore("--check-only")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(any("document_thumbnails" in cmd for cmd in commands))

    def test_invalid_health_timeout_fails_before_docker_operations(self) -> None:
        result, commands = self.run_restore(PAPERLESS_HEALTH_TIMEOUT_SECONDS="0")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("must be a positive integer", result.stderr)
        self.assertEqual(commands, [])


if __name__ == "__main__":
    unittest.main()
