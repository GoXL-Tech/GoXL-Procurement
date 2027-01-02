# ADR-0001: Product name and branding

**Status:** Accepted (founder brief v2.0, 22 Nov 2026). Supersedes the earlier proposal.

## Decision
- Product: **Go Procurement Suite**, a product of GoXL Consulting Solutions Pvt. Ltd.
  Positioning line: *Clarity Before Action*.
- **Meridian** is the example buyer organisation. It appears only in demo and seed data
  ("Meridian Infra & Process Projects Ltd."), never as the product name.
- The reference sidebar shows "Meridian · Procurement Suite" because the demo tenant name
  is rendered there. Production shows the product brand in the shell and the buyer's own
  name as the organisation.
- Product name and logo are configuration values in the shell, so the founder can later
  decide on white-labelling for customer-hosted installations without a code change.

## Since then
The founder’s task list gives the final design’s **Brand & Theme** screen to Savitri ("can start
now"). Since 2 Jan 2027 a buying company may show its own name, logo, colours and typeface after
sign-in (`module-specifications/branding.md`). The sign-in page and "Procurement Suite" stay.

## Open
Whether a customer’s installation may drop the product’s name altogether (D02b).
