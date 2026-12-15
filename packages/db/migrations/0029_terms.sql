-- A single person UUID can serve in multiple parliaments. All end dates are exclusive.
ALTER TABLE riigikogu_terms ADD COLUMN election_code text UNIQUE,
    ADD COLUMN declared_on date, ADD COLUMN published boolean NOT NULL DEFAULT false;
UPDATE riigikogu_terms SET election_code='RK_2023', declared_on='2023-04-01', published=true
 WHERE number=15;
INSERT INTO riigikogu_terms(number, election_code) VALUES (16, 'RK_2027')
 ON CONFLICT (number) DO UPDATE SET election_code=excluded.election_code;

CREATE TABLE member_terms (
    term_number integer REFERENCES riigikogu_terms(number),
    member_id integer REFERENCES members(id),
    active boolean NOT NULL DEFAULT false,
    confirmed boolean NOT NULL DEFAULT false,
    mandate_started_on date, board_role text, seniority_days integer,
    PRIMARY KEY (term_number, member_id)
);
INSERT INTO member_terms
SELECT 15,id,active,active OR mandate_started_on IS NOT NULL,
       mandate_started_on,board_role,parliament_seniority_days FROM members;

CREATE TABLE service_periods (
    term_number integer, member_id integer, started_on date, ended_on date,
    PRIMARY KEY (term_number, member_id, started_on),
    FOREIGN KEY (term_number, member_id) REFERENCES member_terms,
    CHECK (ended_on IS NULL OR ended_on >= started_on)
);
CREATE UNIQUE INDEX service_open ON service_periods(term_number,member_id) WHERE ended_on IS NULL;
INSERT INTO service_periods(term_number,member_id,started_on)
SELECT term_number,member_id,mandate_started_on FROM member_terms
WHERE active AND mandate_started_on IS NOT NULL;

ALTER TABLE member_speech_stats ADD COLUMN term_number integer NOT NULL DEFAULT 15
    REFERENCES riigikogu_terms(number), DROP CONSTRAINT member_speech_stats_pkey,
    ADD PRIMARY KEY(term_number, member_id);
ALTER TABLE signature_terms ADD COLUMN term_number integer NOT NULL DEFAULT 15
    REFERENCES riigikogu_terms(number), DROP CONSTRAINT signature_terms_pkey,
    ADD PRIMARY KEY(term_number, scope_kind, scope_id, lemma);
ALTER TABLE member_speeches ADD COLUMN term_number integer NOT NULL DEFAULT 15
    REFERENCES riigikogu_terms(number);
ALTER TABLE member_erakond_terms ADD COLUMN term_number integer NOT NULL DEFAULT 15
    REFERENCES riigikogu_terms(number);
ALTER TABLE member_faction_terms ADD COLUMN term_number integer NOT NULL DEFAULT 15
    REFERENCES riigikogu_terms(number);
ALTER TABLE member_caucuses ADD COLUMN term_number integer NOT NULL DEFAULT 15
    REFERENCES riigikogu_terms(number), DROP CONSTRAINT member_caucuses_pkey,
    ADD PRIMARY KEY(term_number,member_id,kind,name);

ALTER TABLE member_committee_terms ADD COLUMN term_number integer NOT NULL DEFAULT 15
    REFERENCES riigikogu_terms(number);
-- Preserve unknown start dates without adding a fresh copy at every refresh.
CREATE UNIQUE INDEX committee_unknown_start ON member_committee_terms(term_number,member_id,committee_id)
    WHERE started_on IS NULL;

DO $check$
BEGIN
 IF EXISTS (
    SELECT FROM votes v LEFT JOIN sittings s ON s.id=v.sitting_id
    LEFT JOIN sessions se ON se.id=s.session_id
    WHERE s.term_id IS NULL OR (se.id IS NOT NULL AND se.term_id<>s.term_id)
 ) THEN
    RAISE EXCEPTION 'Missing or conflicting vote terms. Reconcile sittings before migration.';
 END IF;
END
$check$;

-- Store the authoritative observation on each ballot. A late import cannot change
-- the scoring party of an already stored ballot, even after a switch or re-entry.
ALTER TABLE ballots ADD COLUMN faction_id integer REFERENCES parties(id);
UPDATE ballots b SET faction_id=f.party_id
FROM votes v JOIN member_faction_terms f
 ON f.started_on <= v.voted_at::date AND (f.ended_on IS NULL OR f.ended_on>v.voted_at::date)
WHERE b.vote_id=v.id AND b.member_id=f.member_id AND f.party_id IS NOT NULL;

CREATE VIEW term_votes AS
 SELECT v.*, t.number AS term_number FROM votes v
 JOIN sittings s ON s.id=v.sitting_id JOIN riigikogu_terms t ON t.id=s.term_id;

