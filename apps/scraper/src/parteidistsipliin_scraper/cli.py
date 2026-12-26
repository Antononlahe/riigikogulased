from __future__ import annotations

import asyncio
import json
from datetime import date, datetime, timedelta
from pathlib import Path

import typer
from dotenv import load_dotenv

from parteidistsipliin_scraper import coverage, db, elections, revisions
from parteidistsipliin_scraper import terms as parliament
from parteidistsipliin_scraper.api_cache import ApiVoteCache
from parteidistsipliin_scraper.api_client import ApiClient
from parteidistsipliin_scraper.api_models import PlenaryMember, SittingGroup, Voting
from parteidistsipliin_scraper.ariregister_cache import AriregisterCache
from parteidistsipliin_scraper.ariregister_client import AriregisterClient
from parteidistsipliin_scraper.ariregister_models import (
    card_to_party_term,
    match_candidate,
    memberships_to_party_terms,
)
from parteidistsipliin_scraper.ariregister_parse import parse_member_history, parse_search_results
from parteidistsipliin_scraper.election_cache import ElectionCache
from parteidistsipliin_scraper.enrich import photo_download_url
from parteidistsipliin_scraper.eurovoc_cache import EurovocCache
from parteidistsipliin_scraper.eurovoc_models import (
    parse_draft_descriptor_edids,
    parse_draft_outcome,
    parse_fields,
)
from parteidistsipliin_scraper.expense_parse import parse_year as parse_expense_year
from parteidistsipliin_scraper.lemmatize import lemmatize
from parteidistsipliin_scraper.photo import write_thumbnail
from parteidistsipliin_scraper.profile_cache import ProfileCache
from parteidistsipliin_scraper.profile_client import ProfileClient
from parteidistsipliin_scraper.profile_parse import parse_profile
from parteidistsipliin_scraper.verbatim_cache import VerbatimCache
from parteidistsipliin_scraper.verbatim_parse import parse_sitting, sitting_links
from parteidistsipliin_scraper.writer import (
    WriteContext,
    write_erakond_terms,
    write_eurovoc_taxonomy,
    write_member,
    write_sessions,
    write_volume_topics,
    write_voting,
)

load_dotenv()
app = typer.Typer(add_completion=False, help="Riigikogu API ingestion.")


def _new_context(cache: ApiVoteCache) -> WriteContext:
    return WriteContext(sessions=cache.read_sessions())


async def _fetch_sessions(client: ApiClient, cache: ApiVoteCache) -> None:
    cache.write_sessions(await client.get_json("/api/sessions"))


async def _scrape_range(
    start: date, end: date, *, cache_only: bool = False, scheduled: bool = False
) -> int:
    cache = ApiVoteCache()
    if cache_only:
        async with ApiClient() as client:
            await _fetch_sessions(client, cache)
            return await _scrape_into(client, None, start, end, cache, None, cache_only=True)
    with db.connect() as conn:
        async with ApiClient() as client:
            await _fetch_sessions(client, cache)
            ctx = _new_context(cache)
            write_sessions(conn, ctx)
            n = await _scrape_into(client, conn, start, end, cache, ctx)
            if n:
                parliament.refresh_faction_history(conn)
                db.refresh_alignment(conn)
            if scheduled:
                parliament.mark_complete(conn, "votes", end)
            conn.commit()
            return n


async def _scrape_into(client, conn, start, end, cache, ctx, *, cache_only=False) -> int:
    n = 0
    for lo, hi in _month_ranges(start, end):
        groups = await client.get_json(
            "/api/votings", {"startDate": lo.isoformat(), "endDate": hi.isoformat()}
        )
        expected: dict[str, int | None] = {}
        for group in (SittingGroup.model_validate(x) for x in groups):
            for summary in group.votings:
                if summary.uuid in expected and expected[summary.uuid] != group.membership:
                    raise ValueError(f"Conflicting terms for {summary.uuid}")
                expected[summary.uuid] = group.membership
        if not expected:
            continue
        present = set()
        if not cache_only:
            for saved in conn.execute(
                """SELECT v.riigikogu_uuid::text id,t.number FROM votes v
                   LEFT JOIN sittings s ON s.id=v.sitting_id
                   LEFT JOIN riigikogu_terms t ON t.id=s.term_id
                   WHERE v.riigikogu_uuid=ANY(%s::uuid[])""",
                (list(expected),),
            ):
                uuid = saved["id"]
                if saved["number"] and expected[uuid] and saved["number"] != expected[uuid]:
                    raise ValueError(f"Stored vote term conflicts with list for {uuid}")
                if saved["number"]:
                    present.add(uuid)
        fetched = []
        pending = []
        for uuid, number in expected.items():
            raw = cache.get_voting(uuid)
            if raw and raw.get("membership") and number and raw["membership"] != number:
                raise ValueError(f"Term changed for {uuid}")
            if not raw:
                raw = await client.get_json(f"/api/votings/{uuid}")
                if raw.get("uuid") != uuid:
                    raise ValueError(f"Wrong vote for {uuid}")
                raw["membership"] = number
                Voting.model_validate(raw)
                fetched.append(raw)
            if not cache_only and uuid not in present:
                pending.append(
                    Voting.model_validate({**raw, "membership": number or raw.get("membership")})
                )
        cache.append_many(fetched)
        for vote in sorted(pending, key=lambda x: x.startDateTime):
            write_voting(conn, vote, ctx)
        n += len(fetched) if cache_only else len(pending)
    return n


