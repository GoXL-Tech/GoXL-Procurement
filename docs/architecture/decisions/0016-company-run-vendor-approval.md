# ADR-0016: Each company checks and approves its own vendors; Super Admin holds all rights

**Status:** Accepted — founder decision, 25 Nov 2026 (relayed by Aarya). Supersedes the
global verification layer (Layer A) of ADR-0004 and the Platform Administrator's vendor
verification in ADR-0003. Amends permission-gap item D-13.

## Context
The product is sold to companies, most of which will run it on their own servers. Once
sold, GoXL does not check, approve or reject anything for a customer: "it will be
entirely on the company to manage their people … completely their approval or rejection
or verification." GoXL helps customers, but decides nothing for them.

## Decision
1. **No GoXL / platform verification of vendors.** The Platform Administrator role no
   longer verifies, suspends or blacklists vendors, and has no access to vendor data. It
   remains for installing and licensing a company's workspace only.
2. **Two-step approval inside each company.**
   - **Step 1, check** (`vendors.relationship.check`): the company's checker reviews the
     vendor's documents for that company (accepts or rejects each, with a reason),
     verifies or rejects each bank account (after accepting its cancelled cheque), and
     marks the vendor *checked*. Marking checked needs this company's acceptance of a
     current GST certificate and PAN card (D14).
   - **Step 2, final approval** (`vendors.relationship.approve`): the Super Admin (by
     default) approves, rejects, asks for information, suspends or reinstates.
   - Relationship status: `invited → pending_check → pending_approval → approved`, plus
     `info_requested`, `rejected`, `suspended`, `inactive`. A vendor's answer to a
     question always goes back to step 1.
3. **Each company decides only for itself.** A vendor uploads its documents and bank
   accounts once; every company it works with reviews them separately. One company's
   acceptance, rejection or suspension has no effect on another company.
4. **Procurement eligibility** = the company has approved the vendor (`approved`).
   Payments go only to an account *this company* has verified.
5. **Super Admin holds every company-level permission by default**, including those of
   modules added later (rule in `access.service.role_permissions`). Platform-only and
   vendor-only permissions (new manifest flag `vendor_only`) are never included. The
   Super Admin gives other roles only what they need.

## Consequences
- Migration `ven_0004` removes the verification columns and history, adds
  `vendor_document_reviews` and `vendor_bank_account_checks`, and the `pending_check`
  status. `acc_0005` removes the `vendors.verify` default.
- No default checker role is set: the Super Admin checks, or grants
  `vendors.relationship.check` to someone (e.g. a compliance or procurement person).
- Open: whether the checker and the approver must be different people (four-eyes). Today
  the same person may do both, so a one-person company is not blocked.
- The global "suspend / blacklist for everyone" protection is gone by design; each
  company suspends vendors for itself.
