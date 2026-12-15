"""JSON replay archive of API responses, under apps/scraper/cache/api/.

- ``votings/YYYY-MM.jsonl.gz`` (or legacy ``votings.jsonl``) -- one response per line.
- ``plenary-members.json`` -- the raw `/api/plenary-members` array (a snapshot).
- ``sessions.json`` -- the raw `/api/sessions` array (a snapshot).

The Riigikogu archive is immutable, so once a voting is cached we never refetch it.
``rebuild`` replays the cache into the database with no network.
"""

from __future__ import annotations

import gzip
import json
from datetime import date
from pathlib import Path

from parteidistsipliin_scraper.api_models import PlenaryMember, Session, Voting
from parteidistsipliin_scraper.archive import compact_json, save_gzip

CACHE_DIR = Path(__file__).resolve().parents[2] / "cache" / "api"


class ApiVoteCache:
    """Append-only JSON cache of votings + a members snapshot."""

    def __init__(self, directory: Path | None = None) -> None:
        self.dir = directory or CACHE_DIR
        self.votings_file = self.dir / "votings.jsonl"
        self.members_file = self.dir / "plenary-members.json"
        self.members_extra_file = self.dir / "plenary-members-extra.json"
        self.sessions_file = self.dir / "sessions.json"
        self.speeches_file = self.dir / "speech-stats.json"
        self.months = self.dir / "votings"
        self._seen: dict[str, bytes] | None = None

    @property
    def records(self) -> dict[str, bytes]:
        # Only load the voting archive for commands that actually use it.
        if self._seen is None:
            rows: dict[str, bytes] = {}
            paths = [self.votings_file, *sorted(self.months.glob("*.jsonl.gz"))]
            for path in paths:
                if not path.exists():
                    continue
                opener = gzip.open if path.suffix == ".gz" else open
                with opener(path, "rb") as f:
                    for line in f:
                        if line.strip():
                            key = json.loads(line)["uuid"]
                            if key in rows and rows[key] != line.strip():
                                raise ValueError(f"Conflicting archived votes for {key}")
                            rows[key] = line.strip()
            self._seen = rows
        return self._seen

    def has(self, uuid: str) -> bool:
        return uuid in self.records

    def get_voting(self, uuid: str) -> dict | None:
        row = self.records.get(uuid)
        return json.loads(row) if row else None

    def append_voting(self, raw: dict) -> None:
        self.append_many([raw])

    def append_many(self, votings: list[dict]) -> None:
        changed: dict[str, list[bytes]] = {}
        for raw in votings:
            key = raw["uuid"]
            if self.has(key):
                continue
            month = date.fromisoformat(raw["startDateTime"][:10]).strftime("%Y-%m")
            # Keep all fields used by the importer, omit upstream account IDs,
            # embedded resources and repeated API links in the public replay files.
            vote = Voting.model_validate(raw)
            row = compact_json(vote.model_dump(mode="json", exclude_none=True))
            self.records[key] = row
            changed.setdefault(month, []).append(row)
        for month, rows in changed.items():
            path = self.months / f"{month}.jsonl.gz"
            if path.exists():
                rows.extend(gzip.decompress(path.read_bytes()).splitlines())
            rows.sort(key=lambda r: json.loads(r)["startDateTime"])
            save_gzip(path, b"\n".join(rows) + b"\n")

    def write_members(self, raw: list[dict]) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        self.members_file.write_text(
            json.dumps(raw, ensure_ascii=False, indent=0), encoding="utf-8"
        )

    def archive_roster(self, raw: list[dict], term: int, declared_on: date, day: date) -> None:
        # Keep each observed change in the private archive. Include declaration
        # evidence so a restore never infers it from the date of the first sitting.
        payload = compact_json({"declared_on": str(declared_on), "members": raw})
        folder = self.dir / "rosters" / str(term)
        previous = sorted(folder.glob("*.json.gz"))
        if previous and gzip.decompress(previous[-1].read_bytes()) == payload:
            return
        save_gzip(folder / f"{day}.json.gz", payload)

    def _rosters(self) -> list[Path]:
        # A private copy takes precedence over a stripped public snapshot of
        # the same day. Sort by date rather than by the location of the file.
        paths = {
            (path.parent.name, path.name): path
            for folder in ("public-rosters", "rosters")
            for path in (self.dir / folder).glob("*/*.json.gz")
        }
        return [paths[key] for key in sorted(paths)]

    def _snapshot(self, path: Path) -> tuple[date, list[PlenaryMember]]:
        data = json.loads(gzip.decompress(path.read_bytes()))
        rows = data["members"]
        if path.parent.parent.name == "public-rosters":
            # Preserve the older biography fields when replaying a public
            # roster, which only carries parliamentary service information.
            older = {m.uuid: m.model_dump() for m in self.read_members(legacy=True)}
            rows = [{**older.get(m["uuid"], {}), **m} for m in rows]
        return date.fromisoformat(data["declared_on"]), [
            PlenaryMember.model_validate(m) for m in rows
        ]

    def roster_snapshots(self):
        for path in self._rosters():
            declared_on, members = self._snapshot(path)
            yield (int(path.parent.name), date.fromisoformat(path.name[:10]), declared_on, members)

    def read_service_history(self) -> list[dict]:
        """Public mandate intervals from the per-member parliamentary history."""
        return [json.loads(p.read_bytes()) for p in sorted((self.dir / "service").glob("*.json"))]

    def write_sessions(self, raw: list[dict]) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        self.sessions_file.write_text(
            json.dumps(raw, ensure_ascii=False, indent=0), encoding="utf-8"
        )

    def read_sessions(self) -> list[Session]:
        if not self.sessions_file.exists():
            return []
        raw = json.loads(self.sessions_file.read_text(encoding="utf-8"))
        return [Session.model_validate(s) for s in raw]

    def read_votings(self) -> list[Voting]:
        """Every cached voting as a Voting, sorted chronologically by startDateTime."""
        votings = [Voting.model_validate_json(line) for line in self.records.values()]
        votings.sort(key=lambda v: v.startDateTime)
        return votings

    def read_members(self, *, legacy: bool = False) -> list[PlenaryMember]:
        if not legacy:
            paths = self._rosters()
            if paths:
                return self._snapshot(paths[-1])[1]
        if not self.members_file.exists():
            return []
        raw = json.loads(self.members_file.read_text(encoding="utf-8"))
        return [PlenaryMember.model_validate(m) for m in raw]

    def write_members_extra(self, raw: list[dict]) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        save_gzip(self.members_extra_file.with_suffix(".json.gz"), compact_json(raw))

    def read_members_extra(self) -> list[PlenaryMember]:
        path = self.members_extra_file.with_suffix(".json.gz")
        if path.exists():
            raw = json.loads(gzip.decompress(path.read_bytes()))
        elif self.members_extra_file.exists():
            raw = json.loads(self.members_extra_file.read_bytes())
        else:
            return []
        return [PlenaryMember.model_validate(m) for m in raw]

    def write_speeches(self, raw: list[dict], term: int = 15) -> None:
        """Snapshot of /api/statistics/speeches/plenary (per-member speech counts)."""
        self.dir.mkdir(parents=True, exist_ok=True)
        path = self.dir / f"speech-stats-{term}.json"
        path.write_text(json.dumps(raw, ensure_ascii=False, indent=0), encoding="utf-8")

    def read_speeches(self, term: int = 15) -> list[dict]:
        path = self.dir / f"speech-stats-{term}.json"
        if term == 15 and not path.exists():
            path = self.speeches_file
        return json.loads(path.read_bytes()) if path.exists() else []

    def __len__(self) -> int:
        return len(self.records)
