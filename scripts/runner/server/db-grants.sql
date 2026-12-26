-- Local provisioning only. Run as the database owner after creating both logins.
-- These grants belong to infrastructure, not to the portable schema or CI replay.
\set ON_ERROR_STOP on
BEGIN;
GRANT CONNECT, TEMPORARY ON DATABASE :"DBNAME" TO rk_import;
GRANT CONNECT ON DATABASE :"DBNAME" TO rk_backup;
GRANT USAGE ON SCHEMA public TO rk_import, rk_backup;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO rk_import, rk_backup;
GRANT SELECT ON ALL SEQUENCES IN SCHEMA public TO rk_import, rk_backup;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO rk_import;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO rk_import, rk_backup;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON SEQUENCES TO rk_import, rk_backup;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE ON SEQUENCES TO rk_import;
GRANT INSERT, UPDATE, DELETE ON
    public.ballots, public.candidacies, public.candidate_links, public.committees,
    public.draft_outcomes, public.election_candidates, public.election_poll_status,
    public.election_releases, public.electoral_districts, public.eurovoc_descriptors,
    public.eurovoc_fields, public.eurovoc_microthesauri, public.import_progress,
    public.member_caucuses, public.member_committee_terms, public.member_district_terms,
    public.member_election_results, public.member_erakond_terms, public.member_expenses,
    public.member_faction_terms, public.member_hobbies, public.member_profiles,
    public.member_speech_stats, public.member_speeches, public.member_terms,
    public.member_universities, public.members, public.parties, public.service_periods,
    public.sessions, public.signature_terms, public.sittings, public.volume_topics, public.votes
TO rk_import;
-- The explicit activate-term command also manages term boundaries.
GRANT INSERT, UPDATE ON public.riigikogu_terms TO rk_import;
GRANT MAINTAIN ON public.ballot_alignment TO rk_import;
COMMIT;
