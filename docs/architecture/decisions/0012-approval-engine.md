# ADR-0012: Approval engine foundation (core.workflow)

**Status:** Accepted for Phase 1 (founder review, 22 Nov 2026: "design the approval engine
foundation in Phase 1 alongside RBAC and organisation configuration").

## Scope in Phase 1
Engine, data model, seeds and API for evaluating and acting on approvals. The workflow
configuration UI and the company wizard remain Phase 2.

## Design
- **Definitions:** `workflow_definitions` per organisation and ladder
  (`requisition`, `award`, `payment`, extensible), optional project override, version
  number. `workflow_bands` (strictly rising `limit_paise`, last band open-ended, ≤ 8).
  `workflow_band_steps` ordered, each with a **target**: `system_role`,
  `project_role`, `designation`, or `user` (C2/D32 — all four supported; organisations
  enable what the founder confirms).
- **Completeness flag:** a definition seeded from an incomplete reference (Large award
  ladder) is `incomplete`; submitting an amount above the last defined band of an
  incomplete definition is refused with a clear error. No band is invented.
- **Requests:** `approval_requests` reference a subject by (`module`, `subject_type`,
  `subject_id`) — the engine never reads or writes the subject module's tables. On submit
  the engine resolves the band and **snapshots** the chain; later definition changes do
  not affect it.
- **Requester skip:** steps whose target resolves to the requester are skipped.
- **Project-scoped steps:** `project_role` steps can be actioned only by a user assigned to
  that project with that role.
- **Actions:** approve, reject, clarify (by approver); respond-and-resubmit (by requester).
  Optimistic concurrency on the request; every action audited with comment and time.
- **Outcome events:** `workflow.request.approved | rejected | clarification_requested |
  resubmitted` published through the outbox. The owning module subscribes and sets its own
  status (e.g. requisition status mapping stays in requisitions; C7 open).
- **Money:** band selection on landed value ex-GST in integer paise, supplied by the
  subject module.
- **Separation of duties (D18) and delegation (D19)** are configuration hooks, off until
  decided.

## Seeds
Founder defaults from `approval-matrix.md` §1–3 per **rule preset**. Large award ladder
bands 1–4, marked incomplete. Payment ladder one default for all presets (D17b open).
Role names in seeds use the 13 system roles; 02a designation names (CMD, Finance Officer)
are not seeded as targets until D32 is decided.
