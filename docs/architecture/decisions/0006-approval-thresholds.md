# ADR-0006: Approval ladders and thresholds

**Status:** Mechanism accepted (it is the reference behaviour). Default values open.

## Context
The reference has three independent ladders — requisition, vendor award / PO, payment —
each a list of value bands with an ordered chain of approvers, set per company and
overridable per project. Size presets fill in defaults.

## Decision
- One workflow engine (core.workflow) serves all three ladders and any later ones.
- A ladder has up to 8 bands with strictly rising limits; each band has an ordered chain of
  roles. Configurable per organisation, overridable per project.
- The band is chosen by a deterministic amount in integer paise. Which amount (landed value
  excluding GST, as the reference labels it) is fixed per ladder and shown on screen.
- The requester's own role is skipped. Changes affect new requests only; requests in flight
  keep the chain they started with (the chain is snapshotted).
- Approve, Reject, Clarify, Respond-and-resubmit; every step records user, time, comment.
- No AI step can approve.

## Open
1. **Default values.** The journey document's table and the preset screenshots do not
   clearly agree (for example a "Small" threshold of ₹1 L in one and ₹5 L in another), and
   the screenshots are too small to transcribe reliably. Defaults will be taken from the
   prototype source once supplied, or from values the owner provides. They will not be
   guessed.
2. **Size model.** The wizard has three sizes; Organisation Setup has four presets
   (Simple, Small, Mid-size, Large). Which is authoritative?
3. **Separation of duties.** May one person approve consecutive steps if they hold two
   roles? Proposed: no.
4. **Delegation and escalation** when an approver is absent — not in the reference.
