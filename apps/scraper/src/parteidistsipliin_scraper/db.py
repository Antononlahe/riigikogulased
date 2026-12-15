from __future__ import annotations

import os
import re
import struct
from datetime import date
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from parteidistsipliin_scraper.election_parse import normalize_name


def _slugify(name: str) -> str:
    s = name.lower()
    repl = {"õ": "o", "ä": "a", "ö": "o", "ü": "u", "š": "s", "ž": "z"}
    for k, v in repl.items():
        s = s.replace(k, v)
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s or "member"


def connect() -> psycopg.Connection:
    url = os.environ["DATABASE_URL"]
    return psycopg.connect(url, row_factory=dict_row, options="-c timezone=Europe/Tallinn")


def upsert_party(
    conn: psycopg.Connection,
    short_name: str,
    name: str | None = None,
    registry_code: str | None = None,
) -> int:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO parties (short_name, name, registry_code)
            VALUES (%s, %s, %s)
            ON CONFLICT (short_name) DO UPDATE
              SET name = COALESCE(EXCLUDED.name, parties.name),
                  registry_code = COALESCE(EXCLUDED.registry_code, parties.registry_code)
            RETURNING id
            """,
            (short_name, name or short_name, registry_code),
        )
        row = cur.fetchone()
        assert row is not None
        return row["id"]


def upsert_member(conn: psycopg.Connection, riigikogu_id: str, full_name: str) -> int:
    with conn.cursor() as cur:
        cur.execute(
            """
            -- A vote confirms identity. Only the roster can activate a seat.
            INSERT INTO members (riigikogu_id, full_name, slug, active)
            SELECT %s,%s,CASE WHEN EXISTS(
              SELECT FROM members WHERE slug=%s AND riigikogu_id<>%s
            ) THEN %s ELSE %s END, false
            ON CONFLICT (riigikogu_id) DO UPDATE
              SET full_name = EXCLUDED.full_name
            RETURNING id
            """,
            (
                riigikogu_id,
                full_name,
                _slugify(full_name),
                riigikogu_id,
                f"{_slugify(full_name)}-{riigikogu_id}",
                _slugify(full_name),
            ),
        )
        row = cur.fetchone()
        assert row is not None
        return row["id"]


def replace_erakond_terms(conn: psycopg.Connection, member_id: int, term: int) -> None:
    """Delete a member's erakond terms (re-run from scratch each ingest)."""
    with conn.cursor() as cur:
        cur.execute(
            "DELETE FROM member_erakond_terms WHERE member_id = %s AND term_number=%s",
            (member_id, term),
        )


def set_member_erakond(
    conn: psycopg.Connection,
    *,
    term: int,
    member_id: int,
    party_id: int | None,
    started_on: date | None,
    ended_on: date | None,
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO member_erakond_terms (term_number,member_id,party_id,started_on,ended_on) "
            "VALUES (%s, %s, %s, %s, %s)",
            (term, member_id, party_id, started_on, ended_on),
        )


