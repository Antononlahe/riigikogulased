"""Map API-native objects into the DB schema, preserving party-term tracking."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from parteidistsipliin_scraper import db
from parteidistsipliin_scraper.api_models import PlenaryMember, Session, Voting
from parteidistsipliin_scraper.api_parse import (
    decision_to_choice,
    required_majority,
    vote_type_slug,
)
from parteidistsipliin_scraper.ariregister_models import PartyTerm
from parteidistsipliin_scraper.enrich import (
    committee_terms,
    district_terms,
    member_fields,
)
from parteidistsipliin_scraper.eurovoc_models import parse_fields, parse_microthes_descriptors
from parteidistsipliin_scraper.models import faction_to_party
from parteidistsipliin_scraper.terms import record_service, vote_session


@dataclass
class WriteContext:
    """Per-run caches so repeated entities are touched once. Not thread-safe."""

    member_id_by_uuid: dict[str, int] = field(default_factory=dict)
    party_id_by_short: dict[str, int] = field(default_factory=dict)
    roster_number: int | None = None
    sessions: list[Session] = field(default_factory=list)
    term_id_by_number: dict[int, int] = field(default_factory=dict)
    session_id_by_key: dict[tuple[int, int], int] = field(default_factory=dict)
    sitting_id_by_uuid: dict[str, tuple[int, int]] = field(default_factory=dict)

    def term_id(self, conn, number: int) -> int:
        tid = self.term_id_by_number.get(number)
        if tid is None:
            tid = db.upsert_term(conn, number)
            self.term_id_by_number[number] = tid
        return tid


def write_sessions(conn, ctx: WriteContext) -> None:
    """Persist the cached sessions and populate ctx.session_id_by_key. Idempotent."""
    for s in ctx.sessions:
        tid = ctx.term_id(conn, s.membership)
        sid = db.upsert_session(
            conn,
            term_id=tid,
            number=s.number,
            type_code=s.type.code,
            started_on=s.startDate,
            ended_on=s.endDate,
        )
        ctx.session_id_by_key[(s.membership, s.number)] = sid
    # Legal mandate and parliamentary calendar have independent boundaries.
    conn.execute("""
        UPDATE riigikogu_terms t SET started_on=q.first_day FROM
          (SELECT term_id,min(started_on) AS first_day FROM sessions GROUP BY term_id) q
         WHERE t.id=q.term_id AND t.started_on IS NULL
    """)


def write_erakond_terms(
    conn, member_uuid: str, full_name: str, terms: list[PartyTerm], ctx: WriteContext
) -> None:
    """Replace a member's erakond terms from parsed party-registry history."""
    mid = ctx.member_id_by_uuid.get(member_uuid)
    if mid is None:
        mid = db.upsert_member(conn, member_uuid, full_name)
        ctx.member_id_by_uuid[member_uuid] = mid
    if not ctx.roster_number:
        raise ValueError("Missing roster term")
    db.replace_erakond_terms(conn, mid, ctx.roster_number)
    for t in terms:
        pid = ctx.party_id_by_short.get(t.short)
        if pid is None:
            pid = db.upsert_party(conn, t.short, t.full)
            ctx.party_id_by_short[t.short] = pid
        db.set_member_erakond(
            conn,
            term=ctx.roster_number,
            member_id=mid,
            party_id=pid,
            started_on=t.started_on,
            ended_on=t.ended_on,
        )


def write_voting(conn, voting: Voting, ctx: WriteContext) -> None:
    """Write one voting (members, parties, terms, sitting, vote, ballots) chronologically."""
    vote_day = voting.startDateTime.date()
    sitting_id = _write_sitting(conn, voting, ctx, vote_day)
    ballot_rows: list[tuple[int, str, int | None]] = []
    for v in voting.voters:
        choice = decision_to_choice(v.decision.code)
        if choice is None:
            continue
        mid = ctx.member_id_by_uuid.get(v.uuid)
        if mid is None:
            mid = db.upsert_member(conn, v.uuid, v.fullName)
            ctx.member_id_by_uuid[v.uuid] = mid

        pid: int | None = None
        party = faction_to_party(v.faction.name if v.faction else None)
        if party is not None:
            short, full = party
            pid = ctx.party_id_by_short.get(short)
            if pid is None:
                pid = db.upsert_party(conn, short, full)
                ctx.party_id_by_short[short] = pid
        ballot_rows.append((mid, choice, pid))

    vote_id = db.upsert_vote(
        conn,
        riigikogu_uuid=str(voting.uuid),
        voted_at=voting.startDateTime,
        title=voting.description,
        vote_type_slug=vote_type_slug(voting.description),
        agenda_item=None,
        yes_count=voting.inFavor or 0,
        no_count=voting.against or 0,
        abstain_count=voting.abstained or 0,
        absent_count=voting.absent or 0,
    )
    db.replace_ballots(conn, vote_id, ballot_rows)

    draft = voting.relatedDraft
    document = voting.relatedDocument
    slug = vote_type_slug(voting.description)
    db.link_vote(
        conn,
        vote_id=vote_id,
        sitting_id=sitting_id,
        draft_uuid=str(draft.uuid) if draft else None,
        draft_title=draft.title if draft else None,
        draft_mark=str(draft.mark) if draft and draft.mark is not None else None,
        document_title=document.title if document else None,
        required_majority=required_majority(
            slug, draft.title if draft else None, document.title if document else None
        ),
    )


