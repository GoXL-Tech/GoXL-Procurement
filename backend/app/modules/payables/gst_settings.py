"""The company's GST return frequency and GST data provider (founder decision G1,
10 Dec 2026).

- Filing frequency: `monthly` or `quarterly` (QRMP), picked by the company.
- GST data provider (GSP): the GST portal's API is open only to licensed GST Suvidha
  Providers, so the portal sync needs one. The company records which one it will use; the
  connection itself waits for the provider's API account (paid, with credentials) and is
  not built yet. Until then "Sync GST portal" says so and GSTR-2B is uploaded by hand.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.principal import Principal
from app.platform.audit.public import record

FREQUENCIES = {"monthly": "Monthly", "quarterly": "Quarterly (QRMP scheme)"}
PROVIDERS = {
    "cleartax": "ClearTax",
    "masters_india": "Masters India",
    "iris": "IRIS",
    "cygnet": "Cygnet",
    "other": "Another GSP",
}
DEFAULT_FREQUENCY = "monthly"


def get(db: Session) -> dict[str, Any]:
    row = db.execute(
        text(
            "SELECT filing_frequency, gsp_provider, updated_by, updated_at FROM gst_settings"
            " WHERE org_id = app_current_org()"
        )
    ).first()
    provider = row.gsp_provider if row else None
    return {
        "filing_frequency": row.filing_frequency if row else DEFAULT_FREQUENCY,
        "gsp_provider": provider,
        "gsp_provider_name": PROVIDERS.get(provider) if provider else None,
        "gsp_connected": False,  # the connection is not built yet
        "updated_by": str(row.updated_by) if row else None,
        "updated_at": row.updated_at if row else None,
        "frequencies": [{"code": k, "label": v} for k, v in FREQUENCIES.items()],
        "providers": [{"code": k, "label": v} for k, v in PROVIDERS.items()],
    }


def put(
    db: Session, actor: Principal, *, filing_frequency: str, gsp_provider: str | None
) -> dict[str, Any]:
    before = get(db)
    db.execute(
        text(
            "INSERT INTO gst_settings (org_id, filing_frequency, gsp_provider, updated_by)"
            " VALUES (app_current_org(), :f, :g, :u) ON CONFLICT (org_id) DO UPDATE SET"
            " filing_frequency = :f, gsp_provider = :g, updated_by = :u, updated_at = now()"
        ),
        {"f": filing_frequency, "g": gsp_provider, "u": actor.user_id},
    )
    record(
        db,
        org_id=actor.org_id,
        action="payables.gst_settings_set",
        actor_user_id=actor.user_id,
        actor_org_id=actor.org_id,
        subject_type="gst_settings",
        subject_id=str(actor.org_id),
        data={
            "before": {k: before[k] for k in ("filing_frequency", "gsp_provider")},
            "after": {"filing_frequency": filing_frequency, "gsp_provider": gsp_provider},
        },
    )
    return get(db)


def sync_message(db: Session) -> str:
    provider = get(db)["gsp_provider_name"]
    if provider is None:
        return (
            "No GST data provider (GSP) is chosen yet. Choose one in GST settings, or upload"
            " GSTR-2B from the GST portal instead."
        )
    return (
        f"{provider} is chosen as your GST data provider, but the connection is not set up"
        " yet: it needs the provider's API account. Upload GSTR-2B from the GST portal"
        " meanwhile."
    )
