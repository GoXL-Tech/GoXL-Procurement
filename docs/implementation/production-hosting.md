# Running GoXL for a real company

One Linux server with Docker, one domain name and one S3-compatible store for files. Everything is in `deploy/production`. The demonstration is a different thing: see `demo-hosting.md`.

| Part | What it does |
|---|---|
| `web` | HTTPS with its own certificate, the screens, and `/api` passed on at the same address |
| `api` | The back end. Works as `goxl_app`, so every row-level rule applies |
| `relay` | Carries news from one module to the next, every 3 seconds |
| `scheduler` | Reminders and market rates, checked every minute |
| `postgres` | The database, on a Docker volume. Not reachable from outside |
| `migrate` | Brings the tables and the module list up to date at every start, then stops |

## Before it can be live
1. **An e-mail and an SMS company must be connected.** With `simulated`, production refuses to start. For a trial set `GOXL_ENVIRONMENT=staging`; no code or invitation then really leaves the server.
2. **A file store**: a bucket that is not public, and a key that may only read, write and delete in it.
3. **A server.** 2 processors, 4 GB and 40 GB is a starting guess, not a measured need. Ports 80 and 443 open; nothing else but SSH.
4. **A DNS record** from the domain to the server, before the first start.

## First start
```bash
cd deploy/production && cp env.example .env && chmod 600 .env
```
Fill in `.env`, then:
```bash
docker compose up -d --build
```
Make the platform's own organisation, and its first administrator. The second command prints a link for setting a password, once:
```bash
docker compose run --rm migrate python -m app.cli bootstrap-platform "GoXL"
```
```bash
docker compose run --rm migrate python -m app.cli create-platform-admin "Full Name" "name@example.com"
```

## A new version
Take a backup first: a change to the tables is not undone by going back to older code.
```bash
git pull && docker compose up -d --build
```
People are cut off for the few seconds in which the back end starts again.

## Backup
Every night from cron, and copied to another place than this server:
```bash
docker compose exec -T postgres pg_dump -U postgres -Fc goxl > goxl-$(date +%F).dump
```
- Turn on versioning in the file store: files are not in this dump.
- Keep a copy of `.env` somewhere else. Without `GOXL_DATA_ENCRYPTION_KEYS` the encrypted fields of a backup cannot be read.
- **Try a restore every month**, into a database beside the live one:
```bash
docker compose exec -T postgres createdb -U postgres -O goxl_owner goxl_check
```
```bash
docker compose exec -T postgres pg_restore -U postgres -d goxl_check --exit-on-error < goxl-2027-01-31.dump
```

On a new server the roles come from the first start; restore there into an empty database before `migrate` runs.

## Is it well?
```bash
docker compose ps
```
```bash
docker compose run --rm migrate python -m app.cli scheduler-status
```
`docker compose logs relay` shows `gave up` above 0 when news could not be delivered.

## Tried on 2 January 2027
On one machine with `staging` and made-up keys: both images built, tables made, page and sign-in over HTTPS, a dump restored into a second database, and the refusal to start with simulated e-mail, SMS or local files. **Not tried:** a public certificate, a real bucket, real e-mail or SMS, and many people at once.

## Not here yet
Alerts when something fails, a virus check on uploads, and a second server to take over.
