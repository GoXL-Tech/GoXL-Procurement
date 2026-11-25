# ADR-0004: Global vendor identity, platform verification and buyer relationships

**Status:** Layer A (global platform verification) **superseded by ADR-0016** (founder
decision 25 Nov 2026): each company checks and approves its vendors itself, in two steps.
The global vendor profile and per-company relationships stay. Originally accepted (founder brief v2.0 §8). Supersedes revision 1, which had only the
buyer layer.

## Decision — two layers

**Layer A — global vendor profile and platform verification** (owner: platform)

| Entity | Holds |
|---|---|
| `organisations` (kind = vendor) | Legal identity; GSTIN unique platform-wide |
| `vendor_profiles` | Contact, address, kind, type, categories and capabilities offered |
| `vendor_documents` | GST certificate, PAN, cancelled cheque, certificates |
| `vendor_bank_accounts` | Bank details — encrypted at rest, access-restricted, audited |
| `vendor_verification_history` | Every Layer A status change: who, when, reason |

Layer A status (reference labels): `PENDING_VERIFICATION` → `APPROVED`; then
`SUSPENDED` or `BLACKLISTED`. Set only by a Platform Administrator (ADR-0003).

**Layer B — buyer relationship** (owner: each buyer)

| Entity | Holds |
|---|---|
| `buyer_vendor_relationships` | Connection status, buyer-assigned categories, commercial terms, vendor code, procurement eligibility |
| `vendor_relationship_history` | Every Layer B status change |
| buyer-specific rating and performance | Derived only from that buyer's own transactions |

Layer B status (proposed): `INVITED` (buyer invited, vendor not yet accepted) →
`PENDING_APPROVAL` → `APPROVED`; or `INFO_REQUESTED`, `REJECTED`, `SUSPENDED`, `INACTIVE`.

**Procurement eligibility** = Layer A `APPROVED` **and** Layer B `APPROVED`. Checked at RFQ
invitation, quotation submission, award and PO issue — not only once.

## Access rules
- A vendor sees a buyer's data only where eligible **and** it was invited to that RFQ or is
  party to that order, invoice or service order.
- A vendor never sees other vendors, their quotes, or the buyer's comparison or targets.
- A buyer never sees another buyer's relationship, terms, ratings or history.
- A vendor user with several buyers selects a buyer context; data never mixes.
- Bank details: visible to a buyer only with an `APPROVED` relationship, only to finance
  permission holders; every read audited.
- Layer A suspension or blacklisting makes the vendor ineligible for every buyer at once,
  without revealing to one buyer anything about another.

## Proposed (need confirmation)
1. Relationships start either way: buyer invites (by GSTIN or directory search) or vendor
   applies to a buyer (D11).
2. Directory shows only a minimal card (name, city, categories, kind, verification status)
   until a relationship exists (D12).
3. A change to GSTIN, PAN or bank account after approval returns Layer A to
   `PENDING_VERIFICATION` and holds payments to the new account (D15).
4. Existing supplier lists import as profiles in "invited, unclaimed" state, still subject
   to Layer A verification (D30).

## Consequences
- The reference's Vendor Management counts become counts of this buyer's relationships,
  with Layer A status shown alongside.
- Verification work is a GoXL operational cost in SaaS; plan staffing or automation.
