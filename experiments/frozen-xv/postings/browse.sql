WITH picked AS MATERIALIZED (
  SELECT b.id, row_number() OVER (ORDER BY __ORDER__) AS n
  FROM pilot.browse b
  WHERE member_id=$1 AND (SELECT selected_term())=15
    AND ($2::int IS NULL OR extract(year FROM spoken_at)=$2)
    AND ($3::text IS NULL OR sitting_type=$3)
  ORDER BY n LIMIT 30 OFFSET $4
)
SELECT s.speech_key AS "speechKey", s.spoken_at AS "spokenAt",
       s.sitting_date::text AS "sittingDate",s.sitting_type AS "sittingType",
       s.agenda_title AS "agendaTitle", s.steno_link AS link,
       btrim(left(s.text,240)) AS opening, s.word_count AS "wordCount"
FROM picked p JOIN web_speeches s ON s.id=p.id
ORDER BY p.n
