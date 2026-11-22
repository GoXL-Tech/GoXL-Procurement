# ADR-0008: Payment recording, not payment initiation

**Status:** Accepted (product owner, 22 Nov 2026).

## Decision
The suite records payments made outside it: mode, bank account, date, amount, UTR or
reference, and matches them against an uploaded bank statement. It does not instruct a bank
to move money, and holds no banking credentials.

Payment *approval* inside the suite (by amount band, blocked by GST hold or an unresolved
three-way mismatch) authorises the accountant to pay; it does not pay.

## Consequences
- No payment-gateway or bank-API integration, and none of the associated compliance scope.
- "Paid" means "recorded as paid by an authorised user", and is shown with who recorded it.
  A payment without a UTR is flagged, as in the reference.
- Bank payment initiation, if ever wanted, is a separate module behind its own decision.
