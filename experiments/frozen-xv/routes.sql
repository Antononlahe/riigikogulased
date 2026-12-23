-- Run in a local XV replay session and save the single JSON value as routes.json.
WITH routes(p) AS (
  VALUES ('/'),('/metoodika'),('/saadikud'),('/statistika/sonavotud'),
    ('/statistika/kulud'),('/statistika/otsustavad'),('/valimised'),
    ('/valimised?year=2023'),('/statistika/varia'),('/statistika/varia/inimesed'),
    ('/statistika/varia/kohalolek'),('/statistika/varia/marksonad'),
    ('/statistika/varia/parlamendiryhmad'),('/statistika/varia/polvkonnad')
  UNION SELECT '/statistika/kulud/' || year FROM web_expenses
  UNION SELECT '/saadik/' || slug FROM web_members
), localized AS (
  SELECT coalesce(nullif(rtrim(lang || p,'/'),''),'/') AS route
  FROM routes CROSS JOIN (VALUES (''),('/en')) AS locales(lang)
)
SELECT json_agg(route ORDER BY route) FROM localized WHERE selected_term()=15;