@app.command()
def backfill(
    start: datetime = typer.Option(..., "--from", help="Inclusive start date (YYYY-MM-DD)."),  # noqa: B008
    end: datetime | None = typer.Option(None, "--to", help="Inclusive end date; default today."),  # noqa: B008
    cache_only: bool = typer.Option(False, "--cache-only", help="Write the cache only."),
) -> None:
    """Ingest every sitting day in the range from the API (writes cache + database)."""
    end_date = end.date() if end else parliament.today()
    n = asyncio.run(_scrape_range(start.date(), end_date, cache_only=cache_only))
    verb = "Cached" if cache_only else "Ingested"
    typer.echo(f"{verb} {n} new votings between {start.date()} and {end_date}.")


@app.command()
def daily() -> None:
    """Catch up from the last successful run, repeating the last three Tallinn days."""
    end = parliament.today() - timedelta(days=1)
    with db.connect() as conn:
        start = parliament.overlap_start(conn, "votes", end)
    n = asyncio.run(_scrape_range(start, end, scheduled=True))
    typer.echo(f"Ingested {n} votings between {start} and {end}.")


@app.command()
def migrate() -> None:
    """Apply any pending SQL migrations to the database (no data ingest).

    The migration files create their own objects (e.g. 0006 creates + populates the
    ballot_alignment materialized view), so no separate refresh is needed here.
    """
    with db.connect() as conn:
        ran = db.apply_migrations(conn)
    typer.echo(f"Applied migrations: {', '.join(ran) if ran else 'none (up to date)'}.")


@app.command()
def verify_archive(
    start: datetime = typer.Option(..., "--from"),  # noqa: B008
    end: datetime = typer.Option(..., "--to"),  # noqa: B008
    online: bool = typer.Option(False, "--online", help="Compare the official vote list too."),
    speeches: bool = typer.Option(False, "--speeches", help="Check archived transcript IDs."),
) -> None:
    """Compare vote identities, terms, sessions and optionally speech attribution."""
    if start > end:
        raise typer.BadParameter("Invalid date range")
    lo, hi = start.date(), end.date()
    official = asyncio.run(coverage.official_votes(_month_ranges(lo, hi))) if online else None
    with db.connect() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        result = coverage.verify(conn, lo, hi, official, speeches=speeches)
    typer.echo(json.dumps(result, sort_keys=True))


@app.command()
def thresholds() -> None:
    """Backfill votes.required_majority + document_title from the on-disk votings cache.

    One-off after migration 0022 (new votings get both at ingest; rebuild replays the
    cache through write_voting anyway). Offline; idempotent.
    """
    from parteidistsipliin_scraper.api_parse import required_majority, vote_type_slug

    cache = ApiVoteCache()
    rows = []
    for v in (Voting.model_validate(x) for x in cache.read_votings()):
        draft_title = v.relatedDraft.title if v.relatedDraft else None
        doc_title = v.relatedDocument.title if v.relatedDocument else None
        rm = required_majority(vote_type_slug(v.description), draft_title, doc_title)
        rows.append((rm, doc_title, v.uuid))
    with db.connect() as conn:
        with conn.cursor() as cur:
            cur.executemany(
                "UPDATE votes SET required_majority = %s, document_title = %s "
                "WHERE riigikogu_uuid = %s",
                rows,
            )
        conn.commit()
    n51 = sum(1 for r in rows if r[0] == "members")
    typer.echo(f"Classified {len(rows)} votings ({n51} need 51 votes).")


def _restore_parties(conn, members, ctx) -> None:
    ar_cache = AriregisterCache()
    for m in members:
        shtml = ar_cache.read_search(m.fullName)
        if shtml is None:
            continue
        cand = match_candidate(
            parse_search_results(shtml), full_name=m.fullName, date_of_birth=m.dateOfBirth
        )
        if cand is None:
            continue
        if cand.person_id:
            hhtml = ar_cache.read_history(cand.person_id)
            terms = memberships_to_party_terms(parse_member_history(hhtml)) if hhtml else []
        else:
            pt = card_to_party_term(cand.party_name)
            terms = [pt] if pt else []
        if terms:
            write_erakond_terms(conn, m.uuid, m.fullName, terms, ctx)


