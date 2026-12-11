# Open decision register

Revision 4 — updated after founder review of Phase 0 report v3 (22 Nov 2026). Each open item has a recommended default; a default
becomes binding only when confirmed. "Before" = latest phase that can start without it.

## Open

| ID | Decision | Recommended default | Ref | Before |
|---|---|---|---|---|
| D01 | Supply the original reference application source, or confirm none exists | — | ADR-0011 | Frontend |
| D02b | May customer-hosted installations be white-labelled? | Not in first release; name configurable | ADR-0001 | Phase 8 |
| D07 | Email and SMS providers (behind provider-independent interfaces) | Simulated adapters in dev/test until chosen; production refuses to start with a simulated provider | ADR-0009 | Phase 1 deploy |
| D08 | SaaS hosting and managed database | — | — | Phase 1 deploy |
| D10 | Layer B statuses incl. `INVITED`, `INFO_REQUESTED` | Yes | ADR-0004 | Phase 1 |
| D11 | Relationship start: buyer invites, vendor applies, or both | Both | ADR-0004 | Phase 1 |
| D12 | Vendor directory visibility before a relationship | Minimal card only | ADR-0004 | Phase 1 |
| D14 | Required registration documents (buyer / vendor) | Vendor: GST certificate, PAN; cancelled cheque before first payment. Buyer: none beyond GSTIN/PAN check | ADR-0002 | Phase 1 |
| D15 | GSTIN/PAN/bank change after approval | Back to Pending Verification; payments to new account held | ADR-0004 | Phase 1 |
| D16 (C1) | Mapping between wizard company size (Small/Medium/Large) and rule preset (Simple/Small business/Mid-size/Large enterprise). Kept as two fields. | Reference suggestion: Small→Small business, Medium→Mid-size, Large→Large enterprise; Simple selectable at any size — **not implemented as identity until confirmed** | ADR-0006 | Phase 2 |
| D17 (G1) | Large award ladder above ₹2 Cr: band(s) and chain not visible in screenshot 03; JM p.3 says only "Super Admin above ₹2 Cr" | **No default — not invented.** Seeded incomplete; submissions above ₹2 Cr refused until supplied | ADR-0006, ADR-0012 | Phase 2 |
| D17c (C7) | Requisition statuses: are Approved and Submitted distinct moments? | **No default — kept distinct.** Engine emits outcome; requisitions module maps it once confirmed | ADR-0012 | Phase 4 |
| D17d | Confirm screenshot 03's bands are the award/order ladder (not labelled on screen) | Yes — matches 02a "Award / PO approval", 04, 17a | ADR-0006 | Phase 2 |
| D17e (C4) | Simple award band 3: CEO (03, 17a) or Engineer-in-charge (04) | CEO | ADR-0006 | Phase 2 |
| D32 (C2) | Designation vs system role vs approval authority: how 02a's "CMD" and "Finance Officer" steps resolve; which step-target types to enable | Engine supports system role, project role, designation, named user. Proposal: Finance Officer → role Accounts/Finance; CMD → designation "CMD" if present, else founder to choose Super Admin or CEO | ADR-0012, role-permissions §1a | Phase 2 |
| D17b (G2) | Payment ladder per preset or one default | One default (≤₹5 L Super Admin; above + CEO) for all presets | ADR-0006 | Phase 2 |
| D18 | Same person approving consecutive steps | Not allowed | ADR-0006 | Phase 2 |
| D19 | Approval delegation and escalation | Not in first release | ADR-0006 | Phase 2 |
| D20 (G3) | Which modules are the reference's "12 optional modules"; which 7 the Small preset hides | Supply list; until then all optional modules on for every preset | ADR-0010 | Phase 2 |
| D21 | Civil and manufacturer profile contents; per-project model | Supply list; organisation-level model, project overrides terminology only | ADR-0007 | Phase 2 |
| D22 | GSTIN/PAN verification provider | Manual review + format check, marked "not verified" | ADR-0009 | Phase 1 deploy |
| D23 | GSTR-2B source | File upload first; GSP feed later | ADR-0009 | Phase 7 |
| D24 | LLM provider, data residency | **Provider answered 11 Dec 2026 (founder): Claude (Anthropic API), key to be supplied** — see `founder-requirements/founder-answers-11dec2026.md`. Two halves are still open and the key cannot be switched on without them: the **monthly budget** figure, and whether tender documents may **leave India** (the Anthropic API is not India-hosted). A third question falls out of the answer: one GoXL key for the whole platform, or one per customer company? `GOXL_AI_PROVIDER` is installation-wide today, so one key serves everybody, and O-9's "the Super Admin spends the budget" would need a per-company meter the gateway does not have. Until then: **no provider** (`GOXL_AI_PROVIDER=none`): every AI capability answers "no extraction available" and the screen offers manual entry. Development uses `simulated`, which returns nothing unless fixtures are switched on; production refuses both. Set 8 Dec 2026 with `ai_gateway` (Y5) | ADR-0009 | Phase 3 |
| D25 | Market-rate data source | Manual entry until chosen | ADR-0009 | Phase 5 |
| D26 | Frontend: keep original framework, or controlled port if original is plain HTML | Depends on D01 | ADR-0011 | Frontend |
| D29 | Can an RFQ exist without a requisition when Requisitions is not licensed? | Yes (direct RFQ by Procurement) | ADR-0010 | Phase 5 |
| D30 | Import of a buyer's existing suppliers | Bulk import as invited profiles, still Layer A verified | ADR-0004 | Phase 2 |
| D31 | TDS, retention, rounding, place-of-supply, quote expiry, PO revision, over-receipt rules | Supply; not invented | business-rules | Phase 6–7 |

