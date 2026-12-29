"""Market Rate Intelligence's timed job: the monthly download of the official price index.

The Office of the Economic Adviser releases the file once a month, around the 14th, on no
fixed day. So the download runs every morning: on most days the file is the one already
loaded and nothing changes ("unchanged"); on the day a new file appears it is checked and
loaded, and every company reads it from then on. One page and one file a day.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.modules.market_rates.fetch import FetchError, fetch_and_load
from app.platform.jobs.public import Daily, platform_task

NAME = "market_rates.wpi_download"
WHEN = Daily(at="06:30")  # India time


def download(db: Session, platform_org_id: uuid.UUID) -> dict[str, Any]:
    try:
        return fetch_and_load(db, org_id=platform_org_id)
    except FetchError as exc:
        return {"status": "failed", "reason": str(exc)}


platform_task(NAME, WHEN, download)
