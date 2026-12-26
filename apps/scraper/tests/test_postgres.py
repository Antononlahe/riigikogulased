"""Integration suite. Uses only an explicitly selected, disposable *_test database."""

import os
from dataclasses import replace
from datetime import date, timedelta
from uuid import uuid4

import psycopg
import pytest
from psycopg.rows import dict_row

from parteidistsipliin_scraper import cli, db, elections, terms
from parteidistsipliin_scraper.api_cache import ApiVoteCache
from parteidistsipliin_scraper.api_models import PlenaryMember, Voting
from parteidistsipliin_scraper.election_cache import ElectionCache
from parteidistsipliin_scraper.writer import WriteContext, write_member, write_voting
from tests.test_api_cache import _raw


@pytest.fixture(scope="module")
def database():
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set TEST_DATABASE_URL to run PostgreSQL integration tests")
    with psycopg.connect(url, row_factory=dict_row) as conn:
        assert conn.info.dbname.endswith("_test")
        db.apply_migrations(conn)
        assert not db.apply_migrations(conn)
        assert conn.execute("SELECT count(*) n FROM members").fetchone()["n"] == 0
        yield conn


@pytest.fixture
def conn(database):
    with database.transaction(force_rollback=True):
        yield database


def voting(day, term, party="Eesti Reformierakonna fraktsioon", decision="POOLT"):
    raw = _raw(str(uuid4()), day + "T10:00:00")
    raw["membership"] = term
    raw["sitting"] = {"uuid": str(uuid4())}
    raw["voters"][0]["decision"]["code"] = decision
    raw["voters"][0]["faction"]["name"] = party
    return raw


def member(number, start):
    return PlenaryMember.model_validate(
        dict(
            uuid="m-1",
            fullName="A",
            plenaryMembership=dict(membershipNumber=number, startDate=start),
        )
    )


def test_alignment_uses_tallinn_date_after_utc_restore(conn):
    # The vote is on June 11 locally and June 10 in UTC. A member without
    # a faction falls back to the party register on the local voting date.
    write_voting(conn, Voting.model_validate(voting("2024-06-11", 15)), WriteContext())
    conn.execute("UPDATE votes SET voted_at='2024-06-11 00:15:00+03'")
    fallback = db.upsert_member(conn, "no-faction", "B")
    conn.execute(
        """INSERT INTO member_erakond_terms
             (term_number, member_id, party_id, started_on, ended_on)
           SELECT 15, %s, faction_id, '2024-06-11', '2024-06-12' FROM ballots""",
        [fallback],
    )
    conn.execute(
        "INSERT INTO ballots (vote_id, member_id, choice) SELECT id, %s, 'no' FROM votes",
        [fallback],
    )
    for zone in ("Europe/Tallinn", "UTC"):
        conn.execute("SELECT set_config('TimeZone', %s, true)", [zone])
        db.refresh_alignment(conn)
        result = conn.execute(
            "SELECT party_majority_choice FROM ballot_alignment WHERE member_id=%s",
            [fallback],
        ).fetchone()
        assert result == {"party_majority_choice": "yes"}


def test_late_vote_and_shared_eligibility(conn):
    ctx = WriteContext()
    later = voting("2024-06-11", 15, "Uus fraktsioon", "EI_HAALETANUD")
    earlier = voting("2024-06-01", 15)
    roll = voting("2024-06-12", 15, "Uus fraktsioon", "PUUDUB")
    agenda = voting("2024-06-13", 15, "Uus fraktsioon", "PUUDUB")
    roll["description"] = "Kohaloleku kontroll"
    agenda["description"] = "Päevakorra kinnitamine"
    absent = voting("2024-06-14", 15, "Uus fraktsioon", "PUUDUB")
    for raw in [later, earlier, roll, agenda, absent, earlier]:
        write_voting(conn, Voting.model_validate(raw), ctx)
    terms.refresh_faction_history(conn)
    assert conn.execute("SELECT count(*) n FROM ballots").fetchone()["n"] == 5
    for table in ("member_attendance", "faction_attendance"):
        totals = conn.execute(
            f"SELECT sum(present_ballots) p,sum(total_ballots) n FROM {table}"
        ).fetchone()
        assert (totals["p"], totals["n"]) == (2, 3)
    history = conn.execute(
        "SELECT started_on,ended_on FROM web_faction_terms ORDER BY started_on"
    ).fetchall()
    assert len(history) == 2 and history[0]["ended_on"] == date(2024, 6, 11)
    assert history[1]["ended_on"] is None
    with pytest.raises(ValueError, match="two terms"):
        write_voting(conn, Voting.model_validate({**earlier, "membership": 16}), ctx)


