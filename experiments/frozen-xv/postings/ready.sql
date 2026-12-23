SELECT (SELECT selected_term())=15
  AND EXISTS (SELECT FROM web_members WHERE active)
  AND EXISTS (SELECT FROM web_speeches WHERE search IS NOT NULL)
  AND EXISTS (SELECT FROM pilot.docs)
  AND EXISTS (SELECT FROM pilot.browse)
  AND EXISTS (SELECT FROM pilot.lemmas WHERE token='kool')
  AND EXISTS (SELECT FROM pilot.positions WHERE token='eesti')
