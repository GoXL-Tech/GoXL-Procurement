# ADR-0002: Self-service registration for buyers and vendors

**Status:** Accepted (product owner, 22 Nov 2026). Sub-points below are open.

## Context
In the reference, the software owner registers every company and creates every login.
The journey document asked whether buyers and vendors should register themselves. The
execution brief answers yes for both.

## Decision
- A public buyer registration page creates an isolated buyer organisation and its first
  administrator. It reuses the reference's four-step company wizard (size, details, people
  and org chart, approval flow) rather than a new design.
- A public vendor registration page creates a vendor organisation, its first user and one
  global vendor profile (ADR-0004). Registration grants no access to any buyer.
- Email (or mobile) ownership is verified before an account becomes usable.
- This supersedes the reference rule "only the Super Admin creates credentials" for the
  first administrator. Within an organisation, administrators still create further users.
- Passwords are never shown to anyone, including administrators. The reference's visible
  passwords and "Login as" switcher are demo features and are not carried over.

## Consequences
- Public endpoints need rate limiting, bot protection and duplicate detection on GSTIN/PAN.
- Self-registration is a **SaaS deployment feature**. On a customer-hosted or managed
  installation there is one buyer, so public buyer registration is disabled by
  configuration; vendor registration stays available.

## Open sub-points
1. **Buyer activation.** Is a newly registered buyer workspace usable immediately, or only
   after the platform operator activates it? Recommended: platform activation, because a
   workspace consumes paid resources and can invite vendors under a company's name.
2. **Initial package.** Which modules does a self-registered buyer receive — a trial
   package, or none until the operator assigns one?
3. **Verification channel.** Email only, or mobile OTP as well (needs an SMS provider)?
4. **GSTIN/PAN checks at registration.** Real verification needs a provider (ADR-0009);
   until then, format validation only, shown as "not verified".
5. **Required documents** for buyers and for vendors.