async def test_cached_missing_vote_replayed_once(conn, tmp_path):
    payload = voting("2024-01-03", 15)

    class Client:
        async def get_json(self, url, params):
            assert url == "/api/votings"
            return [{**payload["sitting"], "membership": 15, "votings": [payload]}]

    cache = ApiVoteCache(tmp_path)
    cache.append_voting(payload)
    day = date(2024, 1, 3)
    for count in (1, 0):
        assert await cli._scrape_into(Client(), conn, day, day, cache, WriteContext()) == count
    terms.mark_complete(conn, "votes", day)
    assert terms.overlap_start(conn, "votes", day + timedelta(days=8)) == date(2024, 1, 1)


def test_separate_term_stats_and_service(conn):
    ctx = WriteContext(roster_number=15)
    write_member(conn, member(15, "2023-04-01"), ctx)
    write_voting(conn, Voting.model_validate(voting("2023-04-15", 15)), ctx)
    ctx.roster_number = 16
    write_member(conn, member(16, "2027-04-02"), ctx)
    terms.finish_roster(conn, 16, [], date(2027, 5, 1))
    write_member(conn, member(16, "2027-06-02"), ctx)
    terms.refresh_faction_history(conn)
    assert conn.execute("SELECT count(*) n FROM service_periods").fetchone()["n"] == 3
    assert conn.execute("SELECT count(*) n FROM members").fetchone()["n"] == 1
    conn.execute(
        "UPDATE riigikogu_terms SET published=true,declared_on='2027-04-02' WHERE number=16"
    )
    mid = ctx.member_id_by_uuid["m-1"]
    for number in [15, 16]:
        db.upsert_speech_stats(
            conn,
            term=number,
            member_id=mid,
            speeches=number,
            questions=0,
            procedural=0,
            total=number,
            period_start=date(2027, 4, 2),
            period_end=None,
        )
        db.replace_signature_terms(conn, number, [("member", mid, "test", 1.0, 1)])
    conn.execute("SET LOCAL rk.term='16'")
    assert conn.execute("SELECT count(*) n FROM web_votes").fetchone()["n"] == 0
    assert conn.execute("SELECT counted_votes n FROM member_discipline").fetchone()["n"] == 0
    assert conn.execute("SELECT total FROM web_speech_stats").fetchone()["total"] == 16
    assert conn.execute("SELECT count(*) n FROM web_signature_terms").fetchone()["n"] == 1
    write_voting(conn, Voting.model_validate(voting("2027-06-03", 16)), ctx)
    assert conn.execute("SELECT term_number FROM web_votes").fetchone()["term_number"] == 16
    conn.execute("SET LOCAL rk.term='15'")
    assert conn.execute("SELECT total FROM web_speech_stats").fetchone()["total"] == 15
    assert conn.execute("SELECT term_number FROM web_votes").fetchone()["term_number"] == 15
    with pytest.raises(ValueError, match="conflicts"):
        cli._ingest_verbatims(conn, [{"date": "2024-04-01", "membership": 16}], no_lemma=True)


def test_search_replay_preserves_positions(conn):
    mid = db.upsert_member(conn, "abc", "MP")
    row = (
        mid,
        "k",
        None,
        None,
        date(2024, 1, 2),
        None,
        None,
        None,
        "Koolid ja koolid",
        "kool ja kool",
        15,
    )
    assert db.upsert_speeches(conn, [row]) == 1
    assert db.upsert_speeches(conn, [row]) == 0
    for legacy in (False, True):
        if legacy:
            conn.execute(
                "UPDATE member_speeches SET search=to_tsvector('simple',lemma_text),lemma_text=NULL"
            )
        assert db.upsert_speeches(conn, [(*row[:-2], None, 15)]) == 0
        assert db.upsert_speeches(conn, [(*row[:-3], "changed", None, 15)]) == 0
        assert (
            conn.execute("""SELECT count(*) n FROM web_speeches
                 WHERE search @@ phraseto_tsquery('simple','kool ja kool')""").fetchone()["n"]
            == 1
        )
        assert db._lemma_counts(conn, 15)["member"][mid]["kool"] == 2
    count = conn.execute("""SELECT count(*) n FROM pg_indexes WHERE tablename='member_speeches'
                           AND indexdef LIKE '%gin_trgm_ops%'""").fetchone()
    assert count["n"] == 1