## Confirmed

| Decision | Source | Ref |
|---|---|---|
| Provider role named Platform Administrator; performs global vendor verification | Founder review 22 Nov | ADR-0003 |
| Buyer Super Admin kept separate from Platform Administrator | Founder review 22 Nov | ADR-0003 |
| Buyer workspaces require GoXL activation | Founder review 22 Nov | ADR-0002 |
| New workspaces receive no modules until a package is assigned | Founder review 22 Nov | ADR-0002, ADR-0013 |
| Email and mobile OTP through a provider-independent interface | Founder review 22 Nov | ADR-0002, ADR-0009 |
| Buyer-specific vendor approval, Super Admin default approver | Founder review 22 Nov | ADR-0003, ADR-0004 |
| Buyers cannot use globally unverified vendors | Founder review 22 Nov | ADR-0004 |
| `main` is the integration branch; feature branches with PR review | Founder review 22 Nov | — |
| Company size and rule preset are separate concepts | Founder review 22 Nov | ADR-0006 |
| Designation, system role and approval authority are separate concepts | Founder review 22 Nov | ADR-0012 |
| Requisition statuses not merged until confirmed | Founder review 22 Nov | ADR-0012 |
| Approval engine foundation built in Phase 1 (config UI in Phase 2) | Founder review 22 Nov | ADR-0012 |
| Entitlements enforced in APIs, services and background jobs with dependency closure | Founder review 22 Nov | ADR-0013 |
| Strict module ownership of tables | Founder review 22 Nov | ADR-0013 |
| Product is Go Procurement Suite (GoXL); Meridian is sample data | Founder v2.0 §2 | ADR-0001 |
| Buyer and vendor self-registration, email or mobile OTP | Founder v2.0 §5, §8 | ADR-0002 |
| Two-layer vendor approval: platform verification + independent buyer relationships | Founder v2.0 §8 | ADR-0004 |
| Super Admin is a buyer designation; provider administration is separate | Founder v2.0 §7 | ADR-0003 |
| Founder approval defaults and presets; no invented thresholds | Founder v2.0 §6 | ADR-0006 |
| Business model is configuration; GC has Market Rate Intelligence and Negotiation off | Founder v2.0 §3, §9 | ADR-0007 |
| Record payments only | Founder v2.0 §5 | ADR-0008 |
| Simulated integrations visibly marked | Founder v2.0 §10 | ADR-0009 |
| Modular monolith; 38-module baseline; capabilities separately licensable | Founder v2.0 §9 | ADR-0010 |
| Execution brief (now founder v2.0) is the baseline in place of a separate PRD | Founder v2.0 §4 | — |
| No frontend reconstruction from screenshots; backend first | Founder v2.0 §11, §18 | ADR-0011 |
| AI at five points; never approves, awards, commits or pays | Founder v2.0 §10 | ai-architecture |
