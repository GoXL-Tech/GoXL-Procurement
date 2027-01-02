# ADR-0014: Super Admin recovery

**Status:** Accepted (founder review of PR #5, 22 Nov 2026). Verification documents,
cancellation window and code lifetime confirmed by the founder on 22 Nov 2026.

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
| 2 | Strong identity verification, recorded | Opening a case requires a verification record — **method** (in person / video call), **document type**, **document reference**, **verifier**, **timestamp** — plus independent organisational-authority evidence where applicable. Stored on the case and in the organisation's audit log. See "Identity verification" below. |
| 3 | Four eyes | A different authorised person approves. Enforced in the service and by a database CHECK (`approved_by <> opened_by`). |
| 4 | Existing member only | The nominee must already be an active user of that organisation with a verified email or phone. Recovery never creates accounts and never gives the platform access. |
| 5 | Warning and cooling-off | On approval every current Super Admin and the nominee are notified. Nothing can complete during the **24-hour cancellation window**; any Super Admin can cancel. |
| 6 | Possession of a verified contact | After the window, the **signed-in nominee requests** an 8-digit code, sent to their verified contact. Valid **30 minutes**, **single use** (cleared on success), a new code replaces the previous one, **at most 3 requests per hour** per case, **5 wrong entries** per case across all codes then locked. Stored only as HMAC-SHA256 keyed with the server secret; never logged or written to the audit log. |
| 7 | One live case | At most one open or approved case per organisation (partial unique index). |
| 8 | Audit | `access.recovery_opened`, `…_approved`, `…_cancelled`, `…_code_rejected`, `…_completed`, `access.super_admin_appointed`. |

Code issue (`access_recovery_issue_code`) and completion (`access_recovery_accept`) run in
the database inside the nominee's own tenant context: they check organisation, nominee,
status, cancellation window, expiry, rate limit and attempts, then grant Super Admin and
close the case.

**Server-side and concurrency-safe.** The cancellation window, nominee identity (and that
the nominee's account is active), hourly request limit, attempt lockout, code replacement
and single use are all checked inside these database functions while holding a row lock
on the case (`SELECT … FOR UPDATE`), using the database clock. Concurrent requests are
therefore serialised: tested with parallel code requests (exactly 3 of 8 succeed), parallel
correct codes (exactly one completes), parallel wrong codes (attempts stop at 5) and an
issue/accept race; removing either lock makes those tests fail.

Why the code is issued *after* the window, not at approval: a 30-minute code sent at
approval would always expire before the 24-hour window ends.

## Identity verification (founder decision, 22 Nov 2026)
- **Accepted government-issued photo ID:** Passport, Driving Licence, Voter ID, and
  **masked** Aadhaar where necessary.
- **Each document type validated independently** (founder correction, 22 Nov):
  passport 6–15 letters/digits; driving licence 6–24 letters, digits, spaces, `-`, `/`;
  voter ID 6–20 of the same; masked Aadhaar as below. A reference is **not** refused
  merely for containing 12 digits unless the document type is Aadhaar.
- **Masked Aadhaar only:** the reference must be the last four digits
  (`XXXX-XXXX-1234`, `XXXX XXXX 1234` or `1234`) and is stored as `XXXX-XXXX-1234`. The
  full 12-digit Aadhaar number is refused.
- **Organisational authority:** independent evidence (for example a board resolution or
  authority letter) recorded as type and reference where applicable.
- **No document copies retained by default:** the API has no field for document images
  or files, and unknown fields are refused. Only method, document type, reference,
  verifier and verification timestamp (not in the future) are recorded.

## Configuration
`GOXL_RECOVERY_WAITING_HOURS=24`, `GOXL_RECOVERY_CODE_TTL_MINUTES=30`,
`GOXL_RECOVERY_CODE_REQUESTS_PER_HOUR=3`. Wrong-entry limit 5 per case (code constant).

## Notes
- Pending (not yet activated) organisations use activation, not recovery.
- Notifications go through the messaging port; with the simulated provider they are not
  delivered (D07), so recovery cannot be used in production until a provider is chosen.
- Screens (2 Jan 2027, `frontend/suite`): a recovery officer opens and approves a case on the
  company's page (Companies); the nominee finds their own approved case with
  `GET /access/recovery-cases/mine`, which needs no permission and answers only for the
  caller, and gets and enters the code on "Super Admin Recovery". None of the controls above
  changed.