@app.command()
def rebuild(
    skip_speeches: bool = typer.Option(False, "--skip-speeches", help="Skip the transcript index."),
) -> None:
    """Rebuild the database from the on-disk API cache, with no network access."""
    cache = ApiVoteCache()
    votings = cache.read_votings()
    members = cache.read_members(legacy=True)
    ctx = _new_context(cache)
    with db.connect() as conn:
        db.apply_migrations(conn)
        latest = parliament.published_terms(conn)[-1]["number"]
        if latest > parliament.roster_term(cache.read_members()):
            raise ValueError("The archived roster predates the published term")
        write_sessions(conn, ctx)
        for v in votings:
            write_voting(conn, v, ctx)
        parliament.refresh_faction_history(conn)
        ctx.roster_number = parliament.roster_term(members)
        for m in members:
            write_member(conn, m, ctx, active=True)
        for m in cache.read_members_extra():
            ctx.roster_number = (
                m.plenaryMembership.membershipNumber if m.plenaryMembership else None
            )
            if ctx.roster_number:
                ctx.term_id(conn, ctx.roster_number)
            write_member(conn, m, ctx, active=False)
        ctx.roster_number = parliament.roster_term(members)
        _restore_parties(conn, members, ctx)
        for number, day, declared_on, roster in cache.roster_snapshots():
            if number != parliament.roster_term(roster) or len(roster) != 101:
                raise ValueError("Invalid archived roster")
            if number == 16 and ctx.roster_number != 16:
                _replay_elections(conn)
                elections.activate(conn, "RK_2027", declared_on, number, len(roster))
            elif number not in (15, 16):
                raise ValueError("Unknown roster term")
            ctx.roster_number = number
            for m in roster:
                write_member(conn, m, ctx)
            parliament.finish_roster(conn, number, [m.uuid for m in roster], day)
            _restore_parties(conn, roster, ctx)
            members = roster
        parliament.restore_history(conn, cache.read_service_history())
        ec = EurovocCache()
        fields_et, fields_en = ec.read_fields("et"), ec.read_fields("en")
        if fields_et and fields_en:
            etids = sorted({m.etid for m in parse_fields(fields_et)[1]})
            micro = {
                lang: {
                    etid: ec.read_microthes(etid, lang)
                    for etid in etids
                    if ec.read_microthes(etid, lang) is not None
                }
                for lang in ("et", "en")
            }
            write_eurovoc_taxonomy(conn, fields_et, fields_en, micro["et"], micro["en"])
            for draft_uuid in db.distinct_draft_uuids(conn):
                raw = ec.read_draft(draft_uuid)
                if raw:
                    # The cached draft JSON also carries the bill's outcome; write it so an offline
                    # rebuild reproduces draft_outcomes (0009) instead of leaving the timeline's
                    # adopted/rejected badges NULL. Mirrors _ingest_draft_topics.
                    _write_draft_outcome(conn, draft_uuid, raw)
                    et = parse_draft_descriptor_edids(raw)
                    if et:
                        write_volume_topics(conn, draft_uuid, et)
        _replay_elections(conn)
        for term in parliament.published_terms(conn):
            speech_raw = cache.read_speeches(term["number"])
            if speech_raw:
                _ingest_speech_stats(
                    conn,
                    speech_raw,
                    term["number"],
                    term["started_on"] or term["declared_on"],
                    None,
                )
        # Replay cached verbatims -> searchable speeches (re-lemmatised). Needs the `nlp`
        # extra; skip (don't fail the rebuild) if EstNLTK isn't installed.
        verbatim_sittings = [] if skip_speeches else VerbatimCache().read_all()
        if verbatim_sittings:
            try:
                _ingest_verbatims(conn, verbatim_sittings, no_lemma=False)
            except ImportError:
                typer.echo("EstNLTK not installed; skipping verbatim speech index in rebuild.")
        conn.commit()
        db.refresh_alignment(conn)
        conn.commit()
        if verbatim_sittings:
            db.refresh_signatures(conn)
            conn.commit()
        # Replay cached member profile pages -> CV data (bio, hobbies, universities, caucuses).
        prof_cache = ProfileCache()
        if prof_cache.read_all():
            _write_profiles(conn, prof_cache, sorted(db.all_member_riigikogu_ids(conn)))
            conn.commit()
    kuluhuvitised()
    typer.echo(
        f"Rebuilt {len(votings)} votings, {len(ctx.sitting_id_by_uuid)} sittings, "
        f"{len(members)} members from cache."
    )


@app.command()
def members() -> None:
    """Refresh members + factions + enrichment from /api/plenary-members."""
    asyncio.run(_refresh_members())


@app.command()
def activate_term(
    declared_on: datetime = typer.Option(..., "--declared-on", help="Official declaration date."),  # noqa: B008
) -> None:
    """Publish XVI only after the official declaration, a complete count and confirmed roster."""
    asyncio.run(_refresh_members(declared_on.date()))


async def _refresh_members(declared_on: date | None = None) -> None:
    cache = ApiVoteCache()
    async with ApiClient() as client:
        await _fetch_sessions(client, cache)
        raw = await client.get_json("/api/plenary-members")
        listed = [PlenaryMember.model_validate(m) for m in raw]
        number = parliament.roster_term(listed)
        ids = [m.uuid for m in listed]
        if len(ids) != 101 or any(m.active is False for m in listed):
            raise ValueError(f"Incomplete roster ({len(ids)}). Preserving the previous roster.")
        with db.connect() as conn:
            ctx = _new_context(cache)
            ctx.roster_number = number
            write_sessions(conn, ctx)
            if declared_on and any(
                not m.plenaryMembership
                or not m.plenaryMembership.startDate
                or m.plenaryMembership.startDate < declared_on
                or m.plenaryMembership.startDate > parliament.today()
                for m in listed
            ):
                raise ValueError("Check official service dates before activating this roster")
            if declared_on:
                elections.activate(conn, "RK_2027", declared_on, number, len(listed))
            active_term = parliament.published_terms(conn)[-1]
            if number != active_term["number"]:
                raise ValueError("Roster changed terms. Verify the declaration and activate first.")
            for m in listed:
                write_member(conn, m, ctx, active=True)
            parliament.finish_roster(conn, number, ids, parliament.today())
            parliament.restore_history(conn, cache.read_service_history())
            # The next vote archive may contain names missing from the current roster.
            # Only fetch a historical biography once, never mark old MPs as new-term MPs.
            gap_ids = [
                r["riigikogu_id"]
                for r in conn.execute(
                    """SELECT riigikogu_id FROM members WHERE date_of_birth IS NULL
                   AND NOT (riigikogu_id=ANY(%s))""",
                    (ids,),
                )
            ]
            if declared_on:
                conn.execute(
                    "INSERT INTO import_progress(source,through_date) VALUES ('verbatims',%s) "
                    "ON CONFLICT(source) DO UPDATE SET through_date=least("
                    "import_progress.through_date,excluded.through_date)",
                    (declared_on,),
                )
            _replay_elections(conn, skip_stale=True)
        cache.archive_roster(raw, number, active_term["declared_on"], parliament.today())
        extra = {
            m.uuid: m.model_dump(mode="json")
            for m in cache.read_members_extra()
            if m.uuid not in ids
        }
        with db.connect() as conn:
            ctx.roster_number = None
            for uuid in gap_ids:
                rec = await client.get_json(f"/api/plenary-members/{uuid}")
                if rec.get("uuid") != uuid:
                    raise ValueError("Unexpected member UUID")
                extra[uuid] = rec
                write_member(conn, PlenaryMember.model_validate(rec), ctx, active=False)
            cache.write_members_extra(list(extra.values()))
            _replay_elections(conn, skip_stale=True)
        typer.echo(f"Refreshed {len(listed)} active + {len(gap_ids)} former members.")


