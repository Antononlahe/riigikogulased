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
