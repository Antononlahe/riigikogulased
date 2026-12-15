-- Only the last accepted snapshot is live. Raw XML versions are archived off DB.
CREATE TABLE election_releases (
 election_code text PRIMARY KEY REFERENCES riigikogu_terms(election_code),
 candidates_at timestamptz NOT NULL, results_at timestamptz,
 candidates_hash text NOT NULL, results_hash text,
 confirmed_stations integer, total_stations integer, evotes_counted boolean,
 total_votes integer, checked_at timestamptz NOT NULL DEFAULT now(),
 CHECK (confirmed_stations BETWEEN 0 AND total_stations)
);
CREATE TABLE candidacies (
 election_code text REFERENCES election_releases,
 registration integer NOT NULL,
 app_id integer, district_number integer NOT NULL, district_name text NOT NULL,
 forename text NOT NULL, surname text NOT NULL, party_code text, party_name text,
 member_id integer REFERENCES members,
 personal_votes integer CHECK(personal_votes>=0), elected boolean, mandate_type text,
 quota numeric, PRIMARY KEY(election_code,registration), UNIQUE(election_code,app_id),
 UNIQUE(election_code,member_id)
);
-- Reviewed aliases use the parliamentary UUID, never a birthday-only match.
CREATE TABLE candidate_links (
 election_code text REFERENCES riigikogu_terms(election_code),
 app_id integer, riigikogu_id text REFERENCES members(riigikogu_id),
 PRIMARY KEY(election_code,app_id), UNIQUE(election_code,riigikogu_id)
);

-- Compatibility path until an older election has been replayed once. Only people
-- confirmed as having served in this term get an election panel on MP pages.
CREATE OR REPLACE VIEW web_election_results AS
 SELECT er.* FROM member_election_results er JOIN web_term t USING(election_code)
 WHERE NOT EXISTS (SELECT FROM election_releases l WHERE l.election_code=er.election_code)
 UNION ALL
 SELECT c.member_id,c.election_code,c.party_code,c.district_number,c.personal_votes,
        c.quota::numeric(8,4),c.mandate_type,c.elected
 FROM candidacies c JOIN web_term t USING(election_code)
 JOIN web_members m ON m.id=c.member_id AND m.confirmed
 WHERE c.elected IS NOT NULL;

-- A poll that fails validation leaves the current release intact. Keep health
-- separate so even a failed first request can be reported.
CREATE TABLE election_poll_status (
 election_code text PRIMARY KEY REFERENCES riigikogu_terms(election_code),
 attempted_at timestamptz NOT NULL DEFAULT now(), succeeded boolean NOT NULL
);
-- Publication of the comparison requires an independently checked baseline
-- for BOTH terms. Late arrivals invalidate the sign-off automatically.
CREATE TABLE hundred_day_review (
 term_number integer PRIMARY KEY REFERENCES riigikogu_terms(number),
 vote_count integer NOT NULL CHECK(vote_count>0),
 ballot_count integer NOT NULL CHECK(ballot_count>0),
 speech_count integer NOT NULL CHECK(speech_count>0),
 reviewed_at timestamptz NOT NULL DEFAULT now()
);