@app.command()
def photos(
    files_only: bool = typer.Option(
        False, "--files-only", help="Prepare a deployment without editing the DB."
    ),
) -> None:
    """Download member photos, compress to thumbnails, and record their paths."""
    asyncio.run(_refresh_photos(files_only))


async def _refresh_photos(files_only: bool = False) -> None:
    cache = ApiVoteCache()
    members_list = cache.read_members()
    paths = {}
    async with ApiClient() as client:
        for m in members_list:
            if m.photo is None:
                continue
            data = await client.get_bytes(photo_download_url(m.photo.uuid))
            paths[m.uuid] = write_thumbnail(m.uuid, data)
    if not files_only:
        with db.connect() as conn:
            for uuid, thumb_path in paths.items():
                mid = db.member_id_by_riigikogu_id(conn, uuid)
                if mid:
                    db.set_member_thumb(conn, mid, thumb_path)
    typer.echo(f"Wrote {len(paths)} member thumbnails.")


@app.command()
def erakond(
    refresh: bool = typer.Option(False, "--refresh", help="Re-fetch even if cached."),
) -> None:
    """Resolve each member's party (erakond) membership from the ariregister registry."""
    asyncio.run(_refresh_erakond(refresh))


async def _refresh_erakond(refresh: bool) -> None:
    api_cache = ApiVoteCache()
    members_list = api_cache.read_members()
    ar_cache = AriregisterCache()
    matched = unmatched = 0
    with db.connect() as conn:
        ctx = _new_context(api_cache)
        ctx.roster_number = parliament.roster_term(members_list)
        if ctx.roster_number != parliament.published_terms(conn)[-1]["number"]:
            raise ValueError("Refresh the published roster before updating parties")
        async with AriregisterClient() as client:
            for m in members_list:
                shtml = ar_cache.read_search(m.fullName)
                if shtml is None or refresh:
                    shtml = await client.search(m.fullName)
                    ar_cache.write_search(m.fullName, shtml)
                cand = match_candidate(
                    parse_search_results(shtml), full_name=m.fullName, date_of_birth=m.dateOfBirth
                )
                if cand is None:
                    unmatched += 1
                    continue
                if cand.person_id:
                    hhtml = ar_cache.read_history(cand.person_id)
                    if hhtml is None or refresh:
                        hhtml = await client.history(cand.person_id)
                        ar_cache.write_history(cand.person_id, hhtml)
                    terms = memberships_to_party_terms(parse_member_history(hhtml))
                else:
                    # No member-history link: the search card carries only the current party.
                    pt = card_to_party_term(cand.party_name)
                    terms = [pt] if pt else []
                if not terms:
                    unmatched += 1
                    continue
                write_erakond_terms(conn, m.uuid, m.fullName, terms, ctx)
                matched += 1
        conn.commit()
        db.refresh_alignment(conn)
        conn.commit()
    typer.echo(f"Erakond: matched {matched}, unmatched {unmatched} of {len(members_list)} members.")


@app.command()
def eurovoc(
    refresh: bool = typer.Option(False, "--refresh", help="Re-fetch even if cached."),
) -> None:
    """Ingest the Eurovoc taxonomy + each bill's subject descriptors."""
    asyncio.run(_refresh_eurovoc(refresh))


async def _refresh_eurovoc(refresh: bool) -> None:
    ec = EurovocCache()
    async with ApiClient() as client:
        # Fetch the taxonomy into the cache first, holding NO DB connection: the live
        # taxonomy fetch is ~256 calls at 1 req/s (~4 min), and a Neon connection left idle
        # that long is dropped by the pooler ("SSL connection has been closed unexpectedly")
        # before the first write. The draft phase below interleaves fetch+write (<=1s idle),
        # so it keeps its connection alive.
        fields = {}
        for lang in ("et", "en"):
            if refresh or ec.read_fields(lang) is None:
                raw = await client.get_json("/api/eurovoc/fields", {"lang": lang})
                ec.write_fields(lang, raw)
            fields[lang] = ec.read_fields(lang)
        etids = sorted({m.etid for m in parse_fields(fields["et"])[1]})
        micro = {"et": {}, "en": {}}
        for etid in etids:
            for lang in ("et", "en"):
                if refresh or ec.read_microthes(etid, lang) is None:
                    raw = await client.get_json(
                        "/api/eurovoc/microthes", {"etid": etid, "lang": lang}
                    )
                    ec.write_microthes(etid, lang, raw)
                micro[lang][etid] = ec.read_microthes(etid, lang)
        with db.connect() as conn:
            n = write_eurovoc_taxonomy(conn, fields["et"], fields["en"], micro["et"], micro["en"])
            conn.commit()
            n_drafts = await _ingest_draft_topics(client, conn, ec, refresh)
    typer.echo(f"Eurovoc: {len(etids)} microthesauruses, {n} descriptors, {n_drafts} bills linked.")


async def _ingest_draft_topics(client, conn, ec, refresh: bool) -> int:
    n = 0
    for draft_uuid in db.distinct_draft_uuids(conn):
        raw = ec.read_draft(draft_uuid)
        if raw is None or refresh:
            raw = await client.get_json(f"/api/volumes/drafts/{draft_uuid}")
            ec.write_draft(draft_uuid, raw)
        _write_draft_outcome(conn, draft_uuid, raw)
        edid_texts = parse_draft_descriptor_edids(raw)
        if edid_texts:
            write_volume_topics(conn, draft_uuid, edid_texts)
            n += 1
    conn.commit()
    return n