def test_atomic_election_transition_and_late_match(conn, monkeypatch):
    cache = ElectionCache()
    c, r = [
        cache.read("RK_2023", name).replace("RK_2023", "RK_2027")
        for name in ("ELECTION_CANDIDATES", "RESULTS")
    ]
    first = elections.read_release("RK_2027", c, None)
    assert elections.publish(conn, first) == 968
    assert conn.execute("SELECT count(personal_votes) n FROM candidacies").fetchone()["n"] == 0
    with pytest.raises(ValueError, match="erase"):
        elections.publish(conn, replace(first, people=[]))
    partial = r.replace(
        ">405</confirmedPollingStationsCount>", ">1</confirmedPollingStationsCount>"
    )
    partial = partial.replace("19:09:27", "19:09:26")
    elections.publish(conn, elections.read_release("RK_2027", c, partial))
    monkeypatch.setattr(terms, "today", lambda: date(2027, 4, 2))
    with pytest.raises(ValueError, match="101 elected"):
        elections.activate(conn, "RK_2027", date(2027, 4, 1), 16, 101)
    release = elections.read_release("RK_2027", c, r)
    assert elections.publish(conn, release) == 968
    assert elections.publish(conn, release) == 0
    with pytest.raises(ValueError, match="stale"):
        elections.publish(conn, first)
    assert conn.execute("SELECT selected_term() n").fetchone()["n"] == 15
    winner = next(p for p in release.people if release.results[p.registration].elected)
    mid = db.upsert_member(conn, "new-person", "Different name")
    conn.execute("UPDATE members SET date_of_birth=%s WHERE id=%s", (winner.dob, mid))
    assert elections.publish(conn, release) == 0  # birthday alone cannot make a link
    conn.execute("INSERT INTO candidate_links VALUES ('RK_2027',%s,'new-person')", (winner.app_id,))
    elections.publish(conn, release)
    for day, n in [(date(2027, 3, 7), 101), (date(2027, 4, 3), 101), (date(2027, 4, 1), 100)]:
        with pytest.raises(ValueError):
            elections.activate(conn, "RK_2027", day, 16, n)
    elections.activate(conn, "RK_2027", date(2027, 4, 1), 16, 101)
    assert conn.execute("SELECT selected_term() n").fetchone()["n"] == 16
    assert conn.execute("SELECT count(*) n FROM web_election_results").fetchone()["n"] == 0
    conn.execute("INSERT INTO member_terms VALUES (16,%s,true,true)", (mid,))
    assert conn.execute("SELECT count(*) n FROM web_election_results").fetchone()["n"] == 1
    assert conn.execute("SELECT count(*) n FROM candidacies").fetchone()["n"] == 968
    assert conn.execute("SELECT count(*) n FROM web_members").fetchone()["n"] == 1


def test_signature_refresh_skips_unchanged_real_scores(conn):
    data = [("member", 1, "sõna", 378.1624, 1)]
    db.replace_signature_terms(conn, 15, data)

    def version():
        return conn.execute("SELECT ctid FROM signature_terms").fetchone()

    before = version()
    db.replace_signature_terms(conn, 15, data)
    assert version() == before


def test_release_specific_links_and_reviewed_names(conn):
    cache = ElectionCache()
    xml = cache.read("RK_2023", "ELECTION_CANDIDATES")
    release = elections.read_release("RK_2023", xml, None)
    links = cache.verified_members("RK_2023", release.candidate_hash)
    assert len(links) == len(set(links.values())) == 31
    assert not cache.verified_members("RK_2027", release.candidate_hash)
    assert not cache.verified_members("RK_2023", "different release")
    mid = db.upsert_member(conn, links[11105], "Stig Rästa")
    elections.publish(conn, release)
    assert (
        conn.execute("SELECT member_id FROM candidacies WHERE app_id=11105").fetchone()["member_id"]
        == mid
    )
    assert db.member_norm_name_to_id(conn)["raul-stig rästa"] == mid
    other = db.upsert_member(conn, "different-mp", "Raul-Stig Rästa")
    assert "raul-stig rästa" not in db.member_norm_name_to_id(conn)
    conn.execute("UPDATE members SET date_of_birth='1900-01-01' WHERE id=%s", (mid,))
    assert elections.publish(conn, release) == 1
    assert (
        conn.execute("SELECT member_id FROM candidacies WHERE app_id=11105").fetchone()["member_id"]
        is None
    )
    conn.execute("INSERT INTO candidate_links VALUES ('RK_2023',11105,'different-mp')")
    elections.publish(conn, release)
    assert (
        conn.execute("SELECT member_id FROM candidacies WHERE app_id=11105").fetchone()["member_id"]
        == other
    )


