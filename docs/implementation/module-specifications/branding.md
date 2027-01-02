# Module specification: `branding` (Brand & Theme)

Owner: Savitri. Built 2 Jan 2027 from the final design's "Brand and theme" screen.

## What it does

A company's Super Admin uploads a logo or a brand book, checks the colours that were read,
and applies them. From then on everybody in that company sees its name, logo, two colours and
typeface. "Restore original theme" brings the product's own look back.

| Call | Who | |
|---|---|---|
| `GET /branding` | anybody in a buying company | `{"brand": null}` while the original look is used |
| `PUT /branding` | Super Admin | saves the whole brand; replaces the one before |
| `DELETE /branding` | Super Admin | back to the original; nothing happens if it is on |

Vendors and the platform get 404: the design gives the screen to a buying company only.

## Data

`organisation_brands`: one row per company (`org_id` is the key), row-level security on the
company. Name (40 letters, optional), two colours as `#RRGGBB`, one of 18 typefaces, and the
logo as a PNG of at most 200,000 bytes and 640 pixels a side. Each save and restore is in the
activity log (`branding.applied`, `branding.restored`), without the picture.

## Rules

- **Files are read in the browser** and go nowhere else. The brand book is never sent, not even
  to our own back end. The logo is redrawn as a small PNG first, so an SVG's scripts or a
  photo's hidden data are never saved. The back end takes nothing but a PNG.
- **Nothing is loaded from outside.** The design took its typefaces and PDF reader from the
  internet; here both are in `frontend/suite/vendor/`.
- **Colours stay readable.** As in the design, a colour is darkened until white text on it can
  be read. What was chosen is saved; the darker one is only used for drawing.
- **The sign-in page keeps the GoXL look.** The design remembers the brand in the browser. This
  application keeps nothing about a company there, and nobody's company is known before they
  sign in. An address per company would make it possible.

## Limits

- A PDF without text or colour codes gives colours from its first 8 pages; text is read from
  the first 20. Codes written only as CMYK or Pantone are not understood.
- The screen of the design that still has no back end (Material Reconciliation) is a closed
  preview and keeps the design's own colours.
- "Good" figures are drawn in the action colour, as in the design, so a company whose action
  colour is red sees them in red.

## Tests

`backend/tests/test_branding.py` and `frontend/suite/tests/brand.js`.
