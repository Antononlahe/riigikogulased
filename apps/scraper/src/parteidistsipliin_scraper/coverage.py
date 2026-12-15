"""Reconcile the cache, physical database and optional official vote list by ID."""

from __future__ import annotations

from collections import Counter
from datetime import date

from parteidistsipliin_scraper import db, terms
from parteidistsipliin_scraper.api_cache import ApiVoteCache
from parteidistsipliin_scraper.api_client import ApiClient
from parteidistsipliin_scraper.api_models import SittingGroup
from parteidistsipliin_scraper.verbatim_cache import VerbatimCache
from parteidistsipliin_scraper.verbatim_parse import parse_sitting


async def official_votes(ranges) -> dict[str, int]:
    result = {}
    async with ApiClient() as client:
        for lo, hi in ranges:
            groups = await client.get_json(
                "/api/votings", {"startDate": str(lo), "endDate": str(hi)}
            )
            for group in map(SittingGroup.model_validate, groups):
                for v in group.votings:
                    if not group.membership or v.uuid in result:
                        raise ValueError(f"Missing term or duplicate official vote {v.uuid}")
                    result[v.uuid] = group.membership
    return result


def compare(label: str, expected: dict, actual: dict) -> None:
    missing = expected.keys() - actual.keys()
    unexpected = actual.keys() - expected.keys()
    changed = {k for k in expected.keys() & actual.keys() if expected[k] != actual[k]}
    if missing or unexpected or changed:
        sample = sorted(missing | unexpected | changed)[:5]
        raise ValueError(
            f"{label}: {len(missing)} missing, {len(unexpected)} extra, "
            f"{len(changed)} conflicting. Examples: {sample}"
        )


def speaker_names(conn, number: int):
    names = db.member_name_to_id(conn, number)
    if "Luisa Värk" in names:
        names.setdefault("Luisa Rõivas", names["Luisa Värk"])
    return names


def verify(conn, start: date, end: date, official: dict | None, *, speeches: bool) -> dict:
    cache = ApiVoteCache()
    sessions = cache.read_sessions()
    expected = {}
    monthly = Counter()
    for v in cache.read_votings():
        day = v.startDateTime.date()
        if start <= day <= end:
            expected[v.uuid] = terms.vote_session(v, sessions)[0]
            monthly[day.strftime("%Y-%m")] += 1
    if official is not None:
        compare("official list vs archived votes", official, expected)
    rows = conn.execute(
        """SELECT v.riigikogu_uuid::text id,t.number,s.session_id,se.term_id=s.term_id linked
           FROM votes v LEFT JOIN sittings s ON s.id=v.sitting_id
           LEFT JOIN riigikogu_terms t ON t.id=s.term_id
           LEFT JOIN sessions se ON se.id=s.session_id
           WHERE v.voted_at::date BETWEEN %s AND %s""",
        (start, end),
    ).fetchall()
    compare("vote archive vs database", expected, {r["id"]: r["number"] for r in rows})
    bad = [r["id"] for r in rows if not r["linked"]]
    if bad:
        raise ValueError(f"{len(bad)} missing or conflicting sessions. Examples: {bad[:5]}")
    report = {"votes": len(rows), "monthly": dict(sorted(monthly.items()))}
    if speeches:
        periods = terms.published_terms(conn)
        names = {p["number"]: speaker_names(conn, p["number"]) for p in periods}
        archived = {}
        for sitting in VerbatimCache().read_all():
            day = date.fromisoformat(sitting["date"][:10])
            if not start <= day <= end:
                continue
            number = terms.term_for_day(periods, day)
            if sitting.get("membership") not in (None, number):
                raise ValueError(f"Wrong transcript term on {day}")
            for r in parse_sitting(sitting, names[number]):
                archived[r.speech_key] = (day, number, r.member_id)
        stored = {
            r["speech_key"]: (r["sitting_date"], r["term_number"], r["member_id"])
            for r in conn.execute(
                """SELECT speech_key,sitting_date,term_number,member_id FROM member_speeches
                       WHERE sitting_date BETWEEN %s AND %s""",
                (start, end),
            )
        }
        compare("transcript archive vs database", archived, stored)
        report["speeches"] = len(stored)
    return report
