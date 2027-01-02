# Scheduler — timed jobs that run by themselves

Built 26 Dec 2026 (Aarya), in the shared `jobs` platform module (`app/platform/jobs/`).

Until now nothing in the suite ran on its own. Reminders waited for a person to press
"send", and the official price index waited for someone to download it. A module now
registers a timed job, and one operational command runs whatever is due.

## Running it

```bash
python -m app.cli run-scheduler            # once: run what is due, then stop
python -m app.cli run-scheduler --loop     # keep running, checking every minute
python -m app.cli run-scheduler --job N    # run one job now, due or not
python -m app.cli scheduler-status         # every job, its schedule and its last run
```

On a server, run the first every five minutes from its own scheduler (cron
`*/5 * * * *`), or the second as a long-running worker. Running it more often never runs
a job twice:

- each job's last run is kept in `scheduled_runs`;
- a lock on the job's row means two schedulers running at the same moment cannot both start
  it (the second reports it as `busy`).

A single run exits with 1 when a job failed, so a cron wrapper can alert on it, and with 2
when the command is wrong (an unknown `--job` name). With `--loop`, an error such as the
database restarting is printed and the next check tries again.

## Registering a timed job

```python
from app.platform.jobs.public import Daily, Every, company_task, each_company, job, platform_task
```

| Kind | Use | Runs |
|---|---|---|
| `each_company(name, when)` with `@job(name, capability=...)` | optional modules | once per active buying company, in its own context, **only where it has the licence** (ADR-0013) |
| `company_task(name, when, task)` | platform modules (no licence of their own) | `task(db, org_id)` once per active buying company, in its own context |
| `platform_task(name, when, task)` | data every company shares | `task(db, platform_org_id)` once, in the platform context; return `{"status": "failed", ...}` to record a failure |

When:

- `Every(minutes=...)`;
- `Daily(at="HH:MM")` in India time, the suite's business day. A daily job missed because
  the server was off runs at the next check, also after midnight. Running it by hand
  earlier in the day does not replace that day's run. If it fails, it is tried again an
  hour later until it succeeds.

One company's failure is recorded and the other companies still run; one job's failure
never stops the next job. A module registers its jobs when it is imported, in its `api.py`,
as event handlers are.

## Timed jobs today

| Job | When | What |
|---|---|---|
| `market_rates.wpi_download` | daily 06:30 IST | Downloads the official price index and loads it if it is new (`market-rates.md`). |
| `notifications.vendor_doc_expiry` | daily 09:00 IST | Reminds each licensed company's vendors, in their own inbox, about their expiring certificates (V10), unless the company switched `auto_scan` off (`notifications.md`, Phase 8). |
| `negotiation.rounds_on_time` | every 5 min | For each licensed company: closes rounds past their deadline and logs them on time, and reminds once the invited vendors that have not bid in a round closing soon (`negotiation.md`). |
| `notifications.company_reminders` | daily 09:00 IST | Sends each company's due reminders by itself, unless it switched `auto_scan` off (`notifications.md`, Phase 9). |

## Waiting to plug in

| Job | Owner | What it unlocks |
|---|---|---|
| ~~Negotiation deadline reminders~~ | Savitri | **Built 2 Jan 2027** as `negotiation.rounds_on_time`. |

`scheduled_runs` is the scheduler's own record: forced row-level security, no policy and
no grant, so only the operational command (owner role) reads or writes it.