-- Keep the alignment cache global. Only the read views below depend on a request's term.
CREATE OR REPLACE VIEW member_vote_alignment AS
WITH party_line AS (
 SELECT vote_id, faction_id AS party_id,
        count(*) FILTER (WHERE choice='yes') yes_n,
        count(*) FILTER (WHERE choice='no') no_n,
        count(*) FILTER (WHERE choice='abstain') abstain_n,
        count(*) FILTER (WHERE choice IN ('yes','no','abstain')) registered_n
 FROM ballots WHERE faction_id IS NOT NULL GROUP BY vote_id, faction_id
), scoring AS (
 SELECT b.vote_id,b.member_id,b.choice,b.faction_id IS NOT NULL AS in_faction,
        v.vote_type_slug IN (SELECT slug FROM procedural_vote_types) AS is_procedural,
        coalesce(b.faction_id, (
          SELECT e.party_id FROM member_erakond_terms e
          WHERE e.member_id=b.member_id AND e.term_number=v.term_number
            AND e.party_id IS NOT NULL AND (e.started_on IS NULL OR e.started_on<=v.voted_at::date)
            AND (e.ended_on IS NULL OR e.ended_on>v.voted_at::date)
          ORDER BY e.started_on DESC NULLS LAST,e.id DESC LIMIT 1
        )) AS scoring_party_id
 FROM ballots b JOIN term_votes v ON v.id=b.vote_id
)
SELECT
  s.vote_id, s.member_id, s.scoring_party_id AS party_id, s.choice AS member_choice,
  s.is_procedural,
  CASE
    WHEN (pl.yes_n     - CASE WHEN s.in_faction AND s.choice = 'yes'     THEN 1 ELSE 0 END) * 2
       > (pl.registered_n - CASE WHEN s.in_faction AND s.choice IN ('yes','no','abstain') THEN 1 ELSE 0 END)
      THEN 'yes'
    WHEN (pl.no_n      - CASE WHEN s.in_faction AND s.choice = 'no'      THEN 1 ELSE 0 END) * 2
       > (pl.registered_n - CASE WHEN s.in_faction AND s.choice IN ('yes','no','abstain') THEN 1 ELSE 0 END)
      THEN 'no'
    WHEN (pl.abstain_n - CASE WHEN s.in_faction AND s.choice = 'abstain' THEN 1 ELSE 0 END) * 2
       > (pl.registered_n - CASE WHEN s.in_faction AND s.choice IN ('yes','no','abstain') THEN 1 ELSE 0 END)
      THEN 'abstain'
    ELSE NULL
  END AS party_majority_choice
FROM scoring s
JOIN party_line pl ON pl.vote_id = s.vote_id AND pl.party_id = s.scoring_party_id
WHERE s.scoring_party_id IS NOT NULL;

UPDATE member_terms mt SET confirmed=true
 WHERE NOT confirmed AND EXISTS (
   SELECT FROM ballots b JOIN term_votes v ON v.id=b.vote_id
   WHERE b.member_id=mt.member_id AND v.term_number=mt.term_number AND b.choice<>'absent'
 );
REFRESH MATERIALIZED VIEW ballot_alignment;

-- Each web connection has a fixed rk.term startup setting. No session SET/RESET
-- on a pooled connection, and no retroactive reclassification of old votes.
CREATE FUNCTION selected_term() RETURNS integer LANGUAGE sql STABLE AS $$
 SELECT COALESCE(NULLIF(current_setting('rk.term',true),'')::int,
                 (SELECT max(number) FROM riigikogu_terms WHERE published))
$$;
CREATE VIEW web_term AS SELECT * FROM riigikogu_terms WHERE number=selected_term() AND published;
CREATE VIEW web_members AS
 SELECT m.id,m.full_name,m.slug,m.riigikogu_id,m.date_of_birth,m.gender,m.email,m.phone,
        m.photo_thumb_path,m.photo_url,mt.active,mt.confirmed,mt.board_role,
        mt.seniority_days AS parliament_seniority_days,mt.mandate_started_on,
        coalesce(t.ended_on-1,current_date) AS as_of
 FROM members m JOIN member_terms mt ON mt.member_id=m.id
 JOIN web_term t ON t.number=mt.term_number WHERE mt.confirmed;
CREATE VIEW web_votes AS SELECT * FROM term_votes WHERE term_number=selected_term();
CREATE VIEW web_ballot_alignment AS
 SELECT a.* FROM ballot_alignment a JOIN web_votes v ON v.id=a.vote_id;
CREATE VIEW web_faction_terms AS
 SELECT * FROM member_faction_terms WHERE term_number=selected_term();
CREATE VIEW web_election_results AS
 SELECT er.* FROM member_election_results er JOIN web_term t USING(election_code);
