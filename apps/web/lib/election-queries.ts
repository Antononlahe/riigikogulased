import { pool, electionRows } from "./db";

// Per-MP election result (member_election_results). Source: RIA open data. Null if the member
// has no recorded result (e.g. former MPs predating the ingested election, or a substitute).
export type MemberElection = {
  electionCode: string;
  partyCode: string | null;
  listName: string | null;
  districtNumber: number | null;
  personalVotes: number;
  elected: boolean;
  mandateType: "PERSONAL" | "DISTRICT" | "COMPENSATION" | null;
};

// RIA party codes -> the site's short names (RE/EKRE/KE/E200/SDE/I).
const RIA_TO_SHORT: Record<string, string> = {
  REF: "RE", EKRE: "EKRE", KESK: "KE", EE200: "E200", SDE: "SDE", IE: "I",
};

export type NonSittingCandidate = {
  fullName: string;
  partyShortName: string | null;
  districtNumber: number | null;
  personalVotes: number;
  mandateType: "PERSONAL" | "DISTRICT" | "COMPENSATION" | null;
};

/** Unknown service includes pending links. Never infer a declined seat. */
export async function getElectedNonSitting(): Promise<NonSittingCandidate[]> {
  const { rows } = await pool.query(
    `SELECT forename, surname, party_code AS "partyCode", party_name AS "partyName",
            district_number AS "districtNumber", personal_votes AS "personalVotes",
            mandate_type AS "mandateType"
       FROM candidacies c JOIN web_term t USING(election_code)
      WHERE elected AND NOT EXISTS (
        SELECT FROM member_terms mt WHERE mt.term_number=t.number
          AND mt.member_id=c.member_id AND mt.confirmed)
      ORDER BY personal_votes DESC`,
  );
  return rows.map((r) => ({
    fullName: `${r.forename} ${r.surname}`
      .toLocaleLowerCase("et")
      .replace(/(^|[\s-])([\p{L}])/gu, (_m, sep, ch) => sep + ch.toLocaleUpperCase("et")),
    partyShortName: r.partyCode ? (RIA_TO_SHORT[r.partyCode] ?? r.partyName ?? r.partyCode) : null,
    districtNumber: r.districtNumber,
    personalVotes: r.personalVotes,
    mandateType: r.mandateType,
  }));
}

export async function getMemberElection(memberId: number): Promise<MemberElection | null> {
  const { rows } = await pool.query(
    `SELECT r.election_code AS "electionCode", r.party_code AS "partyCode",
            c.party_name AS "listName", r.district_number AS "districtNumber",
            r.personal_votes AS "personalVotes", r.elected, r.mandate_type AS "mandateType"
       FROM web_election_results r LEFT JOIN candidacies c USING(election_code, member_id)
      WHERE r.member_id = $1`,
    [memberId],
  );
  return (rows[0] as MemberElection | undefined) ?? null;
}

export type Candidate = {
  registration: number;
  name: string;
  district: number;
  districtName: string;
  list: string | null;
  votes: number | null;
  elected: boolean | null;
  mandate: string | null;
  previousList: string | null;
  record: {
    slug: string;
    counted: number;
    aligned: number;
    present: number | null;
    ballots: number | null;
    speeches: number | null;
    faction: string | null;
  } | null;
  servingSlug: string | null;
};

export type FirstHundred = {
  term_number: number;
  declared_on: string;
  vote_count: number;
  ballot_count: number;
  present_count: number;
  scored: number;
  aligned: number;
  speech_count: number;
};

type Snapshot = {
  published: boolean;
  declaredOn: string | null;
  candidatesAt: string | null;
  resultsAt: string | null;
  stale: boolean;
  confirmed: number | null;
  stations: number | null;
  electronic: boolean | null;
  total: number | null;
  candidates: Candidate[];
  comparison: FirstHundred[] | null;
};

// A single read snapshot prevents mixing release metadata with a later count.
// The comparison record always refers to XV, irrespective of the selected term.
export async function getElection(year: 2023 | 2027): Promise<Snapshot> {
  const [snapshot] = await electionRows(year, `
    WITH previous AS (
      SELECT m.id, json_build_object(
        'slug',m.slug, 'counted',md.counted_votes, 'aligned',md.aligned_votes,
        'present',ma.present_ballots, 'ballots',ma.total_ballots, 'speeches',s.total,
        'faction',CASE WHEN p.in_faction THEN p.party_short_name END
      ) AS record
      FROM web_members m JOIN member_discipline md ON md.member_id=m.id
      LEFT JOIN member_attendance ma ON ma.member_id=m.id
      LEFT JOIN web_speech_stats s ON s.member_id=m.id
      LEFT JOIN member_current_party p ON p.member_id=m.id
      WHERE m.confirmed
    )
    SELECT t.published,t.declared_on::text AS "declaredOn",
      r.candidates_at AS "candidatesAt", r.results_at AS "resultsAt",
      (NOT t.published AND (ps.succeeded IS FALSE OR
        coalesce(ps.attempted_at,r.checked_at) < now() - CASE
           WHEN now() BETWEEN timestamptz '2027-03-07 17:00+00' AND timestamptz '2027-03-09 00:00+00'
             THEN interval '30 minutes' ELSE interval '30 hours' END)) AS stale,
      r.confirmed_stations AS confirmed,r.total_stations AS stations,
      r.evotes_counted AS electronic, r.total_votes AS total,
      coalesce((
        SELECT json_agg(json_build_object(
          'registration',c.registration,'name',concat_ws(' ',c.forename,c.surname),
          'district',c.district_number,'districtName',c.district_name,
          'list',CASE WHEN c.party_code IS NOT NULL THEN c.party_name END,
          'votes',c.personal_votes,'elected',c.elected,'mandate',c.mandate_type,
          'previousList',CASE WHEN t.number=16 AND old.party_code IS DISTINCT FROM c.party_code
                              THEN old.party_name END,
          'record',CASE WHEN t.number=16 THEN prev.record END,
          'servingSlug',CASE WHEN t.published AND mt.confirmed THEN m.slug END
        ) ORDER BY c.personal_votes DESC NULLS LAST, c.surname,c.forename,c.registration)
        FROM candidacies c
        LEFT JOIN previous prev ON prev.id=c.member_id
        LEFT JOIN members m ON m.id=c.member_id
        LEFT JOIN member_terms mt ON mt.member_id=m.id AND mt.term_number=t.number
        LEFT JOIN candidacies old ON old.election_code='RK_2023' AND old.member_id=m.id
        WHERE c.election_code=t.election_code
      ),'[]') AS candidates,
      CASE WHEN t.number=16 AND t.published THEN (
        SELECT json_agg(h ORDER BY term_number) FROM hundred_day_counts h
          JOIN hundred_day_review USING(term_number,vote_count,ballot_count,speech_count)
          WHERE term_number IN (15,16) HAVING count(*)=2
      ) END AS comparison
    FROM riigikogu_terms t LEFT JOIN election_releases r USING(election_code)
      LEFT JOIN election_poll_status ps USING(election_code)
    WHERE t.election_code=$1`);
  return snapshot as Snapshot;
}