def test_speeches_follow_service_gaps_and_reentry(conn):
    ctx = WriteContext(roster_number=15)
    write_member(conn, member(15, "2024-06-01"), ctx)
    mid = ctx.member_id_by_uuid["m-1"]
    history = [
        {
            "term_number": 15,
            "as_of": "2024-08-01",
            "periods": {
                "m-1": [
                    ["2023-04-01", "2024-03-01"],
                    ["2024-06-01", None],
                ]
            },
        }
    ]
    for _ in range(2):
        terms.restore_history(conn, history)
    assert conn.execute("SELECT count(*) n FROM service_periods").fetchone()["n"] == 2

    def sitting(day):
        return {
            "date": day,
            "membership": 15,
            "agendaItems": [
                {
                    "events": [
                        {
                            "type": "SPEECH",
                            "text": "Speech content " * 8,
                            "speaker": "A",
                            "date": day + "T09:05:00",
                        }
                    ]
                }
            ],
        }

    dates = ["2024-02-29", "2024-03-01", "2024-05-31", "2024-06-01"]
    assert cli._ingest_verbatims(conn, list(map(sitting, dates)), no_lemma=True) == 2
    # A legacy row outside service is preserved on disk, hidden on the site.
    db.upsert_speeches(
        conn, [(mid, "old", None, None, date(2024, 4, 1), None, None, None, "Hello", "hello", 15)]
    )
    assert conn.execute("SELECT count(*) n FROM member_speeches").fetchone()["n"] == 3
    assert [
        str(r["sitting_date"])
        for r in conn.execute("SELECT sitting_date FROM web_speeches ORDER BY sitting_date")
    ] == [dates[0], dates[-1]]
    terms.finish_roster(conn, 15, [], date(2024, 9, 1))
    terms.restore_history(conn, history)
    assert conn.execute("SELECT max(ended_on) last FROM service_periods").fetchone()[
        "last"
    ] == date(2024, 9, 1)


def test_repair_skips_indexed_speeches(conn, monkeypatch):
    ctx = WriteContext(roster_number=15)
    write_member(conn, member(15, "2023-04-01"), ctx)
    sitting = {
        "date": "2023-06-10",
        "membership": 15,
        "agendaItems": [
            {
                "events": [
                    {
                        "type": "SPEECH",
                        "speaker": "A",
                        "date": "2023-06-10T09:00:00",
                        "text": "School " * 20,
                    }
                ]
            }
        ],
    }
    calls = []

    def lemma(text):
        calls.append(text)
        return "school"

    monkeypatch.setattr(cli, "lemmatize", lemma)
    assert cli._ingest_verbatims(conn, [sitting], no_lemma=False, indexed=set()) == 1
    keys = {r["speech_key"] for r in conn.execute("SELECT speech_key FROM member_speeches")}
    assert cli._ingest_verbatims(conn, [sitting], no_lemma=False, indexed=keys) == 0
    assert len(calls) == 1


def test_release_migration_batch_rolls_back_on_error(conn, tmp_path):
    (tmp_path / "9901_first.sql").write_text("CREATE TABLE release_example(n int)")
    (tmp_path / "9902_failure.sql").write_text("SELECT 1 / 0")
    with pytest.raises(psycopg.errors.DivisionByZero), conn.transaction():
        db.migrate_pending(conn, tmp_path)
    assert conn.execute("SELECT to_regclass('release_example') t").fetchone()["t"] is None
    assert "9901" not in db._applied_versions(conn)


def test_backfill_never_activates_a_historical_voter(conn):
    ctx = WriteContext(roster_number=15)
    vote = Voting.model_validate(voting("2024-01-03", 15))
    write_voting(conn, vote, ctx)
    terms.refresh_faction_history(conn)
    assert not conn.execute("SELECT active FROM members").fetchone()["active"]
    assert not conn.execute("SELECT active FROM web_members").fetchone()["active"]
    write_member(conn, member(15, "2024-01-01"), ctx)
    write_voting(conn, vote, WriteContext(roster_number=15))
    assert conn.execute("SELECT active FROM members").fetchone()["active"]
    assert conn.execute("SELECT active FROM web_members").fetchone()["active"]


