#!/usr/bin/env python3
"""Run one trusted job against PostgreSQL without exposing a port on the server."""

import os
import re
import socket
import subprocess as sp
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import unquote, urlsplit

USERS = {"import": "rk_import", "backup": "rk_backup", "release": "postgres"}


def database_env(role, port, password):
    """The owner URL is used only for the explicit production migration step."""
    if role == "release":
        source = urlsplit(password)
        if (
            source.scheme not in ("postgresql", "postgres")
            or source.username != USERS[role]
            or source.path not in ("", "/", "/postgres")
        ):
            raise ValueError("Check the migration connection settings")
        password = unquote(source.password or "")
    if not password or any(ch in password for ch in "\0\r\n"):
        raise ValueError("Missing or invalid database password")
    # Keep secrets out of the command line, logs and the runner's shared env file.
    return {
        "PGPASSWORD": password,
        "PGCONNECT_TIMEOUT": "20",
        "DATABASE_URL": (
            f"postgresql://{USERS[role]}@127.0.0.1:{port}/postgres"
            "?sslmode=disable&require_auth=scram-sha-256"
        ),
    }


@contextmanager
def master(work, host, host_key, key):
    """Use one pinned SSH connection. Each session can only stream to this DB."""
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.-]*", host):
        raise ValueError("Invalid RK_SSH_HOST")
    if not re.fullmatch(r"ssh-ed25519 [a-zA-Z0-9+/=]+", host_key):
        raise ValueError("Invalid RK_SSH_HOST_KEY")
    identity, known = work / "identity", work / "known"
    identity.write_text(key.rstrip() + "\n")
    known.write_text(f"rk-production {host_key}\n")
    common = [
        "ssh",
        "-F",
        "/dev/null",
        "-T",
        "-S",
        str(work / "control"),
        "-o",
        "BatchMode=yes",
        "-o",
        "IdentitiesOnly=yes",
        "-o",
        "IdentityAgent=none",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        "HostKeyAlias=rk-production",
        "-o",
        "GlobalKnownHostsFile=/dev/null",
        "-o",
        f"UserKnownHostsFile={known}",
        "-o",
        "ConnectTimeout=12",
        "-o",
        "ServerAliveInterval=20",
        "-o",
        "ServerAliveCountMax=3",
        "-o",
        "LogLevel=ERROR",
    ]
    dest = f"rk-actions@{host}"
    with sp.Popen([*common, "-i", str(identity), "-M", "-N", dest], stdin=sp.DEVNULL) as ssh:
        try:
            deadline = time.monotonic() + 25
            while not (work / "control").is_socket():
                if ssh.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError("Could not establish the private database connection")
                time.sleep(0.05)
            identity.unlink()
            yield ssh, [*common, "-o", "ProxyCommand=false", dest, "postgresql"]
        finally:
            ssh.terminate()


def relay(command, env, listener, ssh, stream):
    """Hand each local libpq connection to a separate forced SSH session."""
    children = set()
    listener.settimeout(0.2)
    with sp.Popen(command, env=env) as job:
        try:
            while job.poll() is None:
                if ssh.poll() is not None:
                    raise RuntimeError("The private database connection closed early")
                children = {p for p in children if p.poll() is None}
                try:
                    conn, _ = listener.accept()
                except TimeoutError:
                    continue
                with conn:
                    children.add(sp.Popen(stream, stdin=conn, stdout=conn))
            return job.returncode
        finally:
            if job.poll() is None:
                job.terminate()
            for child in children:
                if child.poll() is None:
                    child.terminate()
                child.wait()


def main(role, *command):
    if role not in USERS or not command:
        raise ValueError("Specify import, backup or release followed by a command")
    key = os.environ.pop("RK_SSH_KEY")
    password = os.environ.pop("RK_DB_SECRET")
    host = os.environ.pop("RK_SSH_HOST")
    host_key = os.environ.pop("RK_SSH_HOST_KEY").strip()
    os.umask(0o077)
    with tempfile.TemporaryDirectory(prefix="rk-") as directory, socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(8)
        env = os.environ | database_env(role, listener.getsockname()[1], password)
        with master(Path(directory), host, host_key, key) as (ssh, stream):
            return relay(command, env, listener, ssh, stream)


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
