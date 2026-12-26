# Private database access for GitHub Actions

Keep PostgreSQL on the Coolify network. The VPS already runs SSH. The normal scraper, election poll, backup and release workflows use one short-lived SSH connection per database step. The server runs a small relay only while a PostgreSQL session is open. The Python scraper, Estonian language processing, backup encryption and test restore run on GitHub's Linux runner.

The importer reads the live roster, historical revisions and last successful dates before it writes. Moving these decisions into a second import service on the VPS would require matching its conflict checks and recovery behavior. The current arrangement keeps one writer implementation. The web service has its own existing internal connection.

## Connection path

1. [with_database.py](with_database.py) starts an SSH master with a pinned host key and a private control socket. It removes the temporary identity file after authentication. Each local database connection uses a separate session on the master. The listener binds to a random port on the runner's IPv4 loopback interface.
2. The server's dedicated `rk-actions` account has a root-owned home and a fixed [login shell](server/db-stream). The key has the OpenSSH `restrict` and forced-command options. The shell accepts only `postgresql` and always uses port 5432. The server exposes no extra listener. The client cannot choose a host, port or server command.
3. [db-address](server/db-address) is the only sudo rule. It has no arguments, looks up the named running database on the private Coolify network, and prints its current IP. The account has no Docker group membership. Container restarts can change the IP. Replacing the database with a different Coolify resource requires an operator to update the pinned container name.
4. The runner requires PostgreSQL SCRAM authentication over the SSH connection. The existing final hop crosses the private Docker bridge on the host. The server's PostgreSQL must require SCRAM for this connection. The wrapper does not enable TLS on this internal hop.
5. The runner closes the connection after the command. The backup client uses Docker host networking on a GitHub-hosted Linux runner to reach the temporary loopback port. The rehearsal database has a separate network namespace. The source password is never sent to its restore process.

## Required settings

| GitHub setting | Usage |
| --- | --- |
| Variable `RK_SSH_HOST` | Server DNS name or IPv4 address |
| Variable `RK_SSH_HOST_KEY` | Verified Ed25519 host public key, algorithm and base64 only |
| Secret `RK_SSH_KEY` | Dedicated OpenSSH client private key for the stream account |
| Secret `RK_IMPORT_PASSWORD` | Password for the `rk_import` login, used by the scraper and election jobs |
| Secret `RK_BACKUP_PASSWORD` | Password for the read-only `rk_backup` login, used for both types of dump |
| Secret `DATABASE_URL` | Database owner URL for the production migration step only. Only the password is retained. The wrapper requires the `postgres` owner and database and ignores the old host and port. |

These credentials are powerful. Restrict changes to workflows, release branches and secrets to trusted maintainers. The per-step environment limits accidental exposure. Anyone able to change a trusted workflow can change which repository secrets that workflow reads. Keep production credentials out of pull request tests.

## Reprovisioning

Use a private operator session. Never post passwords, private keys or raw dumps in Git, issues or logs.

- Create a dedicated Ed25519 keypair. Copy only its public key and the three files `install.sh`, `db-address` and `db-stream` from [server](server) to a temporary root-only directory. Compare them with the reviewed commit. Confirm the database container's name, image, `coolify` network and SCRAM host rule. The installer targets Ubuntu with OpenSSH, OpenBSD netcat, sudo and Docker. It expects a Coolify PostgreSQL 18 resource.
- From that directory run `bash install.sh "$COOLIFY_POSTGRES_CONTAINER" runner_key.pub` as root. The installer refuses an existing service account or installation. Check the root-owned authorized key and sudo rule. The shared SSH configuration and firewall stay unchanged.
- Create `rk_import` and `rk_backup` as separate PostgreSQL logins with no superuser, database creation, role creation or replication privileges. The current connection limits are six and three. Use `\password` in a trusted psql session to set independent random passwords. Run [db-grants.sql](server/db-grants.sql) as the schema owner against the production database. Review permissions for new tables and materialized views when changing the schema. Restore dumps into a clean database with `--no-owner --no-acl`, then provision the grants again.
- Get the host key over an already verified administrator connection. Set the two repository variables and four secrets above. Store each secret through GitHub's secret input or stdin. Remove temporary key files and credentials after verification.
- Run the existing **Scheduled scrape** workflow with `status`, then **Encrypted PostgreSQL backup**. Confirm that only encrypted data and a checksum are present in the artifact. Use the [release rehearsal](../../docs/elections-2027.md) to verify recovery. Run `daily` to catch up and confirm the progress dates. Check the election poll separately.

## Maintenance and recovery

- For a server key rotation, verify the replacement through the provider console or an already authenticated connection before updating the pin. For client rotation, install the new public key with the same restrictions, update the secret, verify the status job and remove the old line.
- To disable access immediately, remove the dedicated authorized key on the server and terminate the account's active sessions. Rotate affected credentials. Revoke the dedicated database logins with `ALTER ROLE ... NOLOGIN` if needed. The web app uses a different connection. Keep the public database port closed.
- If a job fails, check the last completed group, the SSH host key, the database container name, its private IP and the exact database grants. Check whether a failed scraper already committed earlier groups. The overlap windows allow a repeat of `daily`. Avoid running `rebuild` on a live database.
- Test the wrapper and schedule locally on Linux with `python3 -m unittest discover -s scripts/runner`. These tests use dummy inputs and local sockets. They require no server credentials.