def _write_draft_outcome(conn, draft_uuid: str, raw: dict) -> None:
    """Persist a bill's final outcome (stage/status/accepted) from its draft JSON."""
    outcome = parse_draft_outcome(raw)
    db.upsert_draft_outcome(
        conn,
        draft_uuid=draft_uuid,
        stage=outcome.stage,
        status=outcome.status,
        accepted_on=outcome.accepted_on,
    )


def _ingest_speech_stats(conn, raw: list[dict], term: int, start: date, end: date | None) -> int:
    """Upsert per-member speech counts from /api/statistics/speeches/plenary into the DB."""
    n = 0
    for m in raw:
        mid = db.member_id_by_riigikogu_id(conn, m["uuid"])
        if mid is None:
            continue  # a stats uuid we don't have as a member (shouldn't happen for XV)
        db.upsert_speech_stats(
            conn,
            term=term,
            member_id=mid,
            speeches=m.get("speeches") or 0,
            questions=m.get("questions") or 0,
            procedural=m.get("procedural") or 0,
            total=m.get("total") or 0,
            period_start=start,
            period_end=end,
        )
        n += 1
    return n


@app.command()
def speeches() -> None:
    """Ingest per-member plenary speech statistics (kõned/küsimused/protseduurilised)."""
    asyncio.run(_refresh_speeches())


@app.command()
def signatures() -> None:
    """Recompute signature words (distinctive lemmas per member + party) from member_speeches."""
    with db.connect() as conn:
        n = db.refresh_signatures(conn)
        conn.commit()
    typer.echo(
        f"Wrote {n} signature-term rows." if n else "signature_terms absent; run migrate first."
    )


@app.command()
def profiles(
    refresh: bool = typer.Option(False, "--refresh", help="Re-fetch even if cached."),
    fetch_only: bool = typer.Option(False, "--fetch-only", help="Fetch + cache only, no DB write."),
) -> None:
    """Scrape member profile pages -> gzip cache, then write CV data (bio, hobbies, groups) to DB.

    Profiles are fetched at 1 req/s. The raw HTML is cached (committed) so `rebuild` reproduces
    the DB with no network. Hobby/profession tagging is a separate step: `profiles-tag`.
    """
    with db.connect() as conn:
        uuids = sorted(db.all_member_riigikogu_ids(conn))
    cache = ProfileCache()
    fetched = asyncio.run(_fetch_profiles(cache, uuids, refresh))
    typer.echo(f"Fetched {fetched} profiles ({len(uuids)} members, rest cached).")
    if fetch_only:
        return
    with db.connect() as conn:
        n = _write_profiles(conn, cache, uuids)
        conn.commit()
    typer.echo(f"Wrote profile rows for {n} members.")


async def _fetch_profiles(cache: ProfileCache, uuids: list[str], refresh: bool) -> int:
    fetched = 0
    async with ProfileClient() as client:
        for uuid in uuids:
            if not refresh and cache.has(uuid):
                continue
            cache.write(uuid, await client.profile(uuid))
            fetched += 1
    return fetched


def _write_profiles(conn, cache: ProfileCache, uuids: list[str]) -> int:
    from parteidistsipliin_scraper.children_overrides import load_children_overrides
    from parteidistsipliin_scraper.profile_tags import higher_ed_institutions, load_tag_map
    from parteidistsipliin_scraper.towns import coords_for

    tag_map = load_tag_map()
    children_overrides = load_children_overrides()
    hobby_map = tag_map.get("hobby", {})
    prof_map = tag_map.get("profession", {})
    misses: list[str] = []
    n = 0
    for uuid in uuids:
        html = cache.read(uuid)
        if html is None:
            continue
        mid = db.member_id_by_riigikogu_id(conn, uuid)
        if mid is None:
            continue
        p = parse_profile(html)
        if uuid in children_overrides:
            p.children_count = children_overrides[uuid]
        coords = coords_for(p.birthplace_town)
        if p.birthplace_town and coords is None:
            misses.append(p.birthplace_town)
        db.write_member_profile(
            conn,
            mid,
            p,
            profession_tag=prof_map.get(uuid),
            hobbies=[(h, hobby_map.get(h, "Muu")) for h in p.hobbies_raw],
            universities=higher_ed_institutions(p.education_raw),
            coords=coords,
        )
        n += 1
    if misses:
        uniq = sorted(set(misses))
        typer.echo(f"  no coords for {len(uniq)} birthplaces (add to towns.py): {uniq}")
    return n


def _month_ranges(start: date, end: date):
    """Yield (lo, hi) inclusive day ranges, one per calendar month, clipped to [start, end]."""
    cur = date(start.year, start.month, 1)
    while cur <= end:
        nxt = date(cur.year + 1, 1, 1) if cur.month == 12 else date(cur.year, cur.month + 1, 1)
        yield max(cur, start), min(nxt - timedelta(days=1), end)
        cur = nxt


