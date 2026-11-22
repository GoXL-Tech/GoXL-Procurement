# ADR-0006: Approval ladders and thresholds

**Status:** Accepted (founder brief v2.0 §6). Two gaps and two conflicts await confirmation.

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

## Open
- G1: Large award band above ₹2 Cr is cut off in screenshot 03; Super Admin added per JM.
- G2: whether payment ladders vary by preset.
- C1: three sizes (wizard) vs four presets (setup) — proposed four.
- C7: store `APPROVED`, display "Submitted".
- D18 consecutive-step rule; D19 delegation.
