"""Reconcile the cache, physical database and optional official vote list by ID."""

from __future__ import annotations

import hashlib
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
    return db.member_name_to_id(conn, number)


def service_windows(conn) -> dict:
    """Load once for a whole import. PostgreSQL combines adjacent board and MP roles."""
    return {
        (r["term_number"], r["member_id"]): r["served"]
        for r in conn.execute("SELECT term_number,member_id,served FROM service_windows")
    }


def serving_speakers(names, windows, number: int, day: date):
    # Members confirmed by ballots alone may still be missing a dated roster.
    # Preserve their records until there is evidence that excludes a day.
    return {
        name: mid
        for name, mid in names.items()
        if (number, mid) not in windows or any(day in period for period in windows[number, mid])
    }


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
        windows = service_windows(conn)
        archived = {}
        for sitting in VerbatimCache().read_all():
            day = date.fromisoformat(sitting["date"][:10])
            if not start <= day <= end:
                continue
            number = terms.term_for_day(periods, day)
            if sitting.get("membership") not in (None, number):
                raise ValueError(f"Wrong transcript term on {day}")
            speakers = serving_speakers(names[number], windows, number, day)
            for r in parse_sitting(sitting, speakers):
                archived[r.speech_key] = (
                    day,
                    number,
                    r.member_id,
                    hashlib.sha256(r.text.encode()).hexdigest(),
                )
        stored = {
            r["speech_key"]: (r["sitting_date"], r["term_number"], r["member_id"], r["digest"])
            for r in conn.execute(
                """SELECT speech_key,sitting_date,term_number,member_id,
                          encode(sha256(convert_to(text,'UTF8')),'hex') AS digest
                   FROM searchable_speeches
                       WHERE sitting_date BETWEEN %s AND %s""",
                (start, end),
            )
        }
        compare("transcript archive vs database", archived, stored)
        report["speeches"] = len(stored)
    return report


def status(conn, cache: ApiVoteCache) -> dict:
    """Aggregate readiness report for both the legacy and current production schema."""
    conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
    conn.execute("SET LOCAL statement_timeout = '20s'")
    conn.execute("SET LOCAL lock_timeout = '2s'")
    report = conn.execute(
        """SELECT (SELECT max(version) FROM schema_migrations) AS schema_version,
           (SELECT count(*) FROM members WHERE active) AS active_members,
           pg_total_relation_size('member_speeches') AS speech_storage_bytes,
           (SELECT count(*) FROM member_speeches) AS speeches,
           (SELECT max(sitting_date) FROM member_speeches) AS latest_transcript,
           (SELECT max(period_end) FROM member_speech_stats) AS latest_speech_stats,
           (SELECT count(*) FROM member_expenses) AS expenses,
           (SELECT count(*) FROM ballots) AS ballots,
           (SELECT count(*) FROM member_committee_terms WHERE started_on IS NULL)
             AS undated_committees,
           (SELECT count(*) FROM (
              SELECT FROM member_committee_terms WHERE started_on IS NULL
              GROUP BY member_id,committee_id HAVING count(*)>1
           ) duplicates) AS duplicate_committees,
           count(*) AS votes, max(v.voted_at)::date AS latest_vote,
           count(*) FILTER(WHERE s.term_id IS NULL) AS missing_terms,
           count(*) FILTER(WHERE se.id IS NULL) AS missing_sessions,
           count(*) FILTER(WHERE se.id IS NOT NULL AND se.term_id<>s.term_id) AS term_conflicts
           FROM votes v LEFT JOIN sittings s ON s.id=v.sitting_id
           LEFT JOIN sessions se ON se.id=s.session_id"""
    ).fetchone()
    stored = {r["id"] for r in conn.execute("SELECT riigikogu_uuid::text id FROM votes")}
    report["missing_archived_votes"] = len(cache.records.keys() - stored)
    if report["schema_version"] >= "0029":
        report["through"] = {
            r["source"]: r["through_date"]
            for r in conn.execute("SELECT source,through_date FROM import_progress")
        }
    if report["schema_version"] >= "0032":
        report.update(
            conn.execute(
                """SELECT count(*) FILTER (WHERE superseded) AS superseded_speeches,
                      count(*) FILTER (WHERE search IS NOT NULL) AS legacy_vectors,
                      (SELECT count(*) FROM searchable_speeches) AS searchable_speeches
               FROM member_speeches"""
            ).fetchone()
        )
    return report
