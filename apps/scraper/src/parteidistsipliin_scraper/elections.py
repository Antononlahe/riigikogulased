"""Validate RIA snapshots before one atomic publication. Never infer parliamentary service."""

from __future__ import annotations

import hashlib
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from xml.etree import ElementTree as ET

from parteidistsipliin_scraper.election_cache import ElectionCache
from parteidistsipliin_scraper.election_parse import (
    ElectionResult,
    _dob_from_birthday,
    _root,
    normalize_name,
    parse_election,
)

ELECTIONS = {"RK_2023": 15, "RK_2027": 16}


@dataclass(frozen=True)
class Candidate:
    registration: int
    app_id: int | None
    district: int
    district_name: str
    forename: str
    surname: str
    dob: str | None
    party: str | None
    party_name: str


@dataclass
class Release:
    code: str
    generated: datetime
    people: list[Candidate]
    candidate_hash: str
    results: dict[int, ElectionResult]
    results_at: datetime | None = None
    result_hash: str | None = None
    votes: int | None = None
    confirmed: int | None = None
    stations: int | None = None
    electronic: bool | None = None

    @property
    def complete(self) -> bool:
        return bool(self.electronic and self.stations and self.confirmed == self.stations)


def required(node: ET.Element, tag: str) -> str:
    value = (node.findtext(tag) or "").strip()
    if not value:
        raise ValueError(f"Missing {tag}")
    return value


def report(xml: str, code: str, kind: str) -> tuple[ET.Element, datetime, str]:
    root = _root(xml)
    if (
        code not in ELECTIONS
        or root.findtext("electionCode") != code
        or root.findtext("reportType") != kind
    ):
        raise ValueError(f"Unexpected {kind} report for {code}")
    stamp = datetime.fromisoformat(required(root, "generated"))
    if stamp.tzinfo is None:
        raise ValueError("Missing timezone on election report")
    return root, stamp, hashlib.sha256(xml.encode()).hexdigest()


def read_release(code: str, candidates: str, results: str | None) -> Release:
    root, generated, digest = report(candidates, code, "ELECTION_CANDIDATES")
    people = []
    districts = set()
    for district in root.iter("electionDistrict"):
        number = int(required(district, "districtNumber"))
        if number in districts:
            raise ValueError("Duplicate district")
        districts.add(number)
        name = required(district, "districtName")
        before = len(people)
        for party in district.findall("parties/party"):
            party_code = required(party, "partyCode")
            party_name = required(party, "partyName")
            group = party.findall("candidates/candidate")
            if len(group) != int(required(party, "numberOfCandidates")):
                raise ValueError("Party candidate count mismatch")
            for c in group:
                app_id = c.findtext("candidateId")
                people.append(
                    Candidate(
                        int(required(c, "candidateRegNumber")),
                        int(app_id) if app_id else None,
                        number,
                        name,
                        required(c, "forename"),
                        required(c, "surname"),
                        _dob_from_birthday(c.findtext("birthday")),
                        None if party_code == "ÜKSIK" else party_code,
                        party_name,
                    )
                )
        if len(people) - before != int(required(district, "numberOfCandidates")):
            raise ValueError("District candidate count mismatch")
    if districts != set(range(1, 13)):
        raise ValueError("Expected 12 Riigikogu districts")
    ids = [p.app_id for p in people if p.app_id is not None]
    if len(set(ids)) != len(ids) or len({p.registration for p in people}) != len(people):
        raise ValueError("Duplicate candidate identifier")
    release = Release(code, generated, people, digest, {})
    if not results:
        return release

    root, release.results_at, release.result_hash = report(results, code, "RESULTS")
    national = [e for e in root.iter("electionResult") if e.findtext("ehakCode") == "0000"]
    if len(national) != 1:
        raise ValueError("Expected one national result block")
    stats = national[0].find("statistics")
    totals = national[0].find("votesAndMandates")
    if stats is None or totals is None:
        raise ValueError("Missing national statistics")
    release.votes = int(required(stats, "votes"))
    release.confirmed = int(required(stats, "confirmedPollingStationsCount"))
    release.stations = int(required(stats, "totalPollingStationsCount"))
    counted = required(stats, "eVotesCounted")
    if not 0 <= release.confirmed <= release.stations or counted not in ("true", "false"):
        raise ValueError("Invalid count progress")
    release.electronic = counted == "true"
    for group in totals:
        rows = group.findall("candidates/candidate")
        if sum(int(required(r, "votes")) for r in rows) != int(required(group, "votes")):
            raise ValueError("Party vote total mismatch")
        if any(required(r, "elected") not in ("true", "false") for r in rows):
            raise ValueError("Invalid elected flag")
        if sum(r.findtext("elected") == "true" for r in rows) != int(
            required(group, "numberOfMandates")
        ):
            raise ValueError("Mandate total mismatch")
    by_id = {p.app_id: p for p in people if p.app_id is not None}
    by_reg = {p.registration: p for p in people}
    # A missing candidateId is permitted by the candidate schema. Require the
    # registration number, name, district and party to agree before linking.
    registrations = {
        required(r, "applicationId"): int(required(r, "registrationNumber"))
        for r in totals.findall("*/candidates/candidate")
    }
    for result in parse_election(results, candidates):
        if not result.app_id or result.personal_votes < 0:
            raise ValueError("Invalid candidate result")
        reg = registrations[result.app_id]
        p = by_id.get(int(result.app_id)) or by_reg.get(reg)
        if (
            p is None
            or p.registration != reg
            or reg in release.results
            or p.app_id not in (None, int(result.app_id))
            or p.district != result.district_number
            or p.party != result.party_code
            or normalize_name(f"{p.forename} {p.surname}") != result.norm_name
        ):
            raise ValueError(f"Candidate mismatch at registration {reg}")
        release.results[reg] = result
    rows = list(release.results.values())
    if (
        not rows
        or len(rows) != len(registrations)
        or sum(r.personal_votes for r in rows) != release.votes
    ):
        raise ValueError("National vote total or ID count mismatch")
    winners = sum(r.elected for r in rows)
    if winners > 101 or (release.complete and (winners != 101 or len(rows) != len(people))):
        raise ValueError("Inconsistent seat or candidate count")
    return release