def _ingest_verbatims(
    conn,
    sittings: list[dict],
    *,
    no_lemma: bool,
    chunk: int = 500,
    indexed: set[str] | None = None,
    fresh: bool = False,
) -> int:
    """Parse, lemmatise and upsert. Returns the number of row changes, including revisions.

    Writes are batched (chunked executemany) rather than one round-trip per speech: at ~5k
    speeches a remote per-row insert is dominated by ~100ms RTT each.
    """
    terms = parliament.published_terms(conn)
    by_term = {t["number"]: coverage.speaker_names(conn, t["number"]) for t in terms}
    windows = coverage.service_windows(conn)
    today = parliament.today()
    reconcile = fresh and not no_lemma
    existing = (
        revisions.indexed_texts(conn, {date.fromisoformat(s["date"][:10]) for s in sittings})
        if reconcile and sittings
        else {}
    )
    batch: list[tuple] = []
    n = 0
    for sitting in sittings:
        day = date.fromisoformat(sitting["date"][:10])
        number = parliament.term_for_day(terms, day)
        if sitting.get("membership") not in (None, number):
            raise ValueError(f"Transcript on {day} conflicts with the published term")
        speakers = coverage.serving_speakers(by_term[number], windows, number, day)
        records = parse_sitting(sitting, speakers)
        if reconcile and day < today:
            n += revisions.reconcile(conn, number, day, sitting, records)
        for rec in records:
            if indexed is not None and rec.speech_key in indexed:
                continue
            previous = existing.get(rec.speech_key)
            same_text = previous and revisions.unchanged(rec, previous)
            if same_text and revisions.same_metadata(rec, previous, number):
                continue
            lemmas = None if no_lemma or same_text else lemmatize(rec.text)
            batch.append(
                (
                    rec.member_id,
                    rec.speech_key,
                    rec.speaker_uuid,
                    rec.spoken_at,
                    rec.sitting_date,
                    rec.sitting_type,
                    rec.agenda_title,
                    rec.steno_link,
                    rec.text,
                    lemmas,
                    number,
                )
            )
            if len(batch) >= chunk:
                n += db.upsert_speeches(conn, batch)
                batch = []
    n += db.upsert_speeches(conn, batch)
    return n


@app.command()
def repair_transcripts() -> None:
    """Recover missing speech entries without replacing newer indexed transcripts."""
    sittings = VerbatimCache().read_all()
    with db.connect() as conn:
        indexed = {
            r["speech_key"]
            for r in conn.execute(
                """SELECT speech_key FROM member_speeches
                   WHERE search IS NOT NULL OR lemma_text IS NOT NULL"""
            )
        }
        conn.commit()
        changed = _ingest_verbatims(conn, sittings, no_lemma=False, indexed=indexed)
        if changed:
            db.refresh_signatures(conn)
        typer.echo(f"Repaired {changed} entries across {len(sittings)} transcript sittings.")


@app.command()
def verbatims(
    start: datetime | None = typer.Option(None, "--from", help="Default: resume daily ingest."),  # noqa: B008
    end: datetime | None = typer.Option(None, "--to", help="Inclusive end date; default today."),  # noqa: B008
    cache_only: bool = typer.Option(False, "--cache-only", help="Fetch + cache only, no DB."),
    no_lemma: bool = typer.Option(False, "--no-lemma", help="Skip lemmatisation."),
) -> None:
    """Ingest sitting stenograms -> per-member searchable speeches (Vabamorf-lemmatised).

    Fetches /api/steno/verbatims month by month, archives each sitting (gzip), and indexes
    every member-attributed SPEECH event. Needs the `nlp` extra (EstNLTK) unless --no-lemma.
    """
    end_date = end.date() if end else parliament.today()
    scheduled = start is None and end is None and not cache_only and not no_lemma
    if start:
        start_date = start.date()
    elif scheduled:
        with db.connect() as conn:
            # Edited transcripts can arrive months after a sitting. Recheck a full
            # year once a month, reusing indexed texts for unchanged speeches.
            days = 365 if end_date.day == 1 else 14
            start_date = parliament.overlap_start(conn, "verbatims", end_date, days=days)
    else:
        raise typer.BadParameter("--from is required for a manual range")
    cache = VerbatimCache()
    # Fetch is async (rate-limited API); the long lemmatise+DB ingest is plain synchronous
    # and runs OUTSIDE asyncio.run -- running ~25 min of blocking work inside the event loop
    # tripped a "loop stopped before Future completed" teardown that rolled back the ingest.
    sittings = asyncio.run(_fetch_verbatims(start_date, end_date))
    typer.echo(f"Fetched {len(sittings)} sittings between {start_date} and {end_date}.")
    if cache_only:
        for sitting in sittings:
            cache.write_sitting(sitting)
        return
    with db.connect() as conn:
        n = _ingest_verbatims(conn, sittings, no_lemma=no_lemma, fresh=True)
        if n and not no_lemma:
            terms = parliament.published_terms(conn)
            for number in {
                parliament.term_for_day(terms, date.fromisoformat(s["date"][:10])) for s in sittings
            }:
                db.refresh_signatures(conn, number)
        if scheduled:
            parliament.mark_complete(conn, "verbatims", end_date)
    for sitting in sittings:
        cache.write_sitting(sitting)
    typer.echo(f"Applied {n} transcript changes.")


async def _fetch_verbatims(start: date, end: date) -> list[dict]:
    seen = set()
    sittings: list[dict] = []
    async with ApiClient() as client:
        for lo, hi in _month_ranges(start, end):
            raw = await client.get_json(
                "/api/steno/verbatims", {"startDate": lo.isoformat(), "endDate": hi.isoformat()}
            )
            for sitting in raw:
                link = sitting_links(sitting.get("link"))[0]
                day = date.fromisoformat(sitting["date"][:10])
                if not link or link in seen or not lo <= day <= hi:
                    raise ValueError(f"Unexpected or duplicate transcript on {day}")
                seen.add(link)
                sittings.append(sitting)
    return sittings


