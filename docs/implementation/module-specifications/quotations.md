# Quotations and the comparative statement (Y10)

Owner: **Ayush** · Consumers: purchase orders (Y11), Vendor Portal (Aarya), reporting

Screens **14** (the vendor's quote form, inside Aarya's portal shell) and **15** (AI
Quotation Comparison, buyer side). Sources: JM p.25–28, screenshots 14b and 15;
business rules BR-304 … BR-309.

This module sits between RFQ Management (Y9) and purchase orders (Y11). An RFQ goes out to
at least two approved vendors; each vendor quotes once; the buyer compares the quotes on
one statement and awards one of them. The award is what the `order` approval ladder
approves, and the approved award is what Y11 turns into a purchase order.

## What one quote is

An RFQ carries exactly one item (a requisition holds one item, and an RFQ is made from one
approved requisition), so a quote is one rate plus its charges — there are no quote lines.

| Field | Why |
|---|---|
| `basic_rate_paise` | the rate per unit the vendor offers |
| `gst_bp` | GST in basis points (1800 = 18%) |
| `freight_paise`, `other_charges_paise` | totals for the whole quote, not per unit |
| `delivery_days`, `validity_days` | the vendor's promise and how long the price holds |
| `advance_bp`, `credit_days` | payment terms |
| `technical_compliance` | `compliant` / `deviation` / `non_compliant` |
| `make_brand`, `remarks` | what is offered, and anything the vendor wants on record |

## The arithmetic

Every figure is whole paise, computed once when the quote is submitted and stored, so the
statement a person approved cannot change under them later.

```
basic_value   = basic_rate      × quantity
landed_value  = basic_value     + freight + other charges      (ex-GST)
landed_rate   = landed_value    ÷ quantity                     (per unit, ex-GST)
gst_amount    = landed_value    × gst_bp ÷ 10000
total         = landed_value    + gst_amount
```

Rounding is the company-wide rule (BRG-Q2): **nearest paisa, half up**. It now lives in
`app/core/money.py` rather than inside CAPEX, because two modules must round identically or
the same money comes out differently on two screens.

**Ranking is by `landed_rate`, not by `basic_rate`** (BR-305). A vendor with the lowest
rate and high freight is not L1.

## The rules this module enforces

| Rule | What the code does |
|---|---|
| BR-304 | A submitted quote is **sealed**: there is no edit or re-submit path. Revision belongs to a negotiation round, and Negotiation is not built. |
| BR-305 | Rank by landed rate, ascending. Equal landed rates share a rank. |
| BR-306 | A landed rate above the tender rate or above the CAPEX rate is **flagged** on the statement. |
| BR-307 | The company's `min_quotations` (Organisation Setup) must be met before an award. Fewer is allowed only with a **written justification**, which is stored with the award. |
| BR-308 | Awarding anyone but L1 needs a **reason**, when the company's `non_l1_reason_required` is on. |
| BR-309 | No automatic award. The award is always a person's decision. |

A vendor may quote only if it was invited to that RFQ **and** is still an approved vendor
of that company — eligibility is re-checked at submission, exactly as RFQ re-checks it at
release, because a vendor can be suspended between invitation and quote. That re-check
reads the relationship from the vendor's own side (`vendors.public.approved_companies`):
the buyer-side `is_eligible` asks the buying company's licence and relationship rows,
neither of which a vendor tenant session can see.

For the same reason the two vendor-facing routes are **not** capability-gated, as on the
vendor's side of Vendor Management and the Vendor Portal. A capability is checked against
the caller's own organisation; a vendor holds no entitlements, and the buyer's entitlement
rows are invisible to it. A company that licensed RFQ Management but not this module can
therefore receive quotes it cannot yet read: they sit in its table until it licenses
Quotations, and nothing is disclosed to anyone.

## Reference rates, and what is deliberately absent

The statement shows the tender, CAPEX and market rate beside each quote. Those three live
on Savitri's project line (`tender_rate_paise`, `capex_rate_paise`, `benchmark_rate_paise`)
for the item the RFQ is for. This module does not read her tables: the composition root
wires a **reference-rate port**, the same arrangement as the project directory. Where
nothing answers the port, or the line has no such rate, the statement returns `null` and
names the rate under `not_available`. It never shows a zero or a guess.

Not built, and not faked:

- **The AI recommendation** and its 50/15/15/10/10 weighting (price, delivery, technical
  compliance, payment terms, vendor performance). It needs `ai_gateway`, which nobody has
  built, and vendor performance figures, which nothing records yet. Inventing a scoring
  formula here and labelling it AI would be a made-up number in a financial decision
  (BR-905). The statement gives the figures; the person decides.
- ~~**The market rate** beyond `benchmark_rate_paise`.~~ Since 30 Dec 2026 a material the
  company linked to the official index uses that index's rupee rate today
  (`market_rates.public.rate_of`); an unlinked one keeps the benchmark typed in the Master.
- **Negotiation rounds.** In the later pool.

## Open question for the founder

**Quote validity expiry** is listed in the missing-rules section of `business-rules.md`.
This module stores `validity_days` and reports, as a fact, whether a quote has passed its
validity on the day it is read. It does **not** refuse an award on an expired quote,
because nobody has said what should happen — refuse, warn, or ask the vendor to reconfirm.
The figure and the flag are there for whichever rule is chosen.