def upsert_vote(
    conn: psycopg.Connection,
    *,
    riigikogu_uuid: str,
    voted_at,
    title: str,
    vote_type_slug: str | None,
    agenda_item: str | None,
    yes_count: int,
    no_count: int,
    abstain_count: int,
    absent_count: int,
) -> int:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO votes (
              riigikogu_uuid, voted_at, title, vote_type_slug, agenda_item,
              yes_count, no_count, abstain_count, absent_count
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (riigikogu_uuid) DO UPDATE SET
              voted_at = EXCLUDED.voted_at,
              title = EXCLUDED.title,
              vote_type_slug = EXCLUDED.vote_type_slug,
              agenda_item = EXCLUDED.agenda_item,
              yes_count = EXCLUDED.yes_count,
              no_count = EXCLUDED.no_count,
              abstain_count = EXCLUDED.abstain_count,
              absent_count = EXCLUDED.absent_count
            RETURNING id
            """,
            (
                riigikogu_uuid,
                voted_at,
                title,
                vote_type_slug,
                agenda_item,
                yes_count,
                no_count,
                abstain_count,
                absent_count,
            ),
        )
        row = cur.fetchone()
        assert row is not None
        return row["id"]


def replace_ballots(
    conn: psycopg.Connection,
    vote_id: int,
    rows: list[tuple[int, str, int | None]],
) -> None:
    """Replace a vote's ballots. `rows` is a list of (member_id, choice, faction_id)."""
    with conn.cursor() as cur:
        cur.execute(
            "DELETE FROM ballots WHERE vote_id=%s AND NOT (member_id=ANY(%s::int[]))",
            (vote_id, [r[0] for r in rows]),
        )
        cur.execute(
            """INSERT INTO ballots AS b(vote_id,member_id,choice,faction_id)
               SELECT %s,* FROM unnest(%s::int[],%s::text[],%s::int[])
               ON CONFLICT (vote_id,member_id) DO UPDATE SET
                 choice=excluded.choice,faction_id=excluded.faction_id
               WHERE (b.choice,b.faction_id) IS DISTINCT FROM
                     (excluded.choice,excluded.faction_id)""",
            (vote_id, [r[0] for r in rows], [r[1] for r in rows], [r[2] for r in rows]),
        )


def vote_exists(conn: psycopg.Connection, riigikogu_uuid) -> bool:
    with conn.cursor() as cur:
        cur.execute("SELECT 1 FROM votes WHERE riigikogu_uuid = %s", (str(riigikogu_uuid),))
        return cur.fetchone() is not None


MIGRATIONS_DIR = Path(__file__).resolve().parents[4] / "packages" / "db" / "migrations"


def pending_migrations(applied: set[str], migrations_dir: Path | None = None) -> list[Path]:
    """Migration files (NNNN_*.sql) whose version prefix is not yet applied, in order."""
    d = migrations_dir or MIGRATIONS_DIR
    files = sorted(d.glob("[0-9][0-9][0-9][0-9]_*.sql"))
    return [f for f in files if f.name.split("_", 1)[0] not in applied]


def _applied_versions(conn: psycopg.Connection) -> set[str]:
    with conn.cursor() as cur:
        cur.execute("SELECT to_regclass('schema_migrations') IS NOT NULL AS present")
        row = cur.fetchone()
        if not row or not row["present"]:
            return set()
        cur.execute("SELECT version FROM schema_migrations")
        return {r["version"] for r in cur.fetchall()}


# A lone `BEGIN;` / `COMMIT;` line: older migrations wrap their whole body in one. apply_migrations
# strips these so the body and its schema_migrations bookkeeping commit as a single transaction.
_OUTER_TXN = re.compile(r"(?im)^[ \t]*(?:begin|commit)[ \t]*;[ \t]*$")


def apply_migrations(conn: psycopg.Connection, migrations_dir: Path | None = None) -> list[str]:
    """Apply every unapplied NNNN_*.sql in order; record each in schema_migrations.

    The migration body and its schema_migrations version row commit as ONE transaction: we strip
    the file's own outer BEGIN;/COMMIT; and let this function own the commit. Otherwise a crash
    between the file's COMMIT and a separate version INSERT would leave a migration
    applied-but-unrecorded, and the next run would re-execute a non-idempotent body (0003's RENAME,
    0014's DROP EXPRESSION) and wedge the whole chain. Assumes migrations use BEGIN/COMMIT only as
    an outer wrapper, never to split the body into independently-committed parts. The tracking
    table is created up front because the earliest migrations (0001) predate it.
    """
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        "  version TEXT PRIMARY KEY,"
        "  applied_at TIMESTAMPTZ NOT NULL DEFAULT now()"
        ")"
    )
    conn.commit()
    return migrate_pending(conn, migrations_dir, commit_each=True)