def _year_windows(start: date, end: date):
    """Yield contiguous, non-overlapping ~1-year [lo, hi] windows covering [start, end].

    The speech-stats endpoint returns 418 ("teapot") for ranges beyond ~2 years, so the
    term-long query has to be chunked. Windows don't overlap, so per-member counts sum cleanly.
    """
    lo = start
    while lo <= end:
        hi = min(lo + timedelta(days=364), end)
        yield lo, hi
        lo = hi + timedelta(days=1)


async def _refresh_speeches() -> None:
    cache = ApiVoteCache()
    with db.connect() as conn:
        term = parliament.published_terms(conn)[-1]
    end = parliament.today()
    start = term["started_on"] or term["declared_on"]
    if start > end:
        typer.echo("Awaiting the first sitting.")
        return
    merged: dict[str, dict] = {}
    async with ApiClient() as client:
        for lo, hi in _year_windows(start, end):
            for m in await client.get_json(
                "/api/statistics/speeches/plenary",
                {"startDate": lo.isoformat(), "endDate": hi.isoformat(), "lang": "et"},
            ):
                acc = merged.setdefault(
                    m["uuid"],
                    {"uuid": m["uuid"], "speeches": 0, "questions": 0, "procedural": 0, "total": 0},
                )
                for k in ("speeches", "questions", "procedural", "total"):
                    acc[k] += m.get(k) or 0
    raw = list(merged.values())
    cache.write_speeches(raw, term["number"])
    with db.connect() as conn:
        n = _ingest_speech_stats(conn, raw, term["number"], start, end)
        conn.commit()
    typer.echo(f"Speech stats: {n} members of {len(raw)} ingested.")


@app.command()
def drafts(
    refresh: bool = typer.Option(False, "--refresh", help="Re-fetch even if cached."),
) -> None:
    """Backfill each bill's final outcome (adopted/rejected/...) into draft_outcomes.

    Reads the draft endpoint for every draft_uuid referenced by a vote. Bills still in
    process resolve to a terminal stage later, so re-run (or --refresh) to keep current.
    """
    asyncio.run(_refresh_draft_outcomes(refresh))


async def _refresh_draft_outcomes(refresh: bool) -> None:
    ec = EurovocCache()
    n = fetched = 0
    async with ApiClient() as client:
        with db.connect() as conn:
            for draft_uuid in db.distinct_draft_uuids(conn):
                raw = ec.read_draft(draft_uuid)
                if raw is None or refresh:
                    raw = await client.get_json(f"/api/volumes/drafts/{draft_uuid}")
                    ec.write_draft(draft_uuid, raw)
                    fetched += 1
                _write_draft_outcome(conn, draft_uuid, raw)
                n += 1
            conn.commit()
    typer.echo(f"Draft outcomes: {n} bills ({fetched} fetched, rest from cache).")


def _replay_elections(conn, *, skip_stale: bool = False) -> None:
    cache = ElectionCache()
    for code in elections.ELECTIONS:
        candidates = cache.read(code, "ELECTION_CANDIDATES")
        if not candidates:
            continue
        release = elections.read_release(code, candidates, cache.read(code, "RESULTS"))
        if skip_stale:
            old = conn.execute(
                "SELECT candidates_hash,results_hash FROM election_releases WHERE election_code=%s",
                (code,),
            ).fetchone()
            if old and (old["candidates_hash"], old["results_hash"]) != (
                release.candidate_hash,
                release.result_hash,
            ):
                continue
        elections.publish(conn, release)


@app.command()
def election(
    election_code: str = typer.Option("RK_2027", help="RIA election code."),
    pending_only: bool = typer.Option(False, "--pending-only", help="Skip published terms."),
    refresh: bool = typer.Option(False, "--refresh", help="Download a fresh snapshot."),
) -> None:
    """Publish candidates before results exist, then publish verified count updates."""
    if election_code not in elections.ELECTIONS:
        raise typer.BadParameter("Unsupported election code")
    if pending_only:
        with db.connect() as conn:
            if any(
                row["election_code"] == election_code for row in parliament.published_terms(conn)
            ):
                typer.echo("Declaration verified. Skipping scheduled election poll.")
                return
    try:
        asyncio.run(_refresh_election(election_code, refresh))
    except Exception:
        if refresh:
            with db.connect() as conn:
                elections.record_poll(conn, election_code, False)
        raise


async def _refresh_election(election_code: str, refresh: bool) -> None:
    import httpx

    cache = ElectionCache()
    candidates = cache.read(election_code, "ELECTION_CANDIDATES")
    results = cache.read(election_code, "RESULTS")
    download = refresh or not candidates
    if download:
        base = f"https://opendata.valimised.ee/api/{election_code}"
        async with httpx.AsyncClient(
            timeout=30, headers={"User-Agent": "riigikogulased.zatkin.ee/1.0"}
        ) as client:
            response = await client.get(f"{base}/ELECTION_CANDIDATES.xml")
            response.raise_for_status()
            candidates = response.text
            await asyncio.sleep(1.0)
            # A candidate-only release is normal before polls close. The
            # provider lists published files and can reject a premature URL.
            directory = await client.get(f"{base}/")
            directory.raise_for_status()
            results = None
            if "RESULTS.xml" in directory.text:
                await asyncio.sleep(1.0)
                response = await client.get(f"{base}/RESULTS.xml")
                response.raise_for_status()
                results = response.text
    release = elections.read_release(election_code, candidates, results)
    with db.connect() as conn:
        changed = elections.publish(conn, release)
        if download:
            cache.archive(election_code, candidates, results)
            elections.record_poll(conn, election_code, True)
    typer.echo(
        f"{election_code}: {len(release.people)} candidates, "
        f"{len(release.results)} results, {changed} rows published."
    )


_EXPENSE_DIR = Path(__file__).resolve().parents[2] / "cache" / "kuluhuvitised"


