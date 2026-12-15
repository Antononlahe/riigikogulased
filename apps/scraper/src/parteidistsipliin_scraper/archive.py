"""Small, atomic files for source data. Keep the existing archive readable during upgrades."""

import gzip
import json
import os
import tempfile
from pathlib import Path


def atomic_write(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(payload)
    os.replace(f.name, path)


def compact_json(data: object) -> bytes:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()


def save_gzip(path: Path, payload: bytes) -> None:
    atomic_write(path, gzip.compress(payload, compresslevel=6, mtime=0))