def migrate_pending(
    conn: psycopg.Connection, migrations_dir: Path | None = None, *, commit_each: bool = False
) -> list[str]:
    """Apply a release as one transaction, unless running the standalone migration CLI."""
    applied = _applied_versions(conn)
    ran: list[str] = []
    for path in pending_migrations(applied, migrations_dir):
        version = path.name.split("_", 1)[0]
        conn.execute(_OUTER_TXN.sub("", path.read_text(encoding="utf-8")))
        conn.execute(
            "INSERT INTO schema_migrations (version) VALUES (%s) ON CONFLICT (version) DO NOTHING",
            (version,),
        )
        if commit_each:
            conn.commit()
        ran.append(version)
    return ran


def refresh_alignment(conn: psycopg.Connection) -> None:
    """Refresh the ballot_alignment materialized view (cache of member_vote_alignment).

    Call after any ingest that changes ballots, votes, or faction/erakond terms so the
    cached per-ballot alignment matches the source views. No-op-safe to call repeatedly.
    """
    conn.execute("REFRESH MATERIALIZED VIEW ballot_alignment")


def upsert_term(conn: psycopg.Connection, number: int) -> int:
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO riigikogu_terms (number) VALUES (%s) "
            "ON CONFLICT (number) DO UPDATE SET number = EXCLUDED.number RETURNING id",
            (number,),
        )
        row = cur.fetchone()
        assert row is not None
        return row["id"]


def upsert_session(
    conn: psycopg.Connection,
    *,
    term_id: int,
    number: int,
    type_code: str,
    started_on: date,
    ended_on: date | None,
) -> int:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO sessions (term_id, number, type_code, started_on, ended_on)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (term_id, number) DO UPDATE SET
              type_code = EXCLUDED.type_code,
              started_on = EXCLUDED.started_on,
              ended_on = EXCLUDED.ended_on
            RETURNING id
            """,
            (term_id, number, type_code, started_on, ended_on),
        )
        row = cur.fetchone()
        assert row is not None
        return row["id"]


def upsert_sitting(
    conn: psycopg.Connection,
    *,
    riigikogu_uuid: str,
    title: str | None,
    sitting_date: date,
    term_id: int | None,
    session_id: int | None,
) -> int:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO sittings (riigikogu_uuid, title, sitting_date, term_id, session_id)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (riigikogu_uuid) DO UPDATE SET
              title = COALESCE(EXCLUDED.title, sittings.title),
              sitting_date = LEAST(sittings.sitting_date, EXCLUDED.sitting_date),
              term_id = COALESCE(EXCLUDED.term_id, sittings.term_id),
              session_id = COALESCE(EXCLUDED.session_id, sittings.session_id)
            WHERE sittings.term_id IS NULL OR sittings.term_id=EXCLUDED.term_id
            RETURNING id
            """,
            (riigikogu_uuid, title, sitting_date, term_id, session_id),
        )
        row = cur.fetchone()
        if not row:
            raise ValueError(f"Existing sitting {riigikogu_uuid} conflicts with term")
        return row["id"]