@app.command()
def kuluhuvitised() -> None:
    """Ingest per-MP expense compensations (kuluhüvitised) from the committed CSV summaries.

    koond_YYYY.csv (limit + spent) joined with liikide_YYYY.csv (category split) per year, matched
    to members by normalized name (the CSV has no DOB). No network; no alignment refresh (additive).
    """
    with db.connect() as conn:
        _expenses(conn)


def _expenses(conn) -> None:
    name_to_id = db.member_norm_name_to_id(conn)
    total = matched = 0
    unmatched: list[str] = []
    for path in sorted(_EXPENSE_DIR.glob("koond_????.csv")):
        year = int(path.stem.split("_")[1])
        koond = (_EXPENSE_DIR / f"koond_{year}.csv").read_text(encoding="utf-8")
        liikide = (_EXPENSE_DIR / f"liikide_{year}.csv").read_text(encoding="utf-8")
        for r in parse_expense_year(koond, liikide, year):
            total += 1
            mid = name_to_id.get(r.norm_name)
            if mid is None:
                unmatched.append(f"{r.raw_name} ({year})")
                continue
            db.upsert_member_expense(
                conn,
                member_id=mid,
                year=year,
                limit_eur=r.limit_eur,
                spent_eur=r.spent_eur,
                breakdown=r.breakdown,
            )
            matched += 1

    typer.echo(f"Kuluhüvitised: {matched}/{total} rows matched to members.")
    if unmatched:
        typer.echo(f"  unmatched ({len(unmatched)}): {', '.join(unmatched)}")


@app.command()
def compact_speeches(
    batch_size: int = typer.Option(250, min=1, max=2000),
    after: int = typer.Option(0, min=0),
    limit: int = typer.Option(0, min=0, help="Max speeches to check. Zero checks all."),
) -> None:
    """Replace legacy vectors in small transactions only after an exact vector comparison."""
    updated = checked = 0
    with db.connect() as conn:
        while not limit or checked < limit:
            rows = conn.execute(
                """SELECT id,text FROM member_speeches WHERE id>%s AND search IS NOT NULL
                     ORDER BY id LIMIT %s""",
                (after, min(batch_size, limit - checked) if limit else batch_size),
            ).fetchall()
            conn.commit()
            if not rows:
                break
            with conn.cursor() as cur:
                cur.executemany(
                    """UPDATE member_speeches SET lemma_text=%(lemma)s,search=NULL
                       WHERE id=%(id)s AND text=%(text)s
                       AND search=to_tsvector('simple',%(lemma)s)""",
                    [{**r, "lemma": lemmatize(r["text"])} for r in rows],
                )
                updated += cur.rowcount
            conn.commit()
            checked += len(rows)
            after = rows[-1]["id"]
            typer.echo(f"Through ID {after}: compacted {updated}/{checked}.")
    typer.echo(f"Kept {checked - updated} changed or non-matching vectors.")


@app.command()
def status() -> None:
    """Check scraper coverage and schema version in a read-only transaction."""
    with db.connect() as conn:
        typer.echo(json.dumps(coverage.status(conn, ApiVoteCache()), default=str, sort_keys=True))


def _archive_votes(conn, cache: ApiVoteCache) -> int:
    """Fill holes in XV without overwriting already recorded votes or current names."""
    ctx = _new_context(cache)
    existing = {r["id"] for r in conn.execute("SELECT riigikogu_uuid::text id FROM votes")}
    missing = [v for v in cache.read_votings() if v.membership == 15 and v.uuid not in existing]
    if missing:
        ctx.member_id_by_uuid = {
            r["riigikogu_id"]: r["id"] for r in conn.execute("SELECT riigikogu_id,id FROM members")
        }
        write_sessions(conn, ctx)
        for vote in missing:
            write_voting(conn, vote, ctx)
    parliament.refresh_faction_history(conn)
    parliament.restore_history(conn, cache.read_service_history())
    db.refresh_alignment(conn)
    return len(missing)


@app.command()
def prepare_release() -> None:
    """Upgrade an existing installation. Run against a restored copy before the live job."""
    cache = ApiVoteCache()
    with db.connect() as conn:
        before = coverage.status(conn, cache)
        conn.commit()
        if before["schema_version"] < "0027" or before["active_members"] != 101:
            raise ValueError("Check schema and roster before the release")
        if before["term_conflicts"] or before["missing_terms"] or before["duplicate_committees"]:
            raise ValueError("Repair source conflicts before migrating")
        conn.execute("SET LOCAL lock_timeout='3s'")
        conn.execute("SET LOCAL statement_timeout='180s'")
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('riigikogu.release'))")
        ran = db.migrate_pending(conn)
        conn.commit()
        typer.echo(f"Applied migrations {ran}")
        # Keep network round trips and archive processing outside the DDL locks.
        if before["missing_archived_votes"] or "0029" in ran:
            added = _archive_votes(conn, cache)
            typer.echo(f"Recovered {added} missing votes.")
        if (
            not conn.execute(
                "SELECT 1 FROM election_releases WHERE election_code='RK_2023'"
            ).fetchone()
            or before["missing_archived_votes"]
        ):
            _replay_elections(conn, skip_stale=True)
        if before["expenses"] < 335:
            _expenses(conn)
        if db.pending_migrations(db._applied_versions(conn)):
            raise ValueError("Schema is behind the release")
        conn.commit()
        after = coverage.status(conn, cache)
        for field in ("votes", "ballots", "speeches", "expenses"):
            if after[field] < before[field]:
                raise ValueError(f"Unexpected decrease in {field}")
        if after["missing_archived_votes"] or after["missing_sessions"]:
            raise ValueError("Incomplete vote coverage")
        typer.echo(json.dumps(after, default=str, sort_keys=True))