CREATE VIEW web_speech_stats AS
 SELECT * FROM member_speech_stats WHERE term_number=selected_term();
CREATE VIEW web_signature_terms AS
 SELECT * FROM signature_terms WHERE term_number=selected_term();
CREATE VIEW web_caucuses AS
 SELECT * FROM member_caucuses WHERE term_number=selected_term();
-- Annual summaries cannot be split reliably in the transition year.
CREATE VIEW web_expenses AS
 SELECT e.* FROM member_expenses e CROSS JOIN web_term t
 WHERE e.year>=extract(year FROM t.declared_on)
   AND (t.ended_on IS NULL OR e.year<extract(year FROM t.ended_on))
   AND e.year<>2027;

CREATE OR REPLACE VIEW member_current_party AS
 SELECT m.id AS member_id, p.id AS party_id, p.short_name AS party_short_name,
        p.name AS party_name, f.party_id IS NOT NULL AS in_faction
 FROM web_members m
 LEFT JOIN LATERAL (
     SELECT party_id FROM web_faction_terms
     WHERE member_id=m.id AND started_on<=m.as_of AND (ended_on IS NULL OR ended_on>m.as_of)
     ORDER BY started_on DESC,id DESC LIMIT 1
 ) f ON true
 LEFT JOIN LATERAL (
     SELECT party_id FROM member_erakond_terms
     WHERE member_id=m.id AND term_number=selected_term()
       AND (started_on IS NULL OR started_on<=m.as_of) AND (ended_on IS NULL OR ended_on>m.as_of)
     ORDER BY started_on DESC NULLS LAST,id DESC LIMIT 1
 ) e ON true
 LEFT JOIN parties p ON p.id=coalesce(f.party_id,e.party_id);

-- Both attendance surfaces count only non-procedural ballots, including neutral as present.
CREATE VIEW eligible_ballots AS
 SELECT b.* FROM ballots b JOIN web_votes v ON v.id=b.vote_id
 WHERE v.vote_type_slug NOT IN (SELECT slug FROM procedural_vote_types);
CREATE OR REPLACE VIEW member_attendance AS
 SELECT member_id, count(*) FILTER(WHERE choice<>'absent') AS present_ballots,
        count(*) AS total_ballots FROM eligible_ballots GROUP BY member_id;
CREATE OR REPLACE VIEW faction_attendance AS
 SELECT faction_id AS party_id, count(*) FILTER(WHERE choice<>'absent') AS present_ballots,
        count(*) AS total_ballots FROM eligible_ballots WHERE faction_id IS NOT NULL GROUP BY faction_id;

CREATE VIEW scored_ballots AS
 SELECT * FROM web_ballot_alignment
 WHERE party_majority_choice IS NOT NULL AND member_choice IN ('yes','no','abstain')
 AND NOT is_procedural;
CREATE OR REPLACE VIEW member_discipline AS
 SELECT m.id member_id,m.full_name,m.slug,count(b.vote_id) counted_votes,
        count(*) FILTER (WHERE member_choice=party_majority_choice) aligned_votes,
        count(*) FILTER (WHERE member_choice<>party_majority_choice) defections
 FROM web_members m LEFT JOIN scored_ballots b ON m.id=b.member_id
 GROUP BY m.id,m.full_name,m.slug;
CREATE OR REPLACE VIEW faction_discipline AS
 SELECT party_id,count(*) counted_votes,
        count(*) FILTER (WHERE member_choice=party_majority_choice) aligned_votes,
        count(*) FILTER (WHERE member_choice<>party_majority_choice) defections
 FROM scored_ballots GROUP BY party_id;

CREATE VIEW web_decisiveness AS
 SELECT d.* FROM vote_decisiveness d JOIN web_votes v ON v.id=d.vote_id;

CREATE TABLE import_progress (
 source text PRIMARY KEY, through_date date NOT NULL, updated_at timestamptz NOT NULL DEFAULT now()
);

-- XV is only the backfill value for pre-migration facts. New writers must
-- always provide evidence for their term.
ALTER TABLE member_speeches ALTER COLUMN term_number DROP DEFAULT;
ALTER TABLE member_speech_stats ALTER COLUMN term_number DROP DEFAULT;
ALTER TABLE member_erakond_terms ALTER COLUMN term_number DROP DEFAULT;
ALTER TABLE member_faction_terms ALTER COLUMN term_number DROP DEFAULT;
ALTER TABLE member_committee_terms ALTER COLUMN term_number DROP DEFAULT;
ALTER TABLE member_caucuses ALTER COLUMN term_number DROP DEFAULT;
ALTER TABLE signature_terms ALTER COLUMN term_number DROP DEFAULT;
