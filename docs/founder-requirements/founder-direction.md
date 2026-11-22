# Founder direction

Baseline: *Master Product & Execution Prompt — Go Procurement Suite*, version 2.0
(GoXL Consulting Solutions Pvt. Ltd.), received 22 Nov 2026. Supersedes the earlier
"Meridian Procurement Suite" execution brief wherever they differ.

## Identity

| | |
|---|---|
| Product | **Go Procurement Suite** |
| Company | GoXL Consulting Solutions Pvt. Ltd., Vadodara (goxl.in) |
| Positioning | *Clarity Before Action* |
| Meridian | The **example buyer organisation** in the reference app and in demo/seed data only |

The reference screenshots show "Meridian · Procurement Suite" in the sidebar. That is the
example tenant's name appearing where the product name should be; the production shell
shows the product name, and the buyer's name appears as the organisation.

## Vision

Take a buyer organisation and its vendors from registration to vendor payment recording
through one integrated journey (six stages, `six-stage-journey.md`), for EPC, civil,
manufacturer and general-contractor buyers, as one configurable product.

## Source authority (in order)

1. Founder brief v2.0 (22 Nov 2026).
2. *Procurement Suite — user journey and screen map* PDF, 17 Nov 2026 — primary
   functional specification.
3. Screen Flow HTML and its 40 screenshots — visual and behavioural reference.
4. Journey diagram image.
5. Earlier implementation plan and testing playbook — engineering method and test
   scenarios, where not contradicted above.

When sources disagree the conflict is recorded with its location
(`approval-matrix.md` §5, `docs/discovery/phase-0-report.md` §16) and a resolution is
proposed; business-rule changes wait for approval.

## Confirmed founder decisions

| Decision | Where recorded |
|---|---|
| Product name Go Procurement Suite; Meridian is sample data | ADR-0001 |
| Buyers and vendors self-register; email or mobile OTP | ADR-0002 |
| Two-layer vendor approval: platform verification of the global profile, then a separate relationship per buyer | ADR-0004 |
| Reference approval presets are the defaults; no invented thresholds | ADR-0006, `approval-matrix.md` |
| Business model configures terminology, screens, modules and workflows; GC model has Market Rate Intelligence and Negotiation/Auction off | ADR-0007 |
| Record payments only; no bank payment initiation | ADR-0008 |
| Simulated integrations visibly marked | ADR-0009 |
| Modular monolith; capabilities separately licensable; 38-module grouping as baseline | ADR-0010 |
| Do not reconstruct the frontend from screenshots; build backend first; request original source | ADR-0011 |
| AI at five points, never approving, awarding, committing or paying | `docs/architecture/ai-architecture.md` |
