# Approval matrix (founder reference defaults)

All values are **defaults** a company can edit in Approval Workflow Setup (JM p.2, p.11).
Amounts are band limits on *landed value excluding GST* (screenshot 04 label "Landed value
up to (₹)"). "Up to X" includes X. L = lakh (₹1,00,000); Cr = crore (₹1,00,00,000).

Sources: **JM** journey PDF p.2–3; **02a** registration wizard step 1; **03** Organisation
Setup presets; **04** Approval Workflow Setup; **17a** Approval Workflow settings.

## 1. Requisition approval (before RFQ)

Primary source JM p.2–3. Matches 02a except for role names (see §5).

| Preset (JM label "Company size", see C1) | Value | Chain (in order, names as in JM) |
|---|---|---|
| Simple | Any | Project Manager (Engineering Head in a manufacturer) |
| Small | ≤ ₹1 L | Procurement Manager |
| Small | > ₹1 L | Procurement Manager → Finance → Super Admin |
| Mid-size | ≤ ₹10 L | Procurement Manager → Finance |
| Mid-size | > ₹10 L | Procurement Manager → Finance → CEO |
| Large | ≤ ₹2 L | Procurement Manager |
| Large | > ₹2 L to ₹25 L | Department Head → Procurement Manager → Finance |
| Large | > ₹25 L to ₹5 Cr | Department Head → Procurement Manager → Finance → CEO |
| Large | > ₹5 Cr | Department Head → Procurement Manager → Finance → CEO → Super Admin |

What the requisition's status becomes after the last approval (Approved and/or Submitted)
is open (C7, D17c). 02a adds "Procurement Officer releases order" at the end of every
chain; this describes the downstream RFQ/order step, not an approval step.

## 2. Vendor award / order approval (after quotations, before PO)

JM p.3 states only: a large company adds Project Manager above ₹50 L and Super Admin above
₹2 Cr. The ladders below are **transcribed verbatim** from the Organisation Setup screen.

**Primary source:** screenshot `03-org-setup.jpg` (Screen Flow node "Org Setup and
Rules"; the same image is embedded on JM p.11). Enlarged 2× for reading.
**Cross-checks:** `02a-company-wizard-1-size.jpg` (JM p.8, "Award / PO approval" blocks),
`04-approval-workflow-setup.jpg` (JM p.12, tab "2 · Vendor award approval"),
`17a-approval-settings.jpg` (JM p.30).

**Identification caveat:** screenshot 03 does not label which ladder its bands belong to.
They are taken to be the award/order ladder because (a) the Small, Mid-size and Large
values are identical to the blocks headed "Award / PO approval" in 02a, (b) the Simple
values are identical to the "Vendor award approval" tab in 04 and to 17a, and (c) the
Simple card describes "Finance / CEO approve only at the end by value, then the order is
released". This identification needs founder confirmation (D17d).

Notation: "≤ X" = "up to X" on screen; "> X" = "above X". Role names exactly as displayed.

### 2.1 Simple flow (recommended) — screenshot 03, card 1

| Band | Value on screen | Chain on screen | Readability | Cross-check |
|---|---|---|---|---|
| 1 | up to ₹5.00 L | Procurement Manager | clear | 04 band 1 ✓, 17a band 1 ✓ |
| 2 | up to ₹25.00 L | Procurement Manager → Accounts / Finance | clear | 04 band 2 ✓, 17a band 2 ✓ |
| 3 | above ₹25.00 L | Procurement Manager → Accounts / Finance → CEO | clear | 17a ✓; **04 shows Engineer-in-charge as step 3** (conflict C4) |

Card footer: "Min quotations 2 · stock guard warn · match tolerance ±2% · all modules on".

### 2.2 Small business — screenshot 03, card 2

| Band | Value on screen | Chain on screen | Readability | Cross-check |
|---|---|---|---|---|
| 1 | up to ₹5.00 L | Procurement Manager | clear | 02a "Small company" ✓ |
| 2 | above ₹5.00 L | Procurement Manager → Super Admin | clear | 02a ✓ |

Card footer: "Min quotations 2 · stock guard warn · match tolerance ±5% · 7 modules hidden
(less clutter)".

### 2.3 Mid-size company — screenshot 03, card 3

| Band | Value on screen | Chain on screen | Readability | Cross-check |
|---|---|---|---|---|
| 1 | up to ₹10.00 L | Engineering Head → Procurement Manager | clear | 02a "Medium company" ✓ |
| 2 | up to ₹50.00 L | Engineering Head → Procurement Manager → Accounts / Finance → Project Manager | clear | 02a ✓ |
| 3 | above ₹50.00 L | Engineering Head → Procurement Manager → Accounts / Finance → Project Manager → Super Admin | clear | 02a ✓ |

Card footer: "Min quotations 3 · stock guard block · match tolerance ±2% · all modules on".

### 2.4 Large enterprise — screenshot 03, card 4 (lower edge of image)

| Band | Value on screen | Chain on screen | Readability | Cross-check |
|---|---|---|---|---|
| 1 | up to ₹2.00 L | Engineer-in-charge → Procurement Manager | clear | 02a shows "up to ₹2.00 L → Engineer-in-charge → Procurement …" then is cut off |
| 2 | up to ₹10.00 L | Engineer-in-charge → Engineering Head → Procurement Manager | clear | not visible in 02a |
| 3 | up to ₹50.00 L | Engineer-in-charge → Engineering Head → Procurement Manager → Accounts / Finance | clear | not visible in 02a |
| 4 | up to ₹2.00 Cr | Engineer-in-charge → Engineering Head → Procurement Manager → Accounts / Finance → Project Manager | clear (last line of image) | consistent with JM p.3 "adds Project Manager above ₹50 L" |
| 5+ | **UNREADABLE — not in image** | **UNREADABLE — not in image** | the card continues below the screenshot's bottom edge | JM p.3 says Super Admin is added above ₹2 Cr but does not state the band's chain or whether further bands exist |

Card footer (min quotations, stock guard, tolerance, modules): **UNREADABLE — not in
image.** JM p.10 gives "Large: 3 quotes, block, ±1%"; the modules setting is not stated
anywhere.

**Seed-data rule:** the Large ladder is seeded with bands 1–4 only and flagged
`incomplete_reference = true`. No band above ₹2 Cr is created until the founder confirms
it (D17). An organisation applying the Large preset is shown that the top band must be
completed before award approvals above ₹2 Cr can be submitted.

## 3. Payment approval (before payment)

JM p.3 and SF node "payappr": "In the reference app's default flow, up to 5 lakh rupees
needs the Super Admin and anything above needs the Super Admin and the CEO."

| Value | Chain |
|---|---|
| ≤ ₹5 L | Super Admin |
| > ₹5 L | Super Admin → CEO |

Then Accounts/Finance releases payment and records the UTR (screen 4, 18). A GST hold or an
unresolved 3-way mismatch blocks approval.

**Gap G2:** whether payment ladders differ by preset. Only one default is documented; it is
applied to all presets until confirmed.

## 4. Organisation rule presets

From screenshot 03, matching JM p.10. These are **rule presets**, a separate concept from the
wizard's company-size classification (C1).

| Preset | Min. quotations | Stock guard | 3-way match tolerance | Optional modules | Suits |
|---|---:|---|---:|---|---|
| Simple flow (recommended) | 2 | Warn | ±2% | All on (12 of 12) | Lowest friction: PM/Engineering approves requisition, Procurement runs RFQ and negotiation, Finance/CEO approve at the end by value |
| Small business | 2 | Warn | ±5% | 7 hidden | Owner-managed, 1–3 sites, small purchase team |
| Mid-size company | 3 | Block | ±2% | All on | Growing contractor/plant, several projects, separate finance and engineering |
| Large enterprise | 3 (JM p.10) | Block (JM p.10) | ±1% (JM p.10) | **unreadable / not stated** | Multi-project, multi-site, layered governance |

Rules every preset can change (screen 3): minimum quotations (fewer requires written
justification); 3-way tolerance; reason required for non-L1 award; GST hold; optional
modules; designation names.

**Gap G3:** which 7 modules the Small preset hides; Large preset's module setting.

## 5. Conflicts and gaps found in the sources

| # | Issue | Sources | Handling |
|---|---|---|---|
| C1 | **Company size and rule preset are different concepts in the reference.** The wizard classifies *company size* from employee count into three values (Small ≤~50, Medium ~50–500, Large 500+). Organisation Setup offers four *rule presets* (Simple flow (recommended), Small business, Mid-size company, Large enterprise). JM p.2 labels its requisition table "Company size" but uses the four preset names. | 02a, 03, JM p.2 | Model as two separate fields: `company_size` (wizard classification) and `rule_preset` (which approval bands, rules and modules are applied). The reference's suggested mapping (Small→Small business, Medium→Mid-size company, Large→Large enterprise; Simple selectable at any size) is recorded as **open decision D16**, not implemented as an identity. |
| C2 | **Designation, system role and approval authority are separate in the reference.** 02c shows a person with designation "Director – Projects" and system role "Super Admin". 02a's chains name "CMD" and "Finance Officer", which are designations, not system roles; JM p.2–3 names "Super Admin" and "Finance" in the same positions. | 02a, 02c, JM p.2–3 | Keep three concepts: organisational **designation** (free title), **system role** (one of the 13), **approval authority** (what a chain step targets). No direct CMD → Super Admin mapping. Proposed mapping recorded for founder confirmation as **D32**. |
| C3 | Simple preset: requisition ladder (JM: Any → Project Manager) differs from the bands on screenshot 03. | JM p.2 vs 03 | Not a conflict once 03 is read as the award ladder; depends on D17d. |
| C4 | Simple award band 3: CEO (03, 17a) vs Engineer-in-charge (04). | 03, 17a vs 04 | Seed from 03/17a; record 04 as likely edited demo data. **Confirm (D17e).** |
| C5 | Large award band above ₹2 Cr is not in the image. | 03 vs JM p.3 | **Not invented.** Seeded incomplete; founder to supply (D17). |
| C6 | Super Admin both administers and approves. | all | Buyer Super Admin is kept; provider Platform Administrator is separate (ADR-0003, approved). |
| C7 | **Requisition statuses.** JM p.5: Draft, Awaiting Approval, Submitted (+ Rejected, Clarification). Founder brief v2.0 §5 adds Approved. Screen 12's pipeline strip shows Awaiting Approval then Submitted; its table shows live labels such as "Awaiting Procurement Manager". | JM p.5, SC 12, founder §5 | **Not merged.** All six statuses are preserved as distinct values; whether Approved and Submitted are different moments is **open decision D17c**. The approval engine reports the approval outcome; the requisitions module owns the requisition status, so the mapping can be fixed later without changing the engine. |
| G2 | Payment ladder per preset is not documented. | JM p.3 | One documented default; per-preset values open (D17b). |
| G3 | Which 12 modules are optional; which 7 the Small preset hides; Large module setting. | 03 | Open (D20). |

## 6. Engine rules (apply to all three ladders)

From screens 4, 12 and 17:

1. Up to 8 bands per ladder; limits strictly rising; last band open-ended.
2. Company default plus optional per-project override; "revert to company default".
3. Chain is sequential, in the order shown.
4. The requester's own role is skipped.
5. Changes apply to new requests only; in-flight requests keep their snapshotted chain.
6. A step defined "of the project" (Project Manager, Engineer-in-charge) can only be
   actioned by the person assigned to that project in Project Teams.
7. Actions: Approve, Reject, Clarify; requester Responds and resubmits. Reject and Clarify
   return the item to the requester.
8. Every step records person, timestamp and comment.

Proposed additions needing confirmation: one person may not approve two consecutive steps
even if they hold both roles (D18); no delegation in the first release (D19).
