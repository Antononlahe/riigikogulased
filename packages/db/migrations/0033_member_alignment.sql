-- The unique index on (vote_id, member_id) serves individual votes.
-- Member profiles read all of one member's votes across the term.
CREATE INDEX ballot_alignment_member_idx ON ballot_alignment (member_id);