def upsert_committee(
    conn: psycopg.Connection, *, riigikogu_uuid: str, name: str, type_code: str
) -> int:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO committees (riigikogu_uuid, name, type_code)
            VALUES (%s, %s, %s)
            ON CONFLICT (riigikogu_uuid) DO UPDATE SET
              name = EXCLUDED.name, type_code = EXCLUDED.type_code
            RETURNING id
            """,
            (riigikogu_uuid, name, type_code),
        )
        row = cur.fetchone()
        assert row is not None
        return row["id"]


def set_member_committee(
    conn: psycopg.Connection,
    *,
    term: int,
    member_id: int,
    committee_id: int,
    role_code: str | None,
    started_on: date | None,
    ended_on: date | None,
) -> None:
    with conn.cursor() as cur:
        conflict = (
            "(member_id, committee_id, started_on)"
            if started_on
            else "(term_number, member_id, committee_id) WHERE started_on IS NULL"
        )
        cur.execute(
            f"""
            INSERT INTO member_committee_terms
              (term_number, member_id, committee_id, role_code, started_on, ended_on)
            VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT {conflict} DO UPDATE SET
              role_code = EXCLUDED.role_code, ended_on = EXCLUDED.ended_on,
              term_number=EXCLUDED.term_number
            """,
            (term, member_id, committee_id, role_code, started_on, ended_on),
        )


def upsert_district(conn: psycopg.Connection, *, code: str, name: str) -> int:
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO electoral_districts (code, name) VALUES (%s, %s) "
            "ON CONFLICT (code) DO UPDATE SET name = EXCLUDED.name RETURNING id",
            (code, name),
        )
        row = cur.fetchone()
        assert row is not None
        return row["id"]


def set_member_district(
    conn: psycopg.Connection, *, member_id: int, district_id: int, term_id: int
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO member_district_terms (member_id, district_id, term_id) "
            "VALUES (%s, %s, %s) ON CONFLICT (member_id, district_id, term_id) DO NOTHING",
            (member_id, district_id, term_id),
        )


def enrich_member(conn: psycopg.Connection, member_id: int, f) -> None:
    """Update a members row from an enrich.MemberFields (thumb_path left untouched)."""
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE members SET
              date_of_birth = %s, date_of_death = %s, gender = %s,
              email = %s, phone = %s, parliament_seniority_days = %s,
              mandate_started_on = %s, photo_uuid = %s,
              photo_file_name = %s, photo_url = %s, board_role = %s
            WHERE id = %s
            """,
            (
                f.date_of_birth,
                f.date_of_death,
                f.gender,
                f.email,
                f.phone,
                f.seniority_days,
                f.mandate_started_on,
                f.photo_uuid,
                f.photo_file_name,
                f.photo_url,
                f.board_role,
                member_id,
            ),
        )


def set_member_active(conn: psycopg.Connection, member_id: int, active: bool) -> None:
    with conn.cursor() as cur:
        cur.execute("UPDATE members SET active = %s WHERE id = %s", (active, member_id))


def all_member_riigikogu_ids(conn: psycopg.Connection) -> set[str]:
    """Every member's riigikogu_id (uuid) currently in the DB."""
    with conn.cursor() as cur:
        cur.execute("SELECT riigikogu_id FROM members")
        return {r["riigikogu_id"] for r in cur.fetchall()}


def set_member_thumb(conn: psycopg.Connection, member_id: int, thumb_path: str) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE members SET photo_thumb_path = %s WHERE id = %s",
            (thumb_path, member_id),
        )


def link_vote(
    conn: psycopg.Connection,
    *,
    vote_id: int,
    sitting_id: int | None,
    draft_uuid: str | None,
    draft_title: str | None,
    draft_mark: str | None,
    document_title: str | None,
    required_majority: str,
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE votes SET sitting_id = %s, draft_uuid = %s, "
            "draft_title = %s, draft_mark = %s, document_title = %s, "
            "required_majority = %s WHERE id = %s",
            (
                sitting_id,
                draft_uuid,
                draft_title,
                draft_mark,
                document_title,
                required_majority,
                vote_id,
            ),
        )


def upsert_eurovoc_field(
    conn: psycopg.Connection,
    *,
    efid: int,
    uuid: str,
    code: str | None,
    text_et: str,
    text_en: str | None,
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO eurovoc_fields (efid, uuid, code, text_et, text_en)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (efid) DO UPDATE SET
              uuid=EXCLUDED.uuid, code=EXCLUDED.code,
              text_et=EXCLUDED.text_et, text_en=COALESCE(EXCLUDED.text_en, eurovoc_fields.text_en)
            """,
            (efid, uuid, code, text_et, text_en),
        )


def upsert_eurovoc_microthes(
    conn: psycopg.Connection,
    *,
    etid: int,
    uuid: str,
    code: str | None,
    text_et: str,
    text_en: str | None,
    field_efid: int | None,
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO eurovoc_microthesauri (etid, uuid, code, text_et, text_en, field_efid)
            VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (etid) DO UPDATE SET
              uuid=EXCLUDED.uuid, code=EXCLUDED.code, text_et=EXCLUDED.text_et,
              text_en=COALESCE(EXCLUDED.text_en, eurovoc_microthesauri.text_en),
              field_efid=COALESCE(EXCLUDED.field_efid, eurovoc_microthesauri.field_efid)
            """,
            (etid, uuid, code, text_et, text_en, field_efid),
        )