def _transcript(text, *, link="202306101200"):
    return {
        "date": "2023-06-10",
        "membership": 15,
        "link": "https://stenogrammid.riigikogu.ee/" + link,
        "agendaItems": [
            {
                "events": [
                    {
                        "type": "SPEECH",
                        "speaker": "A",
                        "date": "2023-06-10T09:00:00+00:00",
                        "text": text,
                    }
                ]
            }
        ],
    }


def test_transcript_revisions_are_reversible_and_scoped(conn, monkeypatch):
    write_member(conn, member(15, "2023-04-01"), WriteContext(roster_number=15))
    old = _transcript("School " * 20)
    other = _transcript("School " * 20, link="202306101400")
    new = _transcript("University " * 20)
    calls = []

    def lemma(text):
        calls.append(text)
        return text.lower()

    monkeypatch.setattr(cli, "lemmatize", lemma)
    ingest = cli._ingest_verbatims
    assert ingest(conn, [old, other], no_lemma=False, fresh=True) == 2
    assert ingest(conn, [new], no_lemma=False, fresh=True) == 2
    assert ingest(conn, [new], no_lemma=False, fresh=True) == 0
    assert conn.execute("SELECT count(*) n FROM member_speeches").fetchone()["n"] == 3
    assert conn.execute("SELECT count(*) n FROM web_speeches").fetchone()["n"] == 2
    assert conn.execute("""SELECT count(*) n FROM attributed_speeches
        WHERE search @@ plainto_tsquery('simple','school')""").fetchone()["n"] == 1
    # A cached copy and a no-lemma maintenance pass cannot re-activate a stale revision.
    assert ingest(conn, [old], no_lemma=False) == 0
    assert ingest(conn, [old], no_lemma=True, fresh=True) == 0
    assert conn.execute("SELECT count(*) n FROM web_speeches").fetchone()["n"] == 2
    assert ingest(conn, [old], no_lemma=False, fresh=True) == 2
    assert conn.execute("""SELECT count(*) n FROM web_speeches
        WHERE search @@ plainto_tsquery('simple','school')""").fetchone()["n"] == 2
    assert len(calls) == 4


def test_incomplete_or_failed_revision_leaves_previous_speeches(conn, monkeypatch):
    write_member(conn, member(15, "2023-04-01"), WriteContext(roster_number=15))
    old = _transcript("School " * 20)
    monkeypatch.setattr(cli, "lemmatize", lambda text: "school")
    cli._ingest_verbatims(conn, [old], no_lemma=False, fresh=True)
    incomplete = _transcript("Another " * 20)
    incomplete["agendaItems"][0]["events"][0]["date"] = "2023-06-10T09:30:00+00:00"
    with pytest.raises(ValueError, match="Incomplete transcript"), conn.transaction():
        cli._ingest_verbatims(conn, [incomplete], no_lemma=False, fresh=True)

    def fail(_):
        raise RuntimeError("interrupted")

    monkeypatch.setattr(cli, "lemmatize", fail)
    with pytest.raises(RuntimeError, match="interrupted"), conn.transaction():
        cli._ingest_verbatims(conn, [_transcript("Revised " * 20)], no_lemma=False, fresh=True)
    current = conn.execute("SELECT text FROM web_speeches").fetchall()
    assert current == [{"text": ("School " * 20).strip()}]


def test_transcript_revision_after_key_prefix_and_live_sitting(conn, monkeypatch):
    write_member(conn, member(15, "2023-04-01"), WriteContext(roster_number=15))
    monkeypatch.setattr(cli, "lemmatize", lambda text: text.lower())
    monkeypatch.setattr(terms, "today", lambda: date(2023, 6, 10))
    start = "A" * 81
    ingest = cli._ingest_verbatims
    assert ingest(conn, [_transcript(start + " old")], no_lemma=False, fresh=True) == 1
    assert ingest(conn, [_transcript(start + " new")], no_lemma=False, fresh=True) == 1
    assert conn.execute("SELECT text FROM web_speeches").fetchall() == [{"text": start + " new"}]
    different = _transcript("Another " * 20)
    assert ingest(conn, [different], no_lemma=False, fresh=True) == 1
    assert conn.execute("SELECT count(*) n FROM web_speeches").fetchone()["n"] == 2
    monkeypatch.setattr(terms, "today", lambda: date(2023, 6, 11))
    assert ingest(conn, [different], no_lemma=False, fresh=True) == 1
    assert conn.execute("SELECT count(*) n FROM web_speeches").fetchone()["n"] == 1


