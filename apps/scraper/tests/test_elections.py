import re
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from parteidistsipliin_scraper.election_cache import ElectionCache
from parteidistsipliin_scraper.elections import check_update, read_release


@pytest.fixture(scope="module")
def files():
    cache = ElectionCache()
    return cache.read("RK_2023", "ELECTION_CANDIDATES"), cache.read("RK_2023", "RESULTS")


def test_directory_can_precede_results(files):
    candidates, results = files
    no_id = re.sub("<candidateId>.*?</candidateId>", "", candidates, count=1)
    directory = read_release("RK_2023", no_id, None)
    assert len(directory.people) == 968 and directory.people[0].app_id is None
    assert directory.votes is None and not directory.results
    release = read_release("RK_2023", no_id, results)
    assert release.complete and release.votes == 610299
    assert len(release.results) == 968 and sum(r.elected for r in release.results.values()) == 101
    assert sum(r.personal_votes for r in release.results.values() if not r.party_code) == 5888


def test_incomplete_count_and_correction(files):
    candidates, results = files
    early = results.replace(
        ">405</confirmedPollingStationsCount>", ">7</confirmedPollingStationsCount>"
    )
    partial = read_release("RK_2023", candidates, early)
    assert partial.confirmed == 7 and not partial.complete
    current = read_release("RK_2023", candidates, results)
    old = dict(
        candidates_at=current.generated,
        results_at=current.results_at,
        candidates_hash=current.candidate_hash,
        results_hash=current.result_hash,
        confirmed_stations=405,
        total_stations=405,
        evotes_counted=True,
    )
    check_update(old, current)
    check_update(
        old,
        replace(
            current, results_at=current.results_at + timedelta(minutes=1), result_hash="corrected"
        ),
    )
    for bad in (
        partial,
        replace(current, result_hash="different"),
        replace(current, results_at=None),
        replace(current, generated=datetime(2000, 1, 1, tzinfo=UTC)),
    ):
        with pytest.raises(ValueError):
            check_update(old, bad)


def test_wrong_feed_duplicate_and_inconsistent_totals(files):
    c, r = files
    pairs = [
        (c.replace("RK_2023", "RK_2027"), r),
        (c, r.replace("RESULTS", "ELECTION_CANDIDATES", 1)),
        (c, r.replace(">0000<", ">0999<", 1)),
        (c, r.replace(">610299<", ">610298<", 1)),
        (c, re.sub(r"<votes>\d+</votes>", "<votes>-1</votes>", r)),
        (re.sub(r"<candidateId>\d+</candidateId>", "<candidateId>1</candidateId>", c, count=2), r),
    ]
    for candidates, results in pairs:
        with pytest.raises(ValueError):
            read_release("RK_2023", candidates, results)


def test_snapshot_is_content_addressed_and_checked(tmp_path, files):
    c, r = files
    cache = ElectionCache(tmp_path)
    for result in [None, r, r]:
        cache.archive("RK_2023", c, result)
        assert cache.read("RK_2023", "ELECTION_CANDIDATES") == c
        assert cache.read("RK_2023", "RESULTS") == result
    paths = list(tmp_path.rglob("*.gz"))
    assert len(paths) == 2
    paths[0].write_bytes(paths[1].read_bytes())
    with pytest.raises(ValueError, match="digest"):
        for name in ("ELECTION_CANDIDATES", "RESULTS"):
            cache.read("RK_2023", name)
