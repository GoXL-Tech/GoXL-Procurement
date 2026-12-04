"""Which day it is, for the Notification Center.

"Sent today" and "do not send the same reminder twice today" both need one answer to the
question *when does a day start?* The rest of the suite already answers it in Indian
Standard Time (`app.platform.history.service.IST`), because the product is used by Indian
companies, so the Notification Center uses the same answer.

Why this matters, and what it fixes:

* The database server's own day (`current_date`) depends on how the server is configured,
  and the application container's day is normally UTC. Before this module existed, the
  delivery row was stamped with the container's day while the counters compared it against
  the database's day — two different clocks for the same question.
* With a UTC day, an Indian evening reminder sent at 23:00 IST and the "same" reminder at
  01:00 IST the next morning fall on two different UTC dates, so the once-a-day rule let it
  go out twice; and between midnight and 05:30 IST, reminders counted towards the previous
  day.

Everything in this module that needs a day calls `business_day()`. Nothing uses
`date.today()` or SQL `current_date`.

If per-company timezones are ever wanted, the right home is the company's own settings
(`organisation_settings`, the shared organisations module) and a change request to its
owner — not a second timezone of our own. Nothing in the product asks for that today.
"""

from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

# The business timezone of the suite, as used by the history log.
BUSINESS_TIMEZONE = "Asia/Kolkata"
IST = ZoneInfo(BUSINESS_TIMEZONE)

# The same expression in SQL, for column defaults in migrations.
SQL_BUSINESS_DAY = f"((now() AT TIME ZONE '{BUSINESS_TIMEZONE}')::date)"


def business_day(now: dt.datetime | None = None) -> dt.date:
    """Today in the business timezone, whatever the server or container is set to."""
    return (now or dt.datetime.now(dt.UTC)).astimezone(IST).date()
