import os
import socket
import subprocess as sp
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock
from urllib.parse import urlparse

from with_database import database_env, master, relay

ROOT = Path(__file__).parent.resolve()


class ConnectionTests(unittest.TestCase):
    def test_isolated_roles_and_no_password_in_arguments(self):
        for role in ("import", "backup"):
            env = database_env(role, 15432, "example")
            url = urlparse(env["DATABASE_URL"])
            self.assertEqual((url.hostname, url.port), ("127.0.0.1", 15432))
            self.assertEqual(url.username, "rk_" + role)
            self.assertIsNone(url.password)
            self.assertEqual(env["PGPASSWORD"], "example")
            self.assertIn("require_auth=scram-sha-256", url.query)

    def test_owner_ignores_old_address_and_query_parameters(self):
        env = database_env(
            "release", 16333, "postgres://postgres:x%2Fy@old.invalid/postgres?host=unused"
        )
        self.assertEqual(env["PGPASSWORD"], "x/y")
        self.assertEqual(
            env["DATABASE_URL"],
            "postgresql://postgres@127.0.0.1:16333/postgres?sslmode=disable&require_auth=scram-sha-256",
        )

    def test_invalid_settings_stop_before_connecting(self):
        for value in ("", "postgres://writer:test@old/postgres", "postgres://postgres@old"):
            with self.assertRaises(ValueError):
                database_env("release", 12345, value)
        with self.assertRaises(ValueError):
            database_env("backup", 12345, "")
        for host, key in (("-oSomething", "ssh-ed25519 test"), ("host", "bad\nkey")):
            with self.assertRaises(ValueError), master(ROOT, host, key, "unused"):
                self.fail("Invalid SSH settings were accepted")

    def test_relay_passes_two_connections_and_the_command_exit_code(self):
        client = """
import socket, sys
for data in [b"one", b"two"]:
    with socket.create_connection(("127.0.0.1", int(sys.argv[1])), timeout=5) as conn:
        conn.sendall(data)
        assert conn.recv(32) == data
sys.exit(17)
"""
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(2)
            command = [sys.executable, "-c", client, str(listener.getsockname()[1])]
            ssh = Mock()
            ssh.poll.return_value = None
            self.assertEqual(relay(command, os.environ.copy(), listener, ssh, ["cat"]), 17)

    def test_stream_refuses_other_operations(self):
        for args, requested in (([], "postgresql"), (["-c", "db-stream"], "other")):
            proc = sp.run(
                ["sh", ROOT / "server/db-stream", *args],
                env={"SSH_ORIGINAL_COMMAND": requested},
                capture_output=True,
            )
            self.assertEqual(proc.returncode, 64)
            self.assertEqual(proc.stdout, b"")


class ScheduleTests(unittest.TestCase):
    def invoke(self, command, day="2", fail="", code=0):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            uv = folder / "uv"
            uv.write_text(
                "#!/bin/bash\n"
                'while [[ "$1" != parteidistsipliin-scraper ]]; do shift || exit 99; done\n'
                'shift\nprintf "%s\\n" "$*" >> calls\n'
                'if [[ "$1" = "$FAIL" ]]; then exit 29; fi\n'
            )
            date = folder / "date"
            date.write_text('#!/bin/sh\necho "$DAY"\n')
            for path in (uv, date):
                path.chmod(0o700)
            r = sp.run(
                ["bash", ROOT / "scrape.sh"],
                cwd=work,
                env={
                    "PATH": f"{work}:/usr/bin:/bin",
                    "DAY": day,
                    "FAIL": fail,
                    "HAS_RECIPIENT": "true",
                    "SCRAPER_COMMAND": command,
                },
                capture_output=True,
                timeout=5,
            )
            self.assertEqual(r.returncode, code, r.stderr)
            return (folder / "calls").read_text().splitlines()

    def test_daily_and_sunday(self):
        daily = ["daily", "members", "speeches", "verbatims", "election --refresh"]
        self.assertEqual(self.invoke("daily"), daily)
        self.assertEqual(
            self.invoke("daily", day="7"),
            daily
            + [
                "photos --files-only",
                "erakond --refresh",
                "profiles --refresh",
                "eurovoc --refresh",
                "signatures",
            ],
        )

    def test_status_and_manual(self):
        self.assertEqual(self.invoke("status"), ["status"])
        backfill = "backfill --from 2026-10-01 --to 2026-10-02"
        self.assertEqual(self.invoke(backfill), [backfill])
        activate = "activate-term --declared-on 2027-03-20"
        self.assertEqual(self.invoke(activate)[:2], ["election --refresh", activate])

    def test_stop_after_a_failed_step(self):
        self.assertEqual(self.invoke("daily", fail="members", code=29), ["daily", "members"])


if __name__ == "__main__":
    unittest.main()
