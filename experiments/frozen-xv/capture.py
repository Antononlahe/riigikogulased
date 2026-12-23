"""Capture the frozen XV pilot from an explicitly named loopback Docker container.

Use an isolated, unchanging copy of the archive. Run with Python 3.11+ on Linux.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import http.client
import json
from pathlib import Path
import re
import subprocess
import tempfile


def docker(*args: str) -> str:
    return subprocess.check_output(["docker", *args], text=True).strip()


def local_port(container: str) -> int:
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", container):
        raise ValueError("Check container name")
    binding = docker("port", container, "3000/tcp")
    if not re.fullmatch(r"127\.0\.0\.1:\d{1,5}", binding):
        raise ValueError("Use a throwaway web container bound only to 127.0.0.1")
    return int(binding.split(":")[1])


def get(port: int, route: str) -> bytes:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
    try:
        conn.request("GET", route, headers={"Accept-Language": "et", "Accept-Encoding": "identity"})
        response = conn.getresponse()
        data = response.read()
        if response.status != 200 or not data:
            raise RuntimeError(f"Local route {route} returned {response.status}")
        return data
    finally:
        conn.close()


def capture(container: str, dest: Path, routes: list[str]) -> None:
    if dest.exists() or dest.is_symlink():
        raise FileExistsError("Choose a new directory for the unpublished snapshot")
    if not routes or len(set(routes)) != len(routes) or "/" not in routes:
        raise ValueError("Expected distinct local routes including the home page")
    port = local_port(container)
    before = json.loads(get(port, "/api/health"))
    if not before.get("ok") or not before.get("release"):
        raise ValueError("Expected a healthy build with a release ID")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as temp:
        site = Path(temp) / "site"
        assets = site / "_next" / "static"
        assets.mkdir(parents=True)
        docker("cp", container + ":/app/public/.", str(site))
        docker("cp", container + ":/app/.next/static/.", str(assets))
        if any(f.is_symlink() for f in site.rglob("*")):
            raise ValueError("Remove symlinks before publication")
        checks = {}
        for route in routes:
            if not re.fullmatch(r"/[A-Za-z0-9_-]*(?:/[A-Za-z0-9_-]+)*(?:\?year=2023)?", route) or route.startswith("//"):
                raise ValueError(f"Unexpected route {route}")
            rel = (route[1:].replace("?year=", "-") or "index") + ".html"
            target = site / rel
            if target.exists():
                raise ValueError(f"Duplicate path for {route}")
            html = get(port, route)
            if b"<main" not in html or b'__next_error__' in html or b'NEXT_ERROR' in html:
                raise RuntimeError(f"Check the output for {route}")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(html)
            checks[route] = hashlib.sha256(html).hexdigest()
        for asset in sorted(site.rglob("*")):
            if asset.suffix in {".js", ".css", ".svg", ".json", ".html"} and asset.is_file():
                if asset.stat().st_size > 1000 or asset.suffix == ".html":
                    asset.with_suffix(asset.suffix + ".gz").write_bytes(
                        gzip.compress(asset.read_bytes(), compresslevel=6, mtime=0)
                    )
        if json.loads(get(port, "/api/health")) != before:
            raise RuntimeError("The rendering service changed during capture")
        if dest.exists() or dest.is_symlink():
            raise FileExistsError("Snapshot destination exists")
        site.rename(dest)
        print(f"Captured {len(checks)} pages for web release {before['release']}.")
        print("Route manifest SHA-256", hashlib.sha256(json.dumps(checks, sort_keys=True).encode()).hexdigest())


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("container", help="Local Next.js container built with static-only.diff")
    cli.add_argument("output", type=Path, help="New directory for the snapshot")
    cli.add_argument("--routes", type=Path, default=Path(__file__).with_name("routes.json"))
    args = cli.parse_args()
    capture(args.container, args.output, json.loads(args.routes.read_text("utf8")))
