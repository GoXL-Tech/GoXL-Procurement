# Approval matrix (founder reference defaults)

All values are **defaults** a company can edit in Approval Workflow Setup (JM p.2, p.11).
Amounts are band limits on *landed value excluding GST* (screenshot 04 label "Landed value
up to (₹)"). "Up to X" includes X. L = lakh (₹1,00,000); Cr = crore (₹1,00,00,000).

Sources: **JM** journey PDF p.2–3; **02a** registration wizard step 1; **03** Organisation
Setup presets; **04** Approval Workflow Setup; **17a** Approval Workflow settings.

## 1. Requisition approval (before RFQ)

Primary source JM p.2–3. Matches 02a except for role names (see §5).

| Preset | Value | Chain (in order) |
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

After the last approval the requisition is Submitted to procurement; 02a adds "Procurement
Officer releases order" at the end of every chain, which describes the downstream RFQ step,
not an approval.

## 2. Vendor award / order approval (after quotations, before PO)

JM p.3 gives only two facts: a large company adds Project Manager above ₹50 L and Super
Admin above ₹2 Cr. **The full ladders are on screenshot 03** (Organisation Setup presets)
and agree with 02a and with those two facts. They are transcribed here — not invented.

| Preset | Value | Chain (in order) | Source |
|---|---|---|---|
| Simple | ≤ ₹5 L | Procurement Manager | 03, 04, 17a |
| Simple | > ₹5 L to ₹25 L | Procurement Manager → Accounts/Finance | 03, 04, 17a |
| Simple | > ₹25 L | Procurement Manager → Accounts/Finance → CEO | 03, 17a (04 differs — §5 C4) |
| Small | ≤ ₹5 L | Procurement Manager | 03, 02a |
| Small | > ₹5 L | Procurement Manager → Super Admin | 03, 02a |
| Mid-size | ≤ ₹10 L | Engineering Head → Procurement Manager | 03, 02a |
| Mid-size | > ₹10 L to ₹50 L | Engineering Head → Procurement Manager → Accounts/Finance → Project Manager | 03, 02a |
| Mid-size | > ₹50 L | Engineering Head → Procurement Manager → Accounts/Finance → Project Manager → Super Admin | 03, 02a |
| Large | ≤ ₹2 L | Engineer-in-charge → Procurement Manager | 03, 02a |
| Large | > ₹2 L to ₹10 L | Engineer-in-charge → Engineering Head → Procurement Manager | 03 |
| Large | > ₹10 L to ₹50 L | Engineer-in-charge → Engineering Head → Procurement Manager → Accounts/Finance | 03 |
| Large | > ₹50 L to ₹2 Cr | Engineer-in-charge → Engineering Head → Procurement Manager → Accounts/Finance → Project Manager | 03 |
| Large | > ₹2 Cr | *above chain* → Super Admin | JM p.3 only — **the band is cut off in screenshot 03; chain inferred from JM's sentence. Needs confirmation (gap G1).** |

Final approval generates the PO automatically (screen 17).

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

## 4. Organisation presets — rules

From screenshot 03, matching JM p.10.

| Preset | Min. quotations | Stock guard | 3-way match tolerance | Optional modules | Suits |
|---|---:|---|---:|---|---|
| Simple flow (recommended) | 2 | Warn | ±2% | All on (12 of 12) | Lowest friction: PM/Engineering approves requisition, Procurement runs RFQ and negotiation, Finance/CEO approve at the end by value |
| Small business | 2 | Warn | ±5% | 7 hidden | Owner-managed, 1–3 sites, small purchase team |
| Mid-size company | 3 | Block | ±2% | All on | Growing contractor/plant, several projects, separate finance and engineering |
| Large enterprise | 3 | Block | ±1% | Not visible in screenshot | Multi-project, multi-site, layered governance |

Rules every preset can change (screen 3): minimum quotations (fewer requires written
justification); 3-way tolerance; reason required for non-L1 award; GST hold; optional
modules; designation names.

**Gap G3:** which 7 modules the Small preset hides; Large preset's module setting.

## 5. Conflicts found in the sources

| # | Conflict | Sources | Proposed resolution |
|---|---|---|---|
| C1 | **Size model.** Wizard offers 3 sizes (Small ≤~50, Medium ~50–500, Large 500+); Organisation Setup offers 4 presets (Simple, Small, Mid-size, Large). The founder brief v2.0 lists 4. | 02a vs 03, JM p.2 | Four presets. The wizard's employee count suggests Small / Mid-size / Large; Simple is offered as a selectable "recommended" preset regardless of size, as screen 03 labels it. **Confirm.** |
| C2 | **"CMD" and "Finance Officer"** appear in 02a's chains but are not among the 13 designations. JM uses "Super Admin" and "Finance" in the same positions. | 02a vs JM p.2–3 | Follow JM: CMD → Super Admin; Finance Officer → Accounts/Finance. Designation *names* are renameable (screen 3), so a company can call its Super Admin "CMD". |
| C3 | **Simple preset requisition chain** is "Any → Project Manager" (JM) but 03 shows Simple with value bands ₹5 L / ₹25 L. | JM p.2 vs 03 | Not a conflict: 03 shows the *award* ladder; JM shows the *requisition* ladder. Recorded so it is not misread later. |
| C4 | **Simple award band 3** is PM → Finance → CEO in 03 and 17a, but PM → Finance → Engineer-in-charge in 04. | 03, 17a vs 04 | 04 is demo data edited during the walkthrough. Use 03/17a. |
| C5 | **Large award top band** (> ₹2 Cr) is cut off in 03. | 03 vs JM p.3 | Use JM: add Super Admin. **Confirm (G1).** |
| C6 | **Super Admin as business approver.** The reference's Super Admin both administers the system and approves money. | all | Keep Super Admin as the buyer designation in chains (founder requires the 13 designations). Provider administration is a separate Platform Administrator (ADR-0003). |
| C7 | **"Submitted" vs "Approved".** JM's requisition lifecycle is Draft → Awaiting Approval → Submitted; the founder brief v2.0 lists Approved as well. | JM p.5 vs brief §5 | In the reference, Submitted means "fully approved and in the procurement queue". Store `APPROVED` internally; display the reference label "Submitted". **Confirm.** |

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
