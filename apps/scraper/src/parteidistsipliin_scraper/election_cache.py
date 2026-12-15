from __future__ import annotations

import gzip
import hashlib
import json
from pathlib import Path

from parteidistsipliin_scraper.archive import atomic_write, save_gzip

CACHE_DIR = Path(__file__).resolve().parents[2] / "cache" / "election"


class ElectionCache:
    """Private, content-addressed snapshots with legacy XML replay support."""

    def __init__(self, directory: Path | None = None) -> None:
        self.dir = directory or CACHE_DIR

    def _path(self, election_code: str, file: str) -> Path:
        return self.dir / election_code / f"{file}.xml"

    def verified_members(self, code: str, candidate_hash: str) -> dict[int, str]:
        """Only reuse reviewed public identifiers for the exact candidate release."""
        path = self.dir / code / "verified-members.json"
        if not path.exists():
            return {}
        reviewed = json.loads(path.read_bytes())
        if reviewed["candidate_hash"] != candidate_hash:
            return {}
        return {int(k): v for k, v in reviewed["links"].items()}

    def archive(self, code: str, candidates: str, results: str | None) -> None:
        # Content-addressed blobs plus an atomic pointer, so a failed poll never
        # mixes file generations and identical releases take no extra space.
        folder = self.dir / code
        manifest: dict[str, str] = {}
        for name, xml in [("ELECTION_CANDIDATES", candidates), ("RESULTS", results)]:
            if not xml:
                continue
            payload = xml.encode()
            digest = hashlib.sha256(payload).hexdigest()
            path = folder / f"{digest}.xml.gz"
            if not path.exists():
                save_gzip(path, payload)
            manifest[name] = digest
        atomic_write(folder / "current.json", json.dumps(manifest).encode())

    def read(self, election_code: str, file: str) -> str | None:
        p = self._path(election_code, file)
        pointer = p.parent / "current.json"
        if pointer.exists():
            digest = json.loads(pointer.read_bytes()).get(file)
            if not digest:
                return None
            payload = gzip.decompress((p.parent / f"{digest}.xml.gz").read_bytes())
            if hashlib.sha256(payload).hexdigest() != digest:
                raise ValueError("Election archive digest mismatch")
            return payload.decode()
        return p.read_text(encoding="utf-8") if p.exists() else None
