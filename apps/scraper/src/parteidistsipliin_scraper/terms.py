"""Parliamentary service and term boundaries. End dates are exclusive."""

from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

from parteidistsipliin_scraper.api_models import PlenaryMember, Voting
from parteidistsipliin_scraper.enrich import map_sitting_to_session


def today() -> date:
    return datetime.now(ZoneInfo("Europe/Tallinn")).date()


def vote_session(voting: Voting, sessions):
    mapped = map_sitting_to_session(voting.startDateTime.date(), sessions)
    if mapped and voting.membership and mapped.membership != voting.membership:
        raise ValueError(f"{voting.uuid}: list term conflicts with session")
    term = voting.membership or (mapped.membership if mapped else None)
    if not term or not voting.sitting:
        raise ValueError(f"{voting.uuid}: cannot determine sitting and term")
    return term, mapped


def roster_term(listed: list[PlenaryMember]) -> int:
    numbers = {
        m.plenaryMembership.membershipNumber if m.plenaryMembership else None for m in listed
    }
    if not listed or len(numbers) != 1 or None in numbers:
        raise ValueError("Missing or mixed terms in roster")
    if len({m.uuid for m in listed}) != len(listed):
        raise ValueError("Duplicate roster UUID")
    return int(numbers.pop())


def published_terms(conn) -> list[dict]:
    return conn.execute("SELECT * FROM riigikogu_terms WHERE published ORDER BY number").fetchall()


def term_for_day(terms: list[dict], day: date) -> int:
    matches = [
        t["number"]
        for t in terms
        if t["declared_on"] <= day and (not t["ended_on"] or day < t["ended_on"])
    ]
    if len(matches) != 1:
        raise ValueError(f"No unambiguous declared term on {day}")
    return matches[0]


def record_service(conn, mid: int, term: int, m: PlenaryMember, active: bool) -> None:
    pm = m.plenaryMembership
    start = pm.startDate if pm and pm.membershipNumber == term else None
    role = pm.role.code if start and pm.role else None
    conn.execute(
        """INSERT INTO member_terms
              (term_number,member_id,active,confirmed,mandate_started_on,board_role,seniority_days)
           VALUES (%s,%s,%s,%s,%s,%s,%s)
           ON CONFLICT (term_number,member_id) DO UPDATE SET
             active=excluded.active,
             confirmed=member_terms.confirmed OR excluded.confirmed,
             mandate_started_on=coalesce(excluded.mandate_started_on,member_terms.mandate_started_on),
             board_role=excluded.board_role, seniority_days=excluded.seniority_days""",
        (
            term,
            mid,
            active,
            active or start is not None,
            start,
            role if role in ("ESIMEES", "ASEESIMEES") else None,
            m.parliamentSeniority,
        ),
    )
    if active and start:
        conn.execute(
            """UPDATE service_periods SET ended_on=%s WHERE member_id=%s AND term_number=%s
               AND ended_on IS NULL AND started_on<%s""",
            (start, mid, term, start),
        )
        conn.execute(
            """INSERT INTO service_periods(term_number,member_id,started_on)
               VALUES (%s,%s,%s) ON CONFLICT (term_number,member_id,started_on)
               DO UPDATE SET ended_on=NULL""",
            (term, mid, start),
        )


def finish_roster(conn, term: int, listed_ids: list[str], as_of: date) -> None:
    """Close departed members within this term only. Previous terms stay frozen."""
    conn.execute(
        """UPDATE member_terms mt SET active=false FROM members m
           WHERE mt.member_id=m.id AND mt.term_number=%s AND mt.active
           AND NOT (m.riigikogu_id=ANY(%s))""",
        (term, listed_ids),
    )
    conn.execute(
        """UPDATE service_periods p SET ended_on=%s FROM member_terms m
           WHERE p.term_number=%s AND (p.term_number,p.member_id)=(m.term_number,m.member_id)
           AND NOT m.active AND p.ended_on IS NULL""",
        (as_of, term),
    )
    conn.execute(
        "UPDATE members SET active=false WHERE active AND NOT (riigikogu_id=ANY(%s))", (listed_ids,)
    )


