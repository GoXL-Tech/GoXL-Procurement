# ADR-0014: Super Admin recovery

**Status:** Accepted for implementation (founder review of PR #5, 22 Nov 2026).
Procedural details (verification checklist, waiting period length) need founder
confirmation before production.

## Problem
An active organisation can lose access to every Super Admin account (people leave,
credentials and contacts are lost). The database guarantees at least one active Super
Admin *account* exists, but not that anyone can still use it. Without a recovery path the
organisation is locked out of its own administration.

## Decision
A recovery case, run by GoXL, with these controls:

| # | Control | How |
|---|---|---|
| 1 | Explicit authority | Platform permission `access.recover_super_admin`. Never a role default — granted per named person (`python -m app.cli grant-recovery-authority EMAIL`, audited). The ordinary Platform Administrator cannot open cases. |
| 2 | Strong identity verification, recorded | Opening a case requires a verification record: method, reference, documents checked (≥1), who verified, notes. Stored on the case and in the organisation's audit log. |
| 3 | Four eyes | A different authorised person approves. Enforced in the service and by a database CHECK (`approved_by <> opened_by`). |
| 4 | Existing member only | The nominee must already be an active user of that organisation with a verified email or phone. Recovery never creates accounts and never gives the platform access. |
| 5 | Possession of a verified contact | On approval an 8-digit code (HMAC-hashed at rest, 72-hour lifetime, 5 attempts) is sent to the nominee's verified contact; the nominee must sign in and enter it. |
| 6 | Warning and cooling-off | On approval every current Super Admin is notified. The case cannot complete before the waiting period (default 24 hours) ends; any Super Admin can cancel it. |
| 7 | One live case | At most one open or approved case per organisation (partial unique index). |
| 8 | Audit | `access.recovery_opened`, `…_approved`, `…_cancelled`, `…_code_rejected`, `…_completed`, `access.super_admin_appointed`. |

Completion runs in the database (`access_recovery_accept`) inside the nominee's own
tenant context: it checks organisation, nominee, status, waiting period, expiry and
attempts, then grants Super Admin and closes the case.

## Not done / needs confirmation
- The verification checklist content (which documents are acceptable) — founder/legal.
- Waiting period and code lifetime defaults (24 h / 72 h are proposals).
- Pending (not yet activated) organisations use activation, not recovery.
- Notifications are sent through the messaging port; with the simulated provider they are
  not delivered (D07).
