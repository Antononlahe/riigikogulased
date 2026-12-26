# Riigikogulased

[Riigikogulased](https://riigikogulased.zatkin.ee) tracks votes, attendance, speeches and expenses in Estonia's parliament. The election directory links candidates to verified parliamentary records. The website supports Estonian and English.

- [2027 transition, backups and recovery](docs/elections-2027.md)
- [Database measurements and safe compaction](docs/storage.md)
- [Web performance and low-memory publishing](docs/performance.md)
- [Archive correction log](docs/corrections.md)
- [Scraper CLI](apps/scraper/README.md)

## Local development

Use Node 22, pnpm 9, Python 3.11 or newer, [uv](https://docs.astral.sh/uv/) and a fresh PostgreSQL 18 database with `pg_trgm` available. Set `DATABASE_URL` in the shell or in each application's local environment file. Use a disposable database for a cache replay.

```bash
pnpm -C apps/web install --frozen-lockfile
cd apps/scraper
uv sync --frozen --extra dev
uv run --frozen --extra dev parteidistsipliin-scraper rebuild --skip-speeches
cd ../..
pnpm dev
```

For the full transcript index run `uv run --frozen --extra nlp parteidistsipliin-scraper rebuild` in the scraper directory. This uses the committed transcript archive and the EstNLTK lemmatiser. Install the NLP resources before working offline. The public cache covers selected snapshots. Use a restored private backup for production recovery.

## Checks

```bash
pnpm test:web
pnpm typecheck
pnpm lint
pnpm build
cd apps/scraper
uv run --frozen --extra dev ruff check .
uv run --frozen --extra dev pytest -q
```

Set `TEST_DATABASE_URL` to an empty PostgreSQL database with a name ending in `_test` for the migration and transition tests. CI supplies this database locally. No production credentials are needed to build or test.

## Data and deployment

The Python scraper writes PostgreSQL. The Next.js web app reads from term-specific SQL views. Coolify runs the app and PostgreSQL on Hetzner. GitHub Actions refreshes the sources over a [temporary private connection](scripts/runner/README.md). PostgreSQL stays on the Coolify network. Push to `release` for a tested, backed-up [automatic release](docs/elections-2027.md). Push to `release-preview` for a rehearsal only. Direct updates to `main` trigger Coolify immediately and bypass this sequence.

Voting and parliamentary data come from the [Riigikogu open data API](https://api.riigikogu.ee) under CC-BY-SA 3.0. The archive is adapted into monthly replay files. Election data comes from the [State Electoral Office](https://opendata.valimised.ee/). Registered party history comes from the [Estonian e-Business Register](https://ariregister.rik.ee/est/political_party/).