def refresh_faction_history(conn) -> None:
    """Rebuild the tiny interval table in chronological order, also for late votes."""
    conn.execute("""
        INSERT INTO member_terms(term_number,member_id,confirmed)
        SELECT v.term_number,b.member_id,bool_or(b.choice<>'absent')
          FROM ballots b JOIN term_votes v ON v.id=b.vote_id
         GROUP BY v.term_number,b.member_id
        ON CONFLICT (term_number,member_id) DO UPDATE SET confirmed=true
          WHERE NOT member_terms.confirmed AND excluded.confirmed
    """)
    # Stage only the intervals defined by observed ballots. Keep unchanged
    # row identities and leave people/terms with no source observations alone.
    conn.execute("""
        CREATE TEMP TABLE IF NOT EXISTS observed_factions (
          term_number int, member_id int, party_id int, started_on date, ended_on date,
          PRIMARY KEY(term_number,member_id,started_on)
        ) ON COMMIT DROP
    """)
    conn.execute("TRUNCATE observed_factions")
    conn.execute("""
        INSERT INTO observed_factions
        WITH observed AS (
          SELECT DISTINCT ON (v.term_number,b.member_id,v.voted_at::date)
                 v.term_number,b.member_id,b.faction_id,v.voted_at::date AS day
            FROM ballots b JOIN term_votes v ON v.id=b.vote_id
           ORDER BY v.term_number,b.member_id,v.voted_at::date,v.voted_at DESC,v.id DESC
        ), history AS (
          SELECT *,row_number() OVER w AS rn,lag(faction_id) OVER w AS previous
            FROM observed WINDOW w AS (PARTITION BY term_number,member_id ORDER BY day)
        )
        SELECT term_number,member_id,faction_id,day,
               lead(day) OVER (PARTITION BY term_number,member_id ORDER BY day)
          FROM history WHERE rn=1 OR previous IS DISTINCT FROM faction_id
    """)
    conn.execute("""
        DELETE FROM member_faction_terms f WHERE EXISTS (
            SELECT FROM observed_factions o
            WHERE (f.term_number,f.member_id)=(o.term_number,o.member_id)
        ) AND NOT EXISTS (
            SELECT FROM observed_factions o
            WHERE (f.term_number,f.member_id,f.started_on)=(o.term_number,o.member_id,o.started_on)
              AND (f.party_id,f.ended_on) IS NOT DISTINCT FROM (o.party_id,o.ended_on)
        )
    """)
    conn.execute("""
        INSERT INTO member_faction_terms(term_number,member_id,party_id,started_on,ended_on)
        SELECT o.* FROM observed_factions o WHERE NOT EXISTS (
            SELECT FROM member_faction_terms f
            WHERE (f.term_number,f.member_id,f.started_on)=(o.term_number,o.member_id,o.started_on)
        )
    """)


def overlap_start(conn, source: str, end: date, days: int = 3) -> date:
    from datetime import timedelta

    row = conn.execute(
        "SELECT through_date FROM import_progress WHERE source=%s", (source,)
    ).fetchone()
    if not row:
        # Bootstrap from a migrated or restored database. Never skip the gap
        # between the end of a historical snapshot and the first scheduled run.
        if source == "votes":
            row = conn.execute("SELECT max(voted_at)::date through_date FROM votes").fetchone()
        elif source == "verbatims":
            row = conn.execute(
                "SELECT max(sitting_date) through_date FROM member_speeches"
            ).fetchone()
    last = min(end, row["through_date"]) if row and row["through_date"] else end
    return last - timedelta(days=days - 1)


def mark_complete(conn, source: str, end: date) -> None:
    conn.execute(
        """INSERT INTO import_progress(source,through_date) VALUES (%s,%s)
           ON CONFLICT(source) DO UPDATE SET
             through_date=greatest(excluded.through_date,import_progress.through_date),
             updated_at=now()""",
        (source, end),
    )


def restore_history(conn, snapshots: list[dict]) -> None:
    """Fill verified service gaps without reopening an old mandate on a later replay."""
    from datetime import timedelta

    for snapshot in snapshots:
        term = snapshot["term_number"]
        day = date.fromisoformat(snapshot["as_of"])
        known = {
            r["riigikogu_id"]: r
            for r in conn.execute(
                """SELECT m.riigikogu_id,mt.member_id,mt.active,mt.mandate_started_on
                   FROM member_terms mt JOIN members m ON m.id=mt.member_id
                   WHERE mt.term_number=%s""",
                (term,),
            )
        }
        periods = []
        for uid, spans in snapshot["periods"].items():
            if uid not in known:
                continue
            row = known[uid]
            previous = date.min
            for lo, hi in spans:
                start = date.fromisoformat(lo)
                end = date.fromisoformat(hi) if hi else None
                if start < previous or start > day or (end and not start <= end <= day):
                    raise ValueError(f"Invalid service history for {uid}")
                previous = end or date.max
                # A later roster is authoritative about an open period. If the
                # person already left, don't infer service after the snapshot.
                if end is None:
                    if row["active"] and row["mandate_started_on"] == start:
                        continue
                    end = day + timedelta(days=1)
                if start < end:
                    periods.append((term, row["member_id"], start, end, day))
        with conn.cursor() as cur:
            cur.executemany(
                """INSERT INTO service_periods AS old(term_number,member_id,started_on,ended_on)
                   VALUES (%s,%s,%s,%s)
                   ON CONFLICT (term_number,member_id,started_on) DO UPDATE
                   SET ended_on=excluded.ended_on
                   WHERE excluded.ended_on<=%s
                     AND old.ended_on IS DISTINCT FROM excluded.ended_on""",
                periods,
            )
        conn.execute(
            """UPDATE member_terms mt SET confirmed=true
               WHERE term_number=%s AND NOT confirmed AND EXISTS (
                 SELECT FROM service_periods p WHERE p.term_number=mt.term_number
                    AND p.member_id=mt.member_id AND p.started_on<p.ended_on)""",
            (term,),
        )