def upsert_eurovoc_descriptor(
    conn: psycopg.Connection,
    *,
    edid: int,
    uuid: str | None,
    code: str | None,
    text_et: str,
    text_en: str | None,
    microthesaurus_etid: int | None,
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO eurovoc_descriptors
              (edid, uuid, code, text_et, text_en, microthesaurus_etid)
            VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (edid) DO UPDATE SET
              uuid=COALESCE(EXCLUDED.uuid, eurovoc_descriptors.uuid), code=EXCLUDED.code,
              text_et=EXCLUDED.text_et,
              text_en=COALESCE(EXCLUDED.text_en, eurovoc_descriptors.text_en),
              microthesaurus_etid=COALESCE(
                EXCLUDED.microthesaurus_etid, eurovoc_descriptors.microthesaurus_etid)
            """,
            (edid, uuid, code, text_et, text_en, microthesaurus_etid),
        )


def add_volume_topic(conn: psycopg.Connection, *, draft_uuid: str, descriptor_edid: int) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO volume_topics (draft_uuid, descriptor_edid) VALUES (%s, %s) "
            "ON CONFLICT (draft_uuid, descriptor_edid) DO NOTHING",
            (draft_uuid, descriptor_edid),
        )


def distinct_draft_uuids(conn: psycopg.Connection) -> list[str]:
    with conn.cursor() as cur:
        cur.execute("SELECT DISTINCT draft_uuid::text FROM votes WHERE draft_uuid IS NOT NULL")
        return [r["draft_uuid"] for r in cur.fetchall()]


def upsert_draft_outcome(
    conn: psycopg.Connection,
    *,
    draft_uuid: str,
    stage: str | None,
    status: str | None,
    accepted_on: date | None,
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO draft_outcomes (draft_uuid, stage, status, accepted_on, fetched_at)
            VALUES (%s, %s, %s, %s, now())
            ON CONFLICT (draft_uuid) DO UPDATE SET
              stage=EXCLUDED.stage, status=EXCLUDED.status,
              accepted_on=EXCLUDED.accepted_on, fetched_at=now()
            """,
            (draft_uuid, stage, status, accepted_on),
        )


# Parliamentary display names and their verified 2023 election forms.
# A name shared with a different MP never resolves automatically.
_REVIEWED_NAMES = {
    "17d27ea5-b5e6-43e0-86db-ebc15bdd5788": ("Luisa Rõivas", "Luisa Värk"),
    "987e47c7-929b-4437-9385-fab4f4fd7824": ("Grigore-Kalev Stoicescu", "Kalev Stoicescu"),
    "6434e7ab-6aba-4945-9812-e7a2e7c8bf3f": ("Raul-Stig Rästa", "Stig Rästa"),
}


def _unique_member_names(rows, *, normalize: bool) -> dict[str, int]:
    names: dict[str, set[int]] = {}
    for row in rows:
        for name in (row["full_name"], *_REVIEWED_NAMES.get(row["riigikogu_id"], ())):
            key = normalize_name(name) if normalize else name
            names.setdefault(key, set()).add(row["id"])
    return {name: next(iter(matches)) for name, matches in names.items() if len(matches) == 1}


def member_name_to_id(conn: psycopg.Connection, term: int) -> dict[str, int]:
    """Only unambiguous speaker names among MPs of this term."""
    rows = conn.execute(
        """SELECT m.id, m.riigikogu_id, m.full_name FROM members m
           JOIN member_terms mt ON mt.member_id=m.id
           WHERE mt.term_number=%s AND mt.confirmed""",
        (term,),
    )
    return _unique_member_names(rows, normalize=False)


