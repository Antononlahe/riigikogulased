import json
from datetime import date

import pytest

from parteidistsipliin_scraper.api_cache import ApiVoteCache
from parteidistsipliin_scraper.api_models import PlenaryMember, Session, Voting
from parteidistsipliin_scraper.terms import roster_term, term_for_day, vote_session
from tests.test_api_cache import _raw


def test_legacy_and_monthly_roundtrip(tmp_path):
    a = _raw("u-1", "2025-01-30T12:00:00")
    b = _raw("u-2", "2025-02-01T10:00:00")
    c = _raw("u-3", "2025-02-02T10:00:00")
    (tmp_path / "votings.jsonl").write_text(json.dumps(a) + "\n")
    cache = ApiVoteCache(tmp_path)
    cache.append_many([a, c])
    cache.append_many([b, c])
    assert [v.uuid for v in ApiVoteCache(tmp_path).read_votings()] == ["u-1", "u-2", "u-3"]
    assert [p.name for p in (tmp_path / "votings").iterdir()] == ["2025-02.jsonl.gz"]


def test_legacy_votes_require_evidence():
    v = Voting.model_validate(dict(_raw("u-1", "2027-04-15T12:00:00"), sitting={"uuid": "s"}))
    session = Session.model_validate(
        {
            "number": 1,
            "membership": 16,
            "type": {"code": "KORRALINE", "value": "Korraline"},
            "startDate": "2027-04-15",
            "endDate": "2027-06-15",
        }
    )
    assert vote_session(v, [session]) == (16, session)
    with pytest.raises(ValueError, match="cannot determine"):
        vote_session(v, [])
    with pytest.raises(ValueError, match="conflicts"):
        vote_session(v.model_copy(update={"membership": 15}), [session])
    assert vote_session(v.model_copy(update={"membership": 16}), []) == (16, None)


def test_roster_snapshots_keep_history(tmp_path):
    cache = ApiVoteCache(tmp_path)
    old = {"fullName": "MP", "uuid": "a", "plenaryMembership": {"membershipNumber": 15}}
    new = {**old, "plenaryMembership": {"membershipNumber": 16}}
    cache.write_members([old])
    for day in (4, 5):
        cache.archive_roster([new], 16, date(2027, 4, 3), date(2027, 4, day))
    assert roster_term(cache.read_members()) == 16
    assert roster_term(cache.read_members(legacy=True)) == 15
    assert len(list(cache.roster_snapshots())) == 1
    with pytest.raises(ValueError):
        roster_term([PlenaryMember.model_validate(m) for m in [new, old]])


def test_declaration_boundary_not_first_sitting():
    end = date(2027, 4, 3)
    terms = [
        dict(number=15, declared_on=date(2023, 4, 1), ended_on=end),
        dict(number=16, declared_on=end, ended_on=None),
    ]
    assert term_for_day(terms, date(2027, 3, 7)) == 15
    assert term_for_day(terms, end) == 16
    with pytest.raises(ValueError):
        term_for_day(terms[:1], end)


def test_public_months_keep_replay_fields_and_omit_account_data(tmp_path):
    raw = _raw("event", "2026-01-03T14:00:00")
    raw["membership"] = 15
    raw["voters"][0]["upn"] = "unused-account"
    raw["voters"][0]["_links"] = {"unused": "resource"}
    cache = ApiVoteCache(tmp_path)
    cache.append_voting(raw)
    saved = ApiVoteCache(tmp_path).get_voting("event")
    assert Voting.model_validate(saved) == Voting.model_validate(raw)
    assert "upn" not in saved["voters"][0]
    assert "_links" not in saved["voters"][0]


def test_mixed_archive_cannot_silently_hide_a_conflict(tmp_path):
    raw = _raw("event", "2026-01-03T14:00:00")
    ApiVoteCache(tmp_path).append_voting(raw)
    (tmp_path / "votings.jsonl").write_text(json.dumps({**raw, "membership": 16}) + "\n")
    with pytest.raises(ValueError, match="Conflicting archived votes"):
        ApiVoteCache(tmp_path).read_votings()


def test_public_roster_preserves_biographies_and_private_snapshot_wins(tmp_path):
    from parteidistsipliin_scraper.archive import save_gzip

    cache = ApiVoteCache(tmp_path)
    base = {"fullName": "MP", "uuid": "a", "plenaryMembership": {"membershipNumber": 15}}
    cache.write_members([{**base, "gender": "F"}])
    day = date(2026, 12, 15)
    declaration = date(2023, 4, 1)
    public = tmp_path / "public-rosters" / "15" / f"{day}.json.gz"
    save_gzip(
        public,
        json.dumps(
            {"declared_on": str(declaration), "members": [{**base, "fullName": "Public name"}]}
        ).encode(),
    )
    assert cache.read_members()[0].gender == "F"
    assert cache.read_members()[0].fullName == "Public name"
    cache.archive_roster([{**base, "fullName": "New name"}], 15, declaration, day)
    assert cache.read_members()[0].fullName == "New name"
    assert len(list(cache.roster_snapshots())) == 1
