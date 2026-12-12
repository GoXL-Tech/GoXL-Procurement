# Founder answers — 11 December 2026

Fifteen questions were put to the founder on the one-page sheet of 9 Dec 2026 (the open
items from the decision, business-rule, permission and ownership registers). These are the
answers, as reported by Ayush on 11 Dec 2026. Each register row now points here.

**How to read this.** An answer is written below exactly as far as it was given. Where it
settles the question, the row says **Settled**. Where it answers the question but leaves
one thing that must be known before code can be written, the row says **Partly**, and the
missing line is stated as a single question — not filled in with a guess. Three questions
still have no answer at all and are listed at the end.

---

## Settled

| Ref | Question | The founder's answer |
|---|---|---|
| **D24** (part) | Which AI provider? | **Claude (Anthropic API).** A Claude API key will be supplied. |
| **O-9** | Who may spend the AI budget, and who sees the bill? | **The Super Admin**, for both. |
| **BRG-C1** | Where does an item's lead time come from? | **The vendor fills it in.** Later, the system predicts a lead time from the history it has accumulated. |
| **BRG-C3** | How is the "order by" date worked out? | **The company's own Super Admin sets it** — it is a setting of the institution, not a figure fixed by the product. |
| **O-10 / BRG-T4** | Who may accept, correct or reject a tender clause? | **The Super Admin.** This replaces the instruction of 8 Dec 2026, which gave it to all eight roles that can open the screen. |
| **BRG-T5** | Who calls a clause risky — a person or the system? | **AI.** It reads the tender document and rates the clause. |
| **PO-1** | Can a PO be revised? | **Yes.** An amendment goes to the approval section and is checked by the **Super Admin**. |
| **PO-2** | Who closes a PO? | **The head of the company for that kind of work**: the **Project Manager** in a service business, the **Procurement Manager** in a materials or manufacturing business. |
| **PO-3** | Vendor suspended after the award but before approval? | **Nothing may be issued.** A suspended vendor cannot be issued anything. |
| **O-11** | Should every person's home page show the approvals waiting on them? | **Yes.** |
| **BRG-P5** (part) | Do we offer ready-made demo projects? | **Yes** — demo data will be added, and the platform will also carry a **user guide**, a **setup journey** and an **FAQ** section. |
| **BRG-P4** | Column names for the Project and Departments sheets of the setup workbook? | **Not needed as a workbook**: that data is entered in the **project setup section** (the wizard), which is what is built today. |

## Partly — one line still missing

| Ref | What was answered | What is still needed |
|---|---|---|
| **D24** | The provider is Claude. | **(a)** The **monthly budget** figure. **(b)** Whether tender documents may **leave India** — the Anthropic API is not India-hosted, and this is the data-residency half of D24 (**BRG-T3**). Neither can be inferred. |
| **D24** (engineering consequence, for the founder to choose) | A Claude API key will be given. | Is it **one GoXL key for the whole platform**, or **one key per customer company**? Today `GOXL_AI_PROVIDER` is a single installation-wide setting, so one key would serve every company — which makes O-9's "the Super Admin spends the budget" a per-company meter the gateway does not yet have. |
| **PO-1** | A revised PO goes back for approval, checked by the Super Admin. | Does the approval cover the **full revised value** or only the **change**? The amount decides which ladder step applies. |
| **PO-2** | The Project Manager or the Procurement Manager closes a PO, by business model. | **On what** may they close it — full delivery received, their own decision, or a short-close with a written reason? |
| **D-16** | Anyone who can raise a request can follow its progress. | That settles the *raiser's* view. Still open: which designations see **every** project rather than only the ones they are assigned to (`projects.view_all`). |
| **BRG-P5** | Demo data, plus a guide / setup journey / FAQ. | How is demo data **kept out of a real customer workspace**? The standing proposal is: only organisations a Platform Administrator flags `demo`, and demo data is never loadable into a live workspace. A yes to that is enough. |
| **BRG-Q2** | Rounding is "managed by the account manager or the highest authority of the company, separately". | This reads as *who owns the figure*, not *how the system rounds*. The arithmetic still needs a yes or no: **nearest paisa, half up, with the remainder on department allocations going to the largest share** — implemented that way on 4 Dec 2026 and living in one file. |

## Not answered

| Ref | Question |
|---|---|
| **O-8** | Who is told that a quotation has arrived, and may the vendor be named before the deadline? (Skipped in this round; quotations stay sealed until the deadline under BR-304, and nobody is notified.) |
| **D25** | Where market reference rates come from. |
| **BRG-P6 / BRG-P7** | What the demo content and the default departments per business model actually contain — now that demo projects are a yes, this is the next thing needed to build one. |

---

## What each answer changes in the code

Nothing below is built yet. It is listed so the size of each answer is visible before it is
picked up.

1. **O-10 narrows an existing default.** `capex.tender.review` is currently granted to eight
   designations (migration `acc_0014`, on the 8 Dec instruction). Making it the Super Admin's
   alone is a new access migration; the Super Admin already holds every company permission by
   rule (ADR-0016), so the migration only removes the eight rows. Existing per-person grants a
   company has made are not touched.
2. **BRG-T5 moves the risk rating to AI**, which the AI rules allow only as a **suggestion**:
   it must be labelled as the model's, a person must be able to change it, and with no
   provider configured the field stays empty rather than defaulting to "low". The screen and
   the CEO Summary count ratings today as human judgements, so both need to say which ratings
   came from the model. It cannot be built before the Claude key is in place (D24).
3. **BRG-C1 + BRG-C3 together unlock the procurement calendar.** The vendor's lead time
   already arrives on a quotation as `delivery_days`; what is missing is storing it per item
   and a company setting, set by the Super Admin, for the release-by rule. The prediction
   ("the system predicts the time in future") needs history nobody has yet, so it comes after.
4. **PO-1, PO-2, PO-3** are three separate pieces of work in `purchase_orders`: a revision
   with its approval, a close action with the right designation per business model, and a
   guard that refuses to issue to a suspended vendor.
5. **O-11** needs `workflow` (Aarya's) to publish an approvals summary and a "waiting for me"
   count; `analytics` already names the figure as absent and will show it the day it exists.
6. **BRG-P5** needs demo content (BRG-P6, BRG-P7) and an isolation rule before anything can be
   shipped; the guide, setup journey and FAQ are a front-end and content job, not a module.