def upsert_speeches(conn: psycopg.Connection, rows: list[tuple]) -> int:
    """A no-lemma replay must neither erase a vector nor pair one with changed text."""
    if not rows:
        return 0
    with conn.cursor() as cur:
        cur.executemany(
            """
            INSERT INTO member_speeches AS old
              (member_id,speech_key,speaker_uuid,spoken_at,sitting_date,sitting_type,
               agenda_title,steno_link,text,lemma_text,term_number)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT (speech_key) DO UPDATE SET
              member_id=EXCLUDED.member_id, speaker_uuid=EXCLUDED.speaker_uuid,
              spoken_at=EXCLUDED.spoken_at, sitting_date=EXCLUDED.sitting_date,
              sitting_type=EXCLUDED.sitting_type, agenda_title=EXCLUDED.agenda_title,
              steno_link=EXCLUDED.steno_link, term_number=EXCLUDED.term_number, text=EXCLUDED.text,
              search=CASE WHEN old.text=EXCLUDED.text THEN old.search END,
              lemma_text=CASE WHEN old.text=EXCLUDED.text AND old.search IS NOT NULL
                              THEN NULL ELSE coalesce(EXCLUDED.lemma_text,old.lemma_text) END
            WHERE (EXCLUDED.lemma_text IS NOT NULL OR old.text=EXCLUDED.text
                   OR (old.lemma_text IS NULL AND old.search IS NULL))
              AND ((old.member_id,old.speaker_uuid,old.spoken_at,old.sitting_date,
                    old.sitting_type,old.agenda_title,old.steno_link,old.text,old.term_number)
                IS DISTINCT FROM
                   (EXCLUDED.member_id,EXCLUDED.speaker_uuid,EXCLUDED.spoken_at,
                    EXCLUDED.sitting_date,EXCLUDED.sitting_type,EXCLUDED.agenda_title,
                    EXCLUDED.steno_link,EXCLUDED.text,EXCLUDED.term_number)
                OR (EXCLUDED.lemma_text IS NOT NULL AND old.search IS NULL
                    AND old.lemma_text IS DISTINCT FROM EXCLUDED.lemma_text))
            """,
            rows,
        )
        return cur.rowcount


def update_speech_meta(conn: psycopg.Connection, rows: list[tuple]) -> None:
    """Batch-update metadata (sitting_type, agenda_title, steno_link) by speech_key, without
    touching text/lemmas -- so existing rows can be refreshed without re-lemmatising.
    Each tuple: (sitting_type, agenda_title, steno_link, speech_key)."""
    if not rows:
        return
    with conn.cursor() as cur:
        cur.executemany(
            "UPDATE member_speeches SET sitting_type=%s, agenda_title=%s, steno_link=%s "
            "WHERE speech_key=%s",
            rows,
        )


def member_norm_name_to_id(conn: psycopg.Connection) -> dict[str, int]:
    """Map normalized full name -> member id, ONLY for names unique among members.

    The kuluhüvitised CSV has no DOB, so name is the only key. Names shared by two members are
    omitted (we can't tell which is meant) rather than mis-mapped. Normalization mirrors
    election_parse.normalize_name (NFC + casefold + collapsed whitespace).
    """
    rows = conn.execute("SELECT id, riigikogu_id, full_name FROM members")
    return _unique_member_names(rows, normalize=True)


def upsert_member_expense(
    conn: psycopg.Connection,
    *,
    member_id: int,
    year: int,
    limit_eur,
    spent_eur,
    breakdown: dict,
) -> None:
    from psycopg.types.json import Json

    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO member_expenses (member_id, year, limit_eur, spent_eur, breakdown)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (member_id, year) DO UPDATE SET
              limit_eur=EXCLUDED.limit_eur, spent_eur=EXCLUDED.spent_eur,
              breakdown=EXCLUDED.breakdown
            """,
            (member_id, year, limit_eur, spent_eur, Json(breakdown)),
        )


def member_id_by_riigikogu_id(conn: psycopg.Connection, riigikogu_id: str) -> int | None:
    """Resolve a member's surrogate id from their API uuid, or None if not in the DB."""
    with conn.cursor() as cur:
        cur.execute("SELECT id FROM members WHERE riigikogu_id = %s", (riigikogu_id,))
        row = cur.fetchone()
        return row["id"] if row else None


