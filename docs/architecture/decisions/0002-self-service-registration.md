# ADR-0002: Self-service registration for buyers and vendors

**Status:** Accepted (founder brief v2.0 §5 stage 1, §8). Sub-points open.

## Decision
- One public sign-up: the user verifies **email or mobile by OTP**, then chooses Buyer or
  Vendor (journey diagram stage 1).
- **Buyer** path: business verification (GSTIN + PAN through the configured integration),
  then the reference four-step company wizard (size, details, people and org chart,
  approval flow), creating an isolated buyer organisation with the registrant as its Super
  Admin. Activation follows the configured onboarding policy (open: D04).
- **Vendor** path: vendor registration (fields of the reference Register vendor form, plus
  documents), creating one global vendor profile in **Pending Verification**. No buyer data
  is reachable until both approval layers pass (ADR-0004).
- Passwords are never displayed to anyone; the reference demo logins, visible passwords and
  "Login as" switcher are not carried over.
- Further users of an organisation are created by its Super Admin (Access Control), with a
  set-password link instead of a visible password.

## Consequences
- An SMS provider is needed for mobile OTP (D07). Until chosen, mobile OTP runs through a
  simulated adapter in non-production environments only.
- Public endpoints need rate limits, OTP attempt limits, bot protection, and duplicate
  detection on GSTIN/PAN.
- On a single-buyer installation public buyer sign-up is disabled by configuration; vendor
  sign-up stays on.

## Open
D04 activation policy; D05 initial package; D14 required documents; D22 verification
provider.
