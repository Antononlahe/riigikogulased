-- Run with psql -X -v ON_ERROR_STOP=1 against the target database.
-- A successful exit confirms the required schema is readable by THIS role.
-- No data is exported. A failure means hold the release for review.
\set ON_ERROR_STOP on
BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL statement_timeout = '10s';
SET LOCAL lock_timeout = '2s';
SET LOCAL search_path = pg_catalog, public;
SET LOCAL timezone = 'Europe/Tallinn';
SET LOCAL rk.term = '15';

DO $check$
BEGIN
IF (SELECT count(*) FROM public.schema_migrations
    WHERE version IN ('0028', '0029', '0030', '0031', '0032')) <> 5 THEN
    RAISE EXCEPTION 'HOLD - migrations 0028 through 0032 are not all recorded.';
END IF;

IF EXISTS (
WITH required(name) AS (
    SELECT unnest(ARRAY[
      'web_term', 'web_votes', 'web_members', 'web_ballot_alignment',
      'web_caucuses', 'web_decisiveness', 'web_election_results', 'web_expenses',
      'web_faction_terms', 'web_signature_terms', 'web_speech_stats', 'web_speeches',
      'attributed_speeches', 'searchable_speeches', 'term_votes', 'member_terms', 'riigikogu_terms', 'member_current_party',
      'member_attendance', 'faction_attendance', 'member_discipline', 'faction_discipline',
      'candidacies', 'election_poll_status', 'election_releases',
      'hundred_day_counts', 'hundred_day_review'
    ])
)
    SELECT FROM required
    WHERE has_table_privilege(to_regclass('public.' || name), 'SELECT') IS NOT TRUE
) THEN
    RAISE EXCEPTION 'HOLD - required relations are missing or unreadable.';
END IF;

IF NOT (
    EXISTS (SELECT FROM public.web_term WHERE number = 15 AND published)
    AND (SELECT count(*) FROM public.web_members WHERE active) = 101
    AND (SELECT count(*) FROM public.members WHERE active) = 101
    AND NOT EXISTS (
        SELECT FROM public.members m
        FULL JOIN (
            SELECT mt.member_id FROM public.member_terms mt
            JOIN public.riigikogu_terms t ON t.number=mt.term_number
            WHERE t.published AND t.ended_on IS NULL AND mt.active
        ) current_roster ON current_roster.member_id=m.id
        WHERE m.active IS DISTINCT FROM (current_roster.member_id IS NOT NULL)
    )
    AND EXISTS (SELECT FROM public.web_votes)
    AND EXISTS (SELECT FROM public.web_speeches WHERE search IS NOT NULL)
    AND (SELECT count(*) = 968 AND count(personal_votes) = 968 AND sum(personal_votes) = 610299
         AND count(*) FILTER (WHERE elected) = 101
         FROM public.candidacies WHERE election_code = 'RK_2023')
) THEN
    RAISE EXCEPTION 'HOLD - schema exists but the XV baseline or 2023 election import is incomplete.';
END IF;
END;
$check$;
ROLLBACK;
\echo PASS - release schema and XV baseline checks succeeded for this role.
