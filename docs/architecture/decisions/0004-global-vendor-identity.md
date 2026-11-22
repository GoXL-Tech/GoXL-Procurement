# ADR-0004: Global vendor identity with buyer-specific relationships

**Status:** Accepted (product owner, 22 Nov 2026). Field ownership and statuses proposed.

## Context
The reference keeps one vendor list per company. The execution brief requires a vendor to
register once and be approved independently by each buyer.

## Decision
A vendor is a platform-level organisation with one profile. Everything a buyer decides
about that vendor lives in a relationship row owned by the buyer.

| Entity | Owner | Holds |
|---|---|---|
| `organisations` (kind = vendor) | platform | Legal identity; GSTIN and PAN unique platform-wide |
| `vendor_profiles` | the vendor | Contact, address, kind/type, capabilities, categories offered |
| `vendor_documents` | the vendor | Certificates, GST certificate, PAN, cancelled cheque |
| `vendor_bank_accounts` | the vendor | Bank details — encrypted, restricted (below) |
| `buyer_vendor_relationships` | the buyer | Status, buyer-assigned categories, payment terms, vendor code, eligibility |
| `vendor_approval_history` | the buyer | Every status change: who, when, reason |
| performance ratings, transaction history | the buyer | Derived from that buyer's own orders only |

Two separate status fields, never merged:

- **Profile status** (global): `DRAFT` → `SUBMITTED` → `ACTIVE`, or `DEACTIVATED`.
  It says only that the registration is complete.
- **Relationship status** (per buyer): `PENDING_APPROVAL`, `APPROVED`, `REJECTED`,
  `SUSPENDED`, `INACTIVE`.

Access rules:
- A vendor sees a buyer's data only where the relationship is `APPROVED` **and** the vendor
  was invited to the specific RFQ, or is party to the specific order or invoice.
- A vendor never sees other vendors, other vendors' quotations, or a buyer's comparison.
- A buyer never sees another buyer's relationship, terms, ratings or history with a vendor.
- A vendor user working with several buyers picks a buyer context; data never mixes.
- Bank details are visible only to buyers with an `APPROVED` relationship, only to users
  holding a finance permission, and every read is audited.

## Proposed additions (need confirmation)
1. **"Request additional information"** is a required action but has no status in the
   suggested list. Proposed: add `INFO_REQUESTED`, returning to `PENDING_APPROVAL` when the
   vendor responds.
2. **Blacklisted.** The reference has Suspended *and* Blacklisted. Proposed: keep
   `SUSPENDED` (temporary) and add `BLACKLISTED` (permanent, reason mandatory), per buyer.
3. **Screen labels.** The reference shows "Pending Verification"; proposed to keep that
   label for `PENDING_APPROVAL` so the screen matches the reference.
4. **How a relationship starts.** Proposed: both directions — a buyer finds a vendor by
   GSTIN or directory search and invites it, or a vendor applies to a buyer through that
   buyer's invitation link. Either way the buyer approves.
5. **Directory visibility.** Proposed: buyers can search a minimal public card (name, city,
   categories, kind). Documents, bank details and contact persons stay hidden until the
   vendor accepts or applies. Alternative: no directory; invitation by GSTIN only.
6. **Profile changes after approval.** Proposed: a change to GSTIN, PAN or bank details
   flags every approved relationship for re-review and holds new payments to that account.

## Consequences
- The reference's Vendor Management counts ("258 registered, 239 approved") become counts
  of *this buyer's relationships*.
- Duplicate registration is blocked on GSTIN; a second user from the same company joins
  the existing vendor organisation instead.
- On a customer-hosted installation the same schema holds one buyer, so "global" means
  "this installation". Vendors are not shared between separately hosted customers.
- Existing vendors a buyer already works with need a bulk import that creates profiles in
  an "invited, unclaimed" state — a migration path the reference does not have.
