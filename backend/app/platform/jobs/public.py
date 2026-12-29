"""Public interface of background jobs and the scheduler (every module may use it).

    job(name, capability=...)          register a job that runs inside one organisation
    run_job(JobEnvelope(...))          run it for one organisation (capability checked)
    each_company(name, Every|Daily)    run that job by itself for every active company
    company_task(name, when, task)     run task(db, org_id) by itself for every active
                                       company (platform modules: no licence to check)
    platform_task(name, when, task)    run task(db, platform_org_id) by itself, once
    Every(minutes=...), Daily(at="HH:MM")   when, India time

The scheduler runs from `python -m app.cli run-scheduler` (see `schedule.py`).
"""

from __future__ import annotations

from app.platform.jobs.runner import (
    JobEnvelope,
    JobHandler,
    JobOutcome,
    job,
    registered,
    run_job,
    unregister,
)
from app.platform.jobs.schedule import (
    Daily,
    Every,
    RunReport,
    company_task,
    each_company,
    platform_task,
    run_due,
    scheduled,
    status,
    unschedule,
)

__all__ = [
    "Daily",
    "Every",
    "JobEnvelope",
    "JobHandler",
    "JobOutcome",
    "RunReport",
    "company_task",
    "each_company",
    "job",
    "platform_task",
    "registered",
    "run_due",
    "run_job",
    "scheduled",
    "status",
    "unregister",
    "unschedule",
]