def upsert_speech_stats(
    conn: psycopg.Connection,
    *,
    term: int,
    member_id: int,
    speeches: int,
    questions: int,
    procedural: int,
    total: int,
    period_start: date | None,
    period_end: date | None,
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO member_speech_stats
              (term_number, member_id, speeches, questions, procedural, total,
               period_start, period_end, fetched_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, now())
            ON CONFLICT (term_number, member_id) DO UPDATE SET
              speeches=EXCLUDED.speeches, questions=EXCLUDED.questions,
              procedural=EXCLUDED.procedural, total=EXCLUDED.total,
              period_start=EXCLUDED.period_start, period_end=EXCLUDED.period_end,
              fetched_at=now()
            """,
            (term, member_id, speeches, questions, procedural, total, period_start, period_end),
        )


def _lemma_counts(conn: psycopg.Connection, term: int) -> dict[str, dict[int, dict[str, int]]]:
    """Build both member and dated party counts in one pass over the vectors.

    Each position represents one occurrence, up to PostgreSQL's per-lexeme
    limit. GROUPING SETS avoids parsing the compact lemma stream twice.
    """
    sql = """
        SELECT CASE WHEN grouping(ms.member_id)=0 THEN 'member' ELSE 'party' END AS kind,
               coalesce(ms.member_id,ms.party_id) AS sid, u.lexeme AS lemma,
               sum(coalesce(array_length(u.positions, 1), 1))::int AS n
          FROM attributed_speeches ms,
               unnest(ms.search) AS u(lexeme, positions, weights)
         WHERE ms.term_number=%s
         GROUP BY GROUPING SETS ((ms.member_id,u.lexeme), (ms.party_id,u.lexeme))
    """
    docs: dict[str, dict[int, dict[str, int]]] = {"member": {}, "party": {}}
    with conn.cursor() as cur:
        cur.execute(sql, (term,))
        for r in cur:
            if r["sid"] is not None:
                docs[r["kind"]].setdefault(r["sid"], {})[r["lemma"]] = r["n"]
    return docs


def replace_signature_terms(
    conn: psycopg.Connection, term: int, rows: list[tuple[str, int, str, float, int]]
) -> None:
    """Full-replace signature_terms. rows: (scope_kind, scope_id, lemma, score, rank)."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT scope_kind,scope_id,lemma,score,rank FROM signature_terms WHERE term_number=%s",
            (term,),
        )
        current = {
            (r["scope_kind"], r["scope_id"], r["lemma"], struct.pack("f", r["score"]), r["rank"])
            for r in cur.fetchall()
        }
        # PostgreSQL REAL rounds the Python doubles to IEEE single precision.
        rounded = {
            (kind, sid, lemma, struct.pack("f", score), rank)
            for kind, sid, lemma, score, rank in rows
        }
        if current == rounded:
            return
        cur.execute("DELETE FROM signature_terms WHERE term_number=%s", (term,))
        cur.executemany(
            "INSERT INTO signature_terms (term_number, scope_kind, scope_id, lemma, score, rank)"
            " VALUES (%s, %s, %s, %s, %s, %s)",
            [(term, *row) for row in rows],
        )


def _member_name_lemmas(conn: psycopg.Connection, term: int) -> frozenset[str]:
    """Lowercased name tokens of every known member (whole hyphenated names + their parts).

    Signature words that are colleagues' names (a speaker addressing/quoting another member)
    say nothing about the speaker, so they are excluded from TF-IDF. Each token also gets
    vowel-appended variants (hussar -> hussari, korobeinik -> korobeiniku) because the
    lemmatiser often leaves proper names in the genitive. ponytail: crude heuristic -- misses
    consonant gradation (Kiik -> Kiige; those stay in MANUAL_EXCLUDE) and excludes surnames
    that are common nouns (Tamm, Kokk...) as collateral -- acceptable for a top-25 ranking.
    """
    with conn.cursor() as cur:
        cur.execute(
            "SELECT full_name FROM members JOIN member_terms ON member_id=id WHERE term_number=%s",
            (term,),
        )
        names = [r["full_name"].lower() for r in cur.fetchall()]
    toks = {tok for n in names for tok in re.split(r"[\s-]+", n) + n.split() if tok}
    return frozenset(toks | {tok + v for tok in toks for v in "aeiu"})


