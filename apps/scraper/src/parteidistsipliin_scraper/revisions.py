"""Reconcile edited Riigikogu transcripts only on a fresh, indexed API import."""

from __future__ import annotations

import hashlib
from datetime import date, datetime, timedelta
from difflib import SequenceMatcher

from parteidistsipliin_scraper.verbatim_parse import SpeechRecord, sitting_links


def _check_coverage(stored, sitting: dict, records: list[SpeechRecord]) -> None:
    """Compare times rather than keys. Editing the first 80 characters changes the key."""
    old = {r["spoken_at"] for r in stored if not r["superseded"]}
    actual = {
        datetime.fromisoformat(ev["date"])
        for item in sitting["agendaItems"]
        for ev in item.get("events") or []
        if ev.get("type") == "SPEECH" and ev.get("date")
    }
    indexed = {datetime.fromisoformat(r.spoken_at) for r in records if r.spoken_at}
    # Editors sometimes move the start of the same intervention by a few seconds.
    # Credit at most one new time per missing time. Never reuse an existing match.
    available = indexed - old
    for previous in stored:
        ts = previous["spoken_at"]
        if previous["superseded"] or ts is None or ts not in old or ts in actual:
            continue
        candidates = {
            new_time
            for record in records
            if record.member_id == previous["member_id"]
            and record.spoken_at
            and (new_time := datetime.fromisoformat(record.spoken_at)) in available
            and abs(new_time - ts) <= timedelta(seconds=30)
            and SequenceMatcher(None, previous["opening"], record.text[:160]).ratio() >= 0.70
        }
        if len(candidates) == 1:
            replacement = candidates.pop()
            old.remove(ts)
            old.add(replacement)
            available.remove(replacement)
    # A shortened chair intervention can disappear. Require
    # coverage at both ends, 95% of previous times and 90% in the MP index.
    if (
        None in old
        or not actual
        or min(actual) > min(old)
        or max(actual) < max(old)
        or len(old & actual) < 0.95 * len(old)
        or len(old & indexed) < 0.90 * len(old)
    ):
        raise ValueError(f"Incomplete transcript revision for {sitting['link']}")


def reconcile(conn, number: int, day: date, sitting: dict, records: list[SpeechRecord]) -> int:
    """Flip only changed flags within the same transaction as the replacement inserts."""
    link = sitting.get("link")
    if not link or sitting.get("membership") != number:
        return 0
    links = sitting_links(link)
    if any(r.steno_link not in links for r in records):
        return 0
    stored = conn.execute(
        """SELECT id,speech_key,spoken_at,superseded,member_id,left(text,160) AS opening
           FROM member_speeches
           LEFT JOIN service_windows USING(term_number,member_id)
           WHERE term_number=%s AND sitting_date=%s AND steno_link=ANY(%s)
             AND (served IS NULL OR sitting_date <@ served)""",
        (number, day, list(links)),
    ).fetchall()
    keys = {r.speech_key for r in records}
    retire = [r["id"] for r in stored if not r["superseded"] and r["speech_key"] not in keys]
    restore = [r["id"] for r in stored if r["superseded"] and r["speech_key"] in keys]
    if retire:
        _check_coverage(stored, sitting, records)
    for ids, superseded in ((retire, True), (restore, False)):
        if ids:
            conn.execute(
                "UPDATE member_speeches SET superseded=%s WHERE id=ANY(%s)", (superseded, ids)
            )
    return len(retire) + len(restore)


def indexed_texts(conn, days: set[date]) -> dict[str, dict]:
    """Avoid repeating expensive Vabamorf analysis on the overlapping daily window."""
    return {
        r["speech_key"]: r
        for r in conn.execute(
            """SELECT speech_key,sha256(convert_to(text,'UTF8')) AS digest, member_id,
                      speaker_uuid,spoken_at,sitting_date,sitting_type,agenda_title,
                      steno_link,term_number FROM member_speeches
               WHERE sitting_date=ANY(%s) AND (search IS NOT NULL OR lemma_text IS NOT NULL)""",
            (list(days),),
        )
    }


def unchanged(record: SpeechRecord, previous: dict) -> bool:
    return bytes(previous["digest"]) == hashlib.sha256(record.text.encode()).digest()


def same_metadata(record: SpeechRecord, previous: dict, number: int) -> bool:
    return (
        previous["term_number"] == number
        and previous["member_id"] == record.member_id
        and previous["speaker_uuid"] == record.speaker_uuid
        and previous["spoken_at"]
        == (datetime.fromisoformat(record.spoken_at) if record.spoken_at else None)
        and str(previous["sitting_date"]) == record.sitting_date
        and previous["sitting_type"] == record.sitting_type
        and previous["agenda_title"] == record.agenda_title
        and previous["steno_link"] in sitting_links(record.steno_link)
    )