def check_update(old: dict, new: Release) -> None:
    if new.generated < old["candidates_at"]:
        raise ValueError("Stale candidate list")
    if old["results_at"] and (not new.results_at or new.results_at < old["results_at"]):
        raise ValueError("Missing or stale election result")
    if old["results_at"] and (
        (old["evotes_counted"] and not new.electronic)
        or (new.confirmed or 0) < old["confirmed_stations"]
        or (old["confirmed_stations"] == old["total_stations"] and not new.complete)
    ):
        raise ValueError("Count progress regressed")
    if (
        new.generated == old["candidates_at"]
        and new.candidate_hash != old["candidates_hash"]
        or new.results_at == old["results_at"]
        and new.result_hash != old["results_hash"]
    ):
        raise ValueError("Conflicting election releases with the same timestamp")


def publish(conn, release: Release) -> int:
    """Serialize writers per election and replace one snapshot within the caller's transaction."""
    code = release.code
    conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (code,))
    old = conn.execute("SELECT * FROM election_releases WHERE election_code=%s", (code,)).fetchone()
    if (
        not release.people
        and old
        and conn.execute(
            "SELECT FROM candidacies WHERE election_code=%s LIMIT 1",
            (code,),
        ).fetchone()
        is not None
    ):
        raise ValueError("Refusing to erase a published candidate list")
    if old:
        check_update(old, release)
    members = conn.execute("SELECT id,riigikogu_id,full_name,date_of_birth FROM members").fetchall()
    key_to_ids: dict[tuple[str, str], list[int]] = {}
    reviewed = ElectionCache().verified_members(code, release.candidate_hash)
    by_uuid = {m["riigikogu_id"]: m for m in members}
    for member in members:
        if member["date_of_birth"] is None:
            continue
        key = (normalize_name(member["full_name"]), member["date_of_birth"].isoformat())
        key_to_ids.setdefault(key, []).append(member["id"])
    overrides = {
        r["app_id"]: r["id"]
        for r in conn.execute(
            """SELECT l.app_id, m.id FROM candidate_links l JOIN members m USING(riigikogu_id)
           WHERE election_code=%s""",
            (code,),
        )
    }
    counts = Counter((normalize_name(f"{p.forename} {p.surname}"), p.dob) for p in release.people)
    data = []
    for p in release.people:
        r = release.results.get(p.registration)
        app_id = int(r.app_id) if r and r.app_id else p.app_id
        key = (normalize_name(f"{p.forename} {p.surname}"), p.dob)
        ids = key_to_ids.get(key, [])
        mid = overrides.get(app_id)
        reference = by_uuid.get(reviewed.get(app_id))
        if mid is None and reference:
            # Explicit, release-specific review can resolve historical name
            # changes and former MPs absent from the archived biography data.
            dob = reference["date_of_birth"]
            if dob is None or dob.isoformat() == p.dob:
                mid = reference["id"]
        elif mid is None and len(ids) == counts[key] == 1:
            mid = ids[0]
        data.append(
            (
                code,
                p.registration,
                app_id,
                p.district,
                p.district_name,
                p.forename,
                p.surname,
                p.party,
                p.party_name,
                mid,
                r.personal_votes if r else None,
                r.elected if r else None,
                r.mandate_type if r else None,
                r.quota if r else None,
            )
        )

    conn.execute(
        """INSERT INTO election_releases
           (election_code,candidates_at,results_at,candidates_hash,results_hash,confirmed_stations,
            total_stations,evotes_counted,total_votes)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
           ON CONFLICT(election_code) DO UPDATE SET
             candidates_at=excluded.candidates_at,results_at=excluded.results_at,
             candidates_hash=excluded.candidates_hash,results_hash=excluded.results_hash,
             confirmed_stations=excluded.confirmed_stations,total_stations=excluded.total_stations,
             evotes_counted=excluded.evotes_counted,total_votes=excluded.total_votes,checked_at=now()
        """,
        (
            code,
            release.generated,
            release.results_at,
            release.candidate_hash,
            release.result_hash,
            release.confirmed,
            release.stations,
            release.electronic,
            release.votes,
        ),
    )
    if old and (old["candidates_hash"], old["results_hash"]) == (
        release.candidate_hash,
        release.result_hash,
    ):
        links = {
            r["registration"]: r["member_id"]
            for r in conn.execute(
                "SELECT registration,member_id FROM candidacies WHERE election_code=%s",
                (code,),
            )
        }
        changed = [(r[9], code, r[1]) for r in data if links.get(r[1]) != r[9]]
        if len(links) == len(data):
            if changed:
                with conn.cursor() as cur:
                    # Clear outgoing links first so a corrected pair can swap UUIDs.
                    cur.execute(
                        "UPDATE candidacies SET member_id=NULL WHERE election_code=%s "
                        "AND registration=ANY(%s)",
                        (code, [r[2] for r in changed]),
                    )
                    cur.executemany(
                        "UPDATE candidacies SET member_id=%s WHERE election_code=%s "
                        "AND registration=%s",
                        changed,
                    )
            return len(changed)
    if not data:
        return 0
    conn.execute("DELETE FROM candidacies WHERE election_code=%s", (code,))
    with conn.cursor() as cur:
        cur.executemany(
            """INSERT INTO candidacies
               (election_code,registration,app_id,district_number,district_name,forename,surname,
                party_code,party_name,member_id,personal_votes,elected,mandate_type,quota)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            data,
        )
    return len(data)


def activate(conn, code: str, declared_on, roster_number: int, roster_count: int) -> None:
    """Explicit operator action after the official declaration. Never driven by feed progress."""
    from parteidistsipliin_scraper.terms import today

    if code != "RK_2027" or roster_number != ELECTIONS[code] or roster_count != 101:
        raise ValueError("Expected the complete XVI roster")
    if not datetime(2027, 3, 7).date() < declared_on <= today():
        raise ValueError("Use the official declaration date after polling, never a future date")
    conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (code,))
    term = conn.execute(
        "SELECT * FROM riigikogu_terms WHERE election_code=%s FOR UPDATE",
        (code,),
    ).fetchone()
    if term["published"]:
        if term["declared_on"] != declared_on:
            raise ValueError("Published declaration date cannot be changed by this command")
        return
    results = conn.execute(
        """SELECT count(*) AS seats FROM candidacies c JOIN election_releases r
            USING(election_code) WHERE c.election_code=%s AND c.elected
            AND c.mandate_type IS NOT NULL AND r.evotes_counted
            AND r.confirmed_stations=r.total_stations AND r.total_stations>0""",
        (code,),
    ).fetchone()
    if results["seats"] != 101:
        raise ValueError("Require a reconciled, complete result with 101 elected mandates")
    conn.execute(
        "UPDATE riigikogu_terms SET ended_on=%s WHERE published AND ended_on IS NULL",
        (declared_on,),
    )
    conn.execute(
        """UPDATE service_periods SET ended_on=%s
           WHERE term_number=15 AND ended_on IS NULL""",
        (declared_on,),
    )
    conn.execute(
        """UPDATE riigikogu_terms SET declared_on=%s, published=true
           WHERE election_code=%s""",
        (declared_on, code),
    )


def record_poll(conn, code: str, ok: bool) -> None:
    conn.execute(
        """INSERT INTO election_poll_status(election_code,succeeded)
           VALUES (%s,%s) ON CONFLICT(election_code) DO UPDATE SET
             attempted_at=now(),succeeded=excluded.succeeded""",
        (code, ok),
    )