def refresh_signatures(conn: psycopg.Connection, term: int | None = None, top_n: int = 25) -> int:
    """Refresh each term independently, preserving the archived rankings."""
    from parteidistsipliin_scraper.signature import compute_from_counts

    if term is None:
        numbers = conn.execute("SELECT DISTINCT term_number FROM member_speeches").fetchall()
        return sum(refresh_signatures(conn, r["term_number"], top_n) for r in numbers)
    name_lemmas = _member_name_lemmas(conn, term)
    rows: list[tuple[str, int, str, float, int]] = []
    for kind, docs in _lemma_counts(conn, term).items():
        for sid, lemma, score, rank in compute_from_counts(docs, top_n, exclude=name_lemmas):
            rows.append((kind, sid, lemma, score, rank))
    replace_signature_terms(conn, term, rows)
    return len(rows)


def _replace_child(
    conn: psycopg.Connection, table: str, cols: str, member_id: int, rows: list[tuple]
) -> None:
    """DELETE a member's rows in a profile child table, then bulk-insert `rows`. Idempotent."""
    placeholders = ", ".join(["%s"] * (cols.count(",") + 1))
    with conn.cursor() as cur:
        cur.execute(f"DELETE FROM {table} WHERE member_id = %s", (member_id,))
        if rows:
            cur.executemany(
                f"INSERT INTO {table} (member_id, {cols}) VALUES (%s, {placeholders})",
                [(member_id, *r) for r in rows],
            )


def write_member_profile(
    conn: psycopg.Connection,
    member_id: int,
    p,
    *,
    profession_tag: str | None,
    hobbies: list[tuple[str, str]],  # (raw, hobby_tag)
    universities: list[str],
    coords: tuple[float, float] | None,
) -> None:
    """Upsert a member's profile row + replace its child rows (hobbies, universities, languages,
    honours, caucuses) from parsed ProfileData `p`."""
    lat, lon = coords if coords else (None, None)
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO member_profiles
              (member_id, birthplace_town, birthplace_lat, birthplace_lon,
               children_count, family_status_raw, profession_tag, education_raw, scraped_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, now())
            ON CONFLICT (member_id) DO UPDATE SET
              birthplace_town=EXCLUDED.birthplace_town,
              birthplace_lat=EXCLUDED.birthplace_lat, birthplace_lon=EXCLUDED.birthplace_lon,
              children_count=EXCLUDED.children_count, family_status_raw=EXCLUDED.family_status_raw,
              profession_tag=EXCLUDED.profession_tag, education_raw=EXCLUDED.education_raw,
              scraped_at=now()
            """,
            (
                member_id,
                p.birthplace_town,
                lat,
                lon,
                p.children_count,
                p.family_status_raw,
                profession_tag,
                p.education_raw,
            ),
        )
    _replace_child(conn, "member_hobbies", "raw, hobby_tag", member_id, hobbies)
    _replace_child(
        conn, "member_universities", "university", member_id, [(u,) for u in universities]
    )
    caucuses = [("friendship", g) for g in p.friendship_groups] + [
        ("cause", g) for g in p.cause_groups
    ]
    with conn.cursor() as cur:
        cur.execute(
            "DELETE FROM member_caucuses WHERE member_id=%s AND term_number=selected_term()",
            (member_id,),
        )
        cur.executemany(
            "INSERT INTO member_caucuses(term_number,member_id,kind,name)"
            " VALUES (selected_term(),%s,%s,%s)",
            [(member_id, *row) for row in caucuses],
        )
