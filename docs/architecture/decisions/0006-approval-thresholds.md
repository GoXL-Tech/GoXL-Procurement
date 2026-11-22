# ADR-0006: Approval ladders and thresholds

**Status:** Accepted (founder brief v2.0 §6). Gaps and conflicts listed below await confirmation. Revised 22 Nov after founder review.

## Decision
- One workflow engine serves three ladders: requisition, vendor award/order, payment.
- Defaults are the founder's documented values, transcribed in
  `docs/founder-requirements/approval-matrix.md` with their sources:
  - requisition ladder — JM p.2–3, all four presets;
  - award/order ladder — screenshot 03 (all four presets), consistent with JM p.3;
  - payment ladder — Super Admin ≤ ₹5 L; Super Admin → CEO above.
- Defaults are seed data, editable per organisation and per project (up to 8 rising bands).
- Band selection uses landed value excluding GST, in integer paise.
- Engine rules in approval-matrix §6 (requester skipped, snapshot on submit, project-scoped
  steps, approve/reject/clarify/resubmit, full audit).

- **Company size and rule preset are separate fields** (approval-matrix C1). Presets carry
  the ladders; company size is the wizard's classification. Their mapping is D16.
- Chain steps target an approval authority (system role, project-assigned role,
  designation or named user), never a hard-coded mapping from a designation to a role
  (C2, D32).
- The engine reports approval outcomes; owning modules map outcomes to their own statuses
  (keeps requisition statuses intact while C7/D17c is open).
- Undocumented bands are **not** created. The Large award ladder is seeded with bands 1–4
  and marked incomplete (C5, D17).

## Open
D16 size↔preset mapping; D17 Large band above ₹2 Cr; D17b payment ladder per preset;
D17c requisition Approved vs Submitted; D17d confirm screenshot 03 is the award ladder;
D17e Simple band 3 (CEO vs Engineer-in-charge); D18 consecutive steps; D19 delegation;
D32 designation/role/authority mapping.
