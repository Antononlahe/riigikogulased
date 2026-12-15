"""Git-committed gzip cache of raw verbatim sittings, under cache/api/verbatims/.

The API revises published transcripts. Keep the latest accepted version by sitting ID.
"""

from __future__ import annotations

import gzip
import json
from pathlib import Path

from parteidistsipliin_scraper.archive import compact_json, save_gzip

CACHE_DIR = Path(__file__).resolve().parents[2] / "cache" / "api" / "verbatims"


def _sitting_id(sitting: dict) -> str:
    link = (sitting.get("link") or "").rstrip("/")
    tail = link.rsplit("/", 1)[-1] if link else ""
    return tail or (sitting.get("date") or "unknown").replace(":", "").replace("-", "")


class VerbatimCache:
    def __init__(self, directory: Path | None = None) -> None:
        self.dir = directory or CACHE_DIR

    def has(self, sitting: dict) -> bool:
        return (self.dir / f"{_sitting_id(sitting)}.json.gz").exists()

    def write_sitting(self, sitting: dict) -> bool:
        """Atomically replace edited sittings and avoid rewriting unchanged gzip files."""
        path = self.dir / f"{_sitting_id(sitting)}.json.gz"
        if path.exists():
            with gzip.open(path, "rt", encoding="utf-8") as f:
                if json.load(f) == sitting:
                    return False
        save_gzip(path, compact_json(sitting))
        return True

    def read_all(self) -> list[dict]:
        if not self.dir.exists():
            return []
        out: list[dict] = []
        for path in sorted(self.dir.glob("*.json.gz")):
            with gzip.open(path, "rt", encoding="utf-8") as f:
                out.append(json.load(f))
        return out
