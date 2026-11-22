# ADR-0001: Product name and branding

**Status:** Open. Working name: Meridian Procurement Suite.

## Context
- The execution brief, implementation plan and testing playbook call the product
  "Meridian Procurement Suite" / "Meridian Procurement".
- The reference UI sidebar reads "Meridian · Procurement Suite".
- The journey document says the product is "Go Procurement Suite, a GoXL product" and that
  Meridian is the *example buyer company* ("Meridian Infra & Process Projects Ltd." appears
  as the tenant name in the screenshots).

## Proposal
1. Use "Meridian Procurement Suite" as the working name in code and documents, because the
   most recent and most authoritative document uses it.
2. Never hard-code the name. Product name, logo and accent colour are deployment
   configuration, so a customer-hosted or managed installation can be white-labelled
   without a code change.
3. Rename the demo tenant in seed data so the product and the example company do not share
   a name.

## Needs confirmation
The public product name, and whether customer-hosted installations may be white-labelled.