def test_retimed_transcript_needs_matching_text(conn, monkeypatch):
    write_member(conn, member(15, "2023-04-01"), WriteContext(roster_number=15))
    old = _transcript("School " * 20)
    monkeypatch.setattr(cli, "lemmatize", lambda text: text.lower())
    cli._ingest_verbatims(conn, [old], no_lemma=False, fresh=True)
    revised = _transcript("Unrelated " * 20)
    event = revised["agendaItems"][0]["events"][0]
    event["date"] = "2023-06-10T09:00:19+00:00"
    with pytest.raises(ValueError, match="Incomplete transcript"), conn.transaction():
        cli._ingest_verbatims(conn, [revised], no_lemma=False, fresh=True)
    event["text"] = "School " * 19 + "policy."
    assert cli._ingest_verbatims(conn, [revised], no_lemma=False, fresh=True) == 2
    assert conn.execute("SELECT text FROM web_speeches").fetchall() == [{"text": event["text"]}]


def test_estonian_sitting_url_keeps_original_speech_keys(conn, monkeypatch):
    write_member(conn, member(15, "2023-04-01"), WriteContext(roster_number=15))
    old = _transcript("School " * 20)
    local = _transcript("School " * 20, link="et/202306101200")
    calls = []

    def lemma(text):
        calls.append(text)
        return text.lower()

    monkeypatch.setattr(cli, "lemmatize", lemma)
    ingest = cli._ingest_verbatims
    assert ingest(conn, [old], no_lemma=False, fresh=True) == 1
    key = conn.execute("SELECT speech_key FROM web_speeches").fetchone()["speech_key"]
    assert ingest(conn, [local], no_lemma=False, fresh=True) == 0
    assert len(calls) == 1
    assert conn.execute("SELECT speech_key FROM member_speeches").fetchall() == [
        {"speech_key": key}
    ]
    edited = _transcript("University " * 20, link="et/202306101200")
    assert ingest(conn, [edited], no_lemma=False, fresh=True) == 2
    assert conn.execute("SELECT text FROM web_speeches").fetchall() == [
        {"text": ("University " * 20).strip()}
    ]
    assert ingest(conn, [old], no_lemma=False, fresh=True) == 2
    assert conn.execute("SELECT speech_key FROM web_speeches").fetchall() == [{"speech_key": key}]


def test_fresh_replay_resolves_double_import_without_erasing_history(conn, monkeypatch):
    write_member(conn, member(15, "2023-04-01"), WriteContext(roster_number=15))
    old = _transcript("School " * 20)
    local = _transcript("School " * 20, link="et/202306101200")
    other = _transcript("School " * 20, link="202306101400")
    monkeypatch.setattr(cli, "lemmatize", lambda text: text.lower())
    ingest = cli._ingest_verbatims
    assert ingest(conn, [old, other], no_lemma=False, fresh=True) == 2
    # Simulate the former importer hashing the localized URL literally.
    conn.execute(
        """INSERT INTO member_speeches
                (member_id,speech_key,spoken_at,sitting_date,text,lemma_text,term_number,steno_link)
           SELECT member_id,repeat('a',40),spoken_at,sitting_date,text,lemma_text,term_number,%s
             FROM member_speeches WHERE steno_link=%s""",
        (local["link"], old["link"]),
    )
    assert conn.execute("SELECT count(*) n FROM web_speeches").fetchone()["n"] == 3
    assert ingest(conn, [local], no_lemma=False, fresh=True) == 1
    assert ingest(conn, [local], no_lemma=False, fresh=True) == 0
    assert conn.execute("SELECT count(*) n FROM web_speeches").fetchone()["n"] == 2
    assert conn.execute("SELECT count(*) n FROM member_speeches").fetchone()["n"] == 3
    assert conn.execute(
        "SELECT superseded FROM member_speeches WHERE speech_key=repeat('a',40)"
    ).fetchone()["superseded"]


async def test_two_urls_for_the_same_sitting_cannot_be_applied_together(monkeypatch):
    async def get_json(*args, **kwargs):
        return [
            _transcript("School " * 20),
            _transcript("University " * 20, link="et/202306101200"),
        ]

    monkeypatch.setattr(cli.ApiClient, "get_json", get_json)
    with pytest.raises(ValueError, match="duplicate transcript"):
        await cli._fetch_verbatims(date(2023, 6, 10), date(2023, 6, 10))