The **IGST versus CGST + SGST split** is the same kind of open gap. One `gst_bp` and one
`gst_amount_paise` are stored; the split is a later change to how that amount is presented,
not to the arithmetic.

## Tables

| Table | Key columns | Notes |
|---|---|---|
| `quotations` | id, org_id, rfq_id, vendor_org_id, status, the quote fields, the computed figures, submitted_at | `UNIQUE (rfq_id, vendor_org_id)` — one quote per vendor per RFQ |
| `quotation_awards` | id, org_id, rfq_id, quotation_id, awarded_rank, reason, below_min_quotes_reason, approval_id, status | `UNIQUE (rfq_id)` — one award per RFQ |

Both are row-level-secured on `org_id`, which is always the **buying** company. The vendor
reaches its own quotes through a `SECURITY DEFINER` function that refuses any tenant
context that is not a vendor — the pattern `rfq_invitations_for_vendor()` already uses.

## Public interface

```
CAPABILITY                        the licence this module needs
comparison(db, actor, rfq_id)     the comparative statement: quotes, ranks, flags, counts
quote_counts(db, rfq_ids)         how many quotes each RFQ has, for the RFQ queue
award_of(db, actor, rfq_id)       the award, or None
approved_award(db, approval_id)   what Y11 needs to raise the purchase order
quotes_for_vendor(db)             vendor context: this vendor's own quotes
register_reference_rates(fn)      the port the composition root wires
```

## Events

| Event | When | Who listens |
|---|---|---|
| `quotations.award_recorded.v1` | the buyer awards and sends for approval | reporting; Y11 for its queue |
| `quotations.quote_submitted.v1` | a vendor submits its quote | nobody yet — see O-8 |

**The submission event is published by the SQL function, not by the service** (migration
`quo_0002`). "A vendor has quoted" belongs to the *buying* company, and the outbox accepts
only a row whose organisation is the writing session's own, so a vendor's session cannot
write one. `quotation_submit` can, through `outbox_publish_on_behalf` — the one guarded
way across, callable solely from inside a `SECURITY DEFINER` function (ADR-0018, core
migration 0003) — and it publishes in the same transaction as the quotation, so the event
exists if and only if the quote was saved.

**The payload carries no commercial terms:** the RFQ, the quotation and the vendor, and
nothing else. BR-304 seals a quotation until the deadline passes, and a consumer knows
nothing about deadlines.

**Nothing consumes it yet, on purpose.** Who should be told that a quote has arrived, and
whether the vendor may be named before the deadline, is **O-8** in the ownership register.
No source answers either, so no notice is invented; the buyer still sees a new quote by
opening the statement, and the RFQ queue's live count already shows one arrived.

Y11 does **not** listen for the award: a purchase order is raised when the `order` ladder
approves it, so Y11 consumes `workflow.approval_decided.v1` and calls `approved_award`.
That keeps the founder's rule — *final approval generates the purchase order* — in one
place.

## After a negotiation (BR-313, 26 Dec 2026)

Negotiation & Reverse Auction publishes the rates a finalised negotiation settled. The
comparative statement takes them, and so does everything downstream of it:

- Each quote carries `negotiated`, true or false, and the statement carries one
  `negotiated` of its own. A statement that silently mixed negotiated and submitted rates
  would be unreadable: the figure changed and nothing on the page would say why.
- **The ranking is redone on the negotiated rates**, so L1 is the rate the company can
  actually buy at now (BR-305 with BR-313). A vendor who quoted higher and negotiated
  lower becomes L1, and awarding anyone else then needs a reason.
- **A vendor who was not shortlisted keeps the rate they quoted.** `negotiated_rates`
  carries the shortlisted vendors only; the others are neither rewritten nor hidden, and
  their row says `negotiated: false`. *(One to confirm with the founder: whether such a
  vendor should still be comparable at all once a negotiation has been held.)*
- **The purchase order follows.** `approved_award` applies the same refresh, so the order
  that reaches the vendor carries the negotiated rate, not the rate first quoted.
- The rates are taken as Negotiation settled them and are not re-derived here; what
  follows from a rate - the values, the GST, the total - is recomputed so the row adds up.

While a negotiation is still running, nothing changes: a statement is refreshed only by a
negotiation that has been **finalised**. A company without the Negotiation licence has no
reader at all and sees every rate as submitted.


## When an award no longer stands (30 Dec 2026)

An award is refused for a vendor who is not approved, and while the same requisition has a
standing award on another RFQ. When its order is cancelled, or cannot be issued, the award
becomes `withdrawn` (`withdraw_award`) and the RFQ can be awarded again. `standing_awards`
tells RFQ Management which RFQs are already buying something.

## Added for the approved design v2.5 (2 Jan 2027)

- **One quote form for a package** (`POST /package/quote`) and one award for it
  (`GET /rfqs/{id}/package`, `POST /package/award`).
- **Questions to a vendor** (`POST /rfqs/{id}/questions`, `GET /questions/mine`,
  `POST /questions/{id}/answer`): asked about one quote, answered in the portal, kept beside the
  comparison. Table `quotation_questions`; events `quotations.question_asked` / `_answered`.
- **Comparison in Excel** (`GET /rfqs/{id}/comparison.xlsx`), with the distance from L1, tender,
  CAPEX and market, as on the screen.
