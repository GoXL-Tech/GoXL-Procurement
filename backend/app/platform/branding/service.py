"""The company's own look: read, save, and back to the original."""

from __future__ import annotations

import base64
import binascii
import struct
import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.platform.audit.public import record

# The typefaces the application carries itself; nothing is fetched from outside.
TYPEFACES = (
    "Inter",
    "Poppins",
    "Montserrat",
    "Roboto",
    "Open Sans",
    "Lato",
    "Nunito",
    "Raleway",
    "Work Sans",
    "Source Sans 3",
    "DM Sans",
    "Manrope",
    "Mulish",
    "Barlow",
    "IBM Plex Sans",
    "Merriweather",
    "Playfair Display",
    "Noto Sans",
)
MAX_LOGO_BYTES = 200_000
MAX_LOGO_SIDE = 640
DATA_URL = "data:image/png;base64,"
PNG_START = b"\x89PNG\r\n\x1a\n"
PNG_END = b"\x00\x00\x00\x00IEND\xaeB`\x82"


class InvalidLogo(ValueError):
    """The picture cannot be used as a logo; the message says why."""


def png_of(data_url: str) -> bytes:
    """The PNG in a data URL. Only a PNG: the screen turns every picture into one, so an
    SVG, which may carry scripts, never reaches the database."""
    if not data_url.startswith(DATA_URL):
        raise InvalidLogo("The logo must be a PNG picture.")
    try:
        data = base64.b64decode(data_url[len(DATA_URL) :], validate=True)
    except (binascii.Error, ValueError):
        raise InvalidLogo("The logo could not be read.") from None
    if not (data.startswith(PNG_START) and data[12:16] == b"IHDR" and data.endswith(PNG_END)):
        raise InvalidLogo("The logo must be a PNG picture.")
    if len(data) > MAX_LOGO_BYTES:
        raise InvalidLogo("The logo is too large. Use a simpler or smaller picture.")
    width, height = struct.unpack(">II", data[16:24])
    if not (0 < width <= MAX_LOGO_SIDE and 0 < height <= MAX_LOGO_SIDE):
        raise InvalidLogo(f"The logo may be at most {MAX_LOGO_SIDE} pixels wide and high.")
    return data


def read(db: Session) -> dict[str, Any] | None:
    """The caller's own company's brand, or None while it uses the original look."""
    row = (
        db.execute(
            text(
                "SELECT display_name, primary_colour, accent_colour, typeface, logo_png,"
                " updated_at FROM organisation_brands WHERE org_id = app_current_org()"
            )
        )
        .mappings()
        .first()
    )
    if row is None:
        return None
    brand = dict(row)
    logo = brand.pop("logo_png")
    brand["logo"] = DATA_URL + base64.b64encode(logo).decode() if logo else None
    return brand


def save(
    db: Session,
    *,
    org_id: uuid.UUID,
    actor: uuid.UUID,
    display_name: str | None,
    primary_colour: str,
    accent_colour: str,
    typeface: str,
    logo: bytes | None,
) -> None:
    values = {
        "display_name": display_name,
        "primary_colour": primary_colour,
        "accent_colour": accent_colour,
        "typeface": typeface,
    }
    db.execute(
        text(
            "INSERT INTO organisation_brands (org_id, display_name, primary_colour,"
            " accent_colour, typeface, logo_png, updated_by)"
            " VALUES (:org, :display_name, :primary_colour, :accent_colour, :typeface,"
            " :logo, :actor)"
            " ON CONFLICT (org_id) DO UPDATE SET display_name = EXCLUDED.display_name,"
            " primary_colour = EXCLUDED.primary_colour, accent_colour = EXCLUDED.accent_colour,"
            " typeface = EXCLUDED.typeface, logo_png = EXCLUDED.logo_png,"
            " updated_by = EXCLUDED.updated_by, updated_at = now()"
        ),
        {**values, "org": org_id, "logo": logo, "actor": actor},
    )
    record(
        db,
        org_id=org_id,
        actor_user_id=actor,
        actor_org_id=org_id,
        action="branding.applied",
        subject_type="organisation",
        subject_id=str(org_id),
        data={**values, "logo": logo is not None},
    )


def restore(db: Session, *, org_id: uuid.UUID, actor: uuid.UUID) -> None:
    """Back to the original look. Nothing happens, and nothing is recorded, if it is on."""
    gone = db.execute(
        text("DELETE FROM organisation_brands WHERE org_id = :org RETURNING org_id"),
        {"org": org_id},
    ).first()
    if gone is not None:
        record(
            db,
            org_id=org_id,
            actor_user_id=actor,
            actor_org_id=org_id,
            action="branding.restored",
            subject_type="organisation",
            subject_id=str(org_id),
        )
