import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
import uuid
from pathlib import Path


COMPOSE = Path(__file__).resolve().parents[1] / "docker-compose.yml"
SECRET = "temporary-kutt-test-secret"


@unittest.skipUnless(shutil.which("docker"), "Docker is not installed")
class KuttSecretTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.values = self.root / "values.example"
        self.env = os.environ.copy()
        self.env.pop("KUTT_JWT_SECRET", None)
        self.env.pop("KUTT_DOMAIN", None)
        self.project = f"kutt-secret-test-{uuid.uuid4().hex[:12]}"

    def compose(self, file, *args):
        return subprocess.run(
            [
                "docker", "compose", "--project-name", self.project,
                "--env-file", str(self.values), "-f", str(file), *args,
            ],
            env=self.env,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_requires_nonempty_secret(self):
        for secret in ("", "KUTT_JWT_SECRET=\n"):
            with self.subTest(secret=secret):
                self.values.write_text(secret)
                result = self.compose(COMPOSE, "config", "-q")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("secret", result.stderr)

    def test_secret_string_is_mounted_without_container_environment(self):
        image = subprocess.run(
            ["docker", "image", "inspect", "kutt/kutt:v3.2.6"],
            capture_output=True,
            check=False,
        )
        if image.returncode:
            self.skipTest("Kutt image is not available locally")
        self.values.write_text(f"KUTT_JWT_SECRET={SECRET}\n")
        result = self.compose(COMPOSE, "config", "--format", "json")
        self.assertEqual(result.returncode, 0, result.stderr)
        config = json.loads(result.stdout)
        self.assertNotIn(SECRET, result.stdout)
        service = config["services"]["kutt"]
        service.pop("container_name", None)
        service.pop("networks", None)
        service.pop("volumes", None)
        service["network_mode"] = "none"
        service["command"] = [
            "node", "-e",
            "const fs = require('fs');"
            "const hasSecretEnv = !!(process.env.KUTT_JWT_SECRET || process.env.JWT_SECRET);"
            "const env = require('./server/env');"
            "if (hasSecretEnv ||"
            "env.DEFAULT_DOMAIN !== 'localhost:3000' ||"
            f"fs.readFileSync(process.env.JWT_SECRET_FILE, 'utf8') !== '{SECRET}')"
            "process.exit(1);",
        ]
        config.pop("networks", None)
        config.pop("volumes", None)
        isolated = self.root / "isolated.json"
        isolated.write_text(json.dumps(config))
        result = self.compose(isolated, "run", "--rm", "--no-deps", "kutt")
        self.assertEqual(result.returncode, 0, result.stderr)

        service.pop("command")
        isolated.write_text(json.dumps(config))
        result = self.compose(isolated, "run", "--rm", "-d", "--no-deps", "kutt")
        self.assertEqual(result.returncode, 0, result.stderr)
        container = result.stdout.strip()
        try:
            probe = (
                "require('http').get('http://127.0.0.1:3000/create-admin', "
                "r => { if (r.statusCode !== 200) process.exit(1); r.resume(); })"
                ".on('error', () => process.exit(1));"
            )
            for _ in range(30):
                result = subprocess.run(
                    ["docker", "exec", container, "node", "-e", probe],
                    capture_output=True,
                    check=False,
                )
                if result.returncode == 0:
                    break
                time.sleep(1)
            else:
                self.fail("Kutt did not start with the mounted secret")
        finally:
            subprocess.run(["docker", "stop", container], check=True, capture_output=True)