def _write_sitting(conn, voting: Voting, ctx: WriteContext, vote_day: date) -> int:
    term, mapped = vote_session(voting, ctx.sessions)
    assert voting.sitting is not None
    cached = ctx.sitting_id_by_uuid.get(voting.sitting.uuid)
    if cached is not None:
        sid, known_term = cached
        if known_term != term:
            raise ValueError(f"{voting.uuid}: one sitting cannot span two terms")
        return sid
    tid = ctx.term_id(conn, term)
    session_id = ctx.session_id_by_key.get((mapped.membership, mapped.number)) if mapped else None
    sid = db.upsert_sitting(
        conn,
        riigikogu_uuid=str(voting.sitting.uuid),
        title=voting.sitting.title,
        sitting_date=vote_day,
        term_id=tid,
        session_id=session_id,
    )
    ctx.sitting_id_by_uuid[voting.sitting.uuid] = sid, term
    return sid


def write_member(conn, m: PlenaryMember, ctx: WriteContext, active: bool = True) -> None:
    """Upsert a member and write enrichment + committee/district terms + active flag.

    Faction is NOT set here. The per-ballot ``voters[].faction`` in each voting is the source
    of truth for faction-at-time (see CLAUDE.md) and is written by ``write_voting``. The
    ``/api/plenary-members`` ``factions[]`` snapshot is unreliable for the current faction —
    it lists every faction a member ever held, oldest-first, all flagged ``active``, with no
    dates — so using it here previously wiped substitutes' real faction to non-attached.
    """
    mid = ctx.member_id_by_uuid.get(m.uuid)
    if mid is None:
        mid = db.upsert_member(conn, m.uuid, m.fullName)
        ctx.member_id_by_uuid[m.uuid] = mid

    # A name in an old ballot may predate a verified name change. Keep the slug stable.
    conn.execute(
        "UPDATE members SET full_name=%s WHERE id=%s AND full_name<>%s",
        (m.fullName, mid, m.fullName),
    )
    db.enrich_member(conn, mid, member_fields(m))
    db.set_member_active(conn, mid, active)
    if ctx.roster_number is not None:
        record_service(conn, mid, ctx.roster_number, m, active)
    for ct in committee_terms(m):
        number = ct.term_number or ctx.roster_number
        if not number:
            continue
        ctx.term_id(conn, number)
        cid = db.upsert_committee(
            conn, riigikogu_uuid=ct.uuid, name=ct.name, type_code=ct.type_code
        )
        db.set_member_committee(
            conn,
            term=number,
            member_id=mid,
            committee_id=cid,
            role_code=ct.role_code,
            started_on=ct.started_on,
            ended_on=ct.ended_on,
        )
    for dt in district_terms(m):
        did = db.upsert_district(conn, code=dt.code, name=dt.name)
        tid = ctx.term_id(conn, dt.term_number)
        db.set_member_district(conn, member_id=mid, district_id=did, term_id=tid)


def write_eurovoc_taxonomy(conn, fields_et, fields_en, micro_et, micro_en) -> int:
    """Write the Eurovoc taxonomy. fields_* are the /fields trees; micro_* are dicts
    {etid: raw microthes response} for et / en. Returns descriptor count."""
    f_et, m_et = parse_fields(fields_et)
    f_en, m_en = parse_fields(fields_en)
    en_field = {r.efid: r.text for r in f_en}
    en_micro = {r.etid: r.text for r in m_en}
    for r in f_et:
        db.upsert_eurovoc_field(
            conn,
            efid=r.efid,
            uuid=r.uuid,
            code=r.code,
            text_et=r.text,
            text_en=en_field.get(r.efid),
        )
    for r in m_et:
        db.upsert_eurovoc_microthes(
            conn,
            etid=r.etid,
            uuid=r.uuid,
            code=r.code,
            text_et=r.text,
            text_en=en_micro.get(r.etid),
            field_efid=r.field_efid,
        )
    n = 0
    for etid, raw_et in micro_et.items():
        en_desc = {
            d.edid: d.text for d in parse_microthes_descriptors(micro_en.get(etid, {"etid": etid}))
        }
        for d in parse_microthes_descriptors(raw_et):
            db.upsert_eurovoc_descriptor(
                conn,
                edid=d.edid,
                uuid=d.uuid,
                code=d.code,
                text_et=d.text,
                text_en=en_desc.get(d.edid),
                microthesaurus_etid=d.microthesaurus_etid,
            )
            n += 1
    return n


def _descriptor_exists(conn, edid: int) -> bool:
    with conn.cursor() as cur:
        cur.execute("SELECT 1 FROM eurovoc_descriptors WHERE edid = %s", (edid,))
        return cur.fetchone() is not None


def write_volume_topics(conn, draft_uuid: str, edid_texts: list[tuple[int, str]]) -> None:
    """Link a bill (draft_uuid) to its descriptors. A descriptor missing from the taxonomy is
    inserted from the draft's (edid, text) so no link is dropped (microthesaurus stays NULL)."""
    for edid, text in edid_texts:
        if not _descriptor_exists(conn, edid):
            db.upsert_eurovoc_descriptor(
                conn,
                edid=edid,
                uuid=None,
                code=None,
                text_et=text or str(edid),
                text_en=None,
                microthesaurus_etid=None,
            )
        db.add_volume_topic(conn, draft_uuid=draft_uuid, descriptor_edid=edid)
