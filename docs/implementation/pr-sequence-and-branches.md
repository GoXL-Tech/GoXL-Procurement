# PR sequence and branch strategy

Status: updated 5 Dec 2026 for the three-person screen split (ADR-0017,
`docs/implementation/team-task-split.pdf`). Owners are in `ownership-register.md`.

## Current state (checked 8 Dec 2026)

- **`main` is current**, at `53f548a` (PR #61, the cross-tenant event piece of 7 Dec).
  Branch from `main`.
- **Platform built** (15): core, organisations, audit, entitlements, jobs, identity,
  onboarding, access, documents, projects, project_teams, history, notifications,
  **relay**, **`ai_gateway`** (8 Dec) and Aarya's **approval engine** (`workflow`: three
  ladders, amount bands, inbox, presets, holds, events).
- **Modules built** (13): `capex`, `inventory`, `materials`, `payables`,
  **`purchase_orders`**, **`quotations`**, `reporting`, `requisitions`, `rfq`,
  `service_orders`, `services`, `vendor_portal`, `vendors`.
- **Health:** 1044 tests pass against a freshly built database (979 on 5 Dec, plus the
  cross-tenant event piece and Y5); ruff and `mypy --strict` clean over 179 source files;
  CI `check` green.
- **The event relay works end to end.** Consumers register with
  `@on(event_type, version=..., consumer=..., capability=...)`, and the
  approve → relay → settle chain is exercised by `requisitions`, `quotations` and
  `purchase_orders`. A scheduled worker to call `drain()` in production is still a
  deployment decision.
- **A vendor's action now reaches the buying company's event stream** (7 Dec, ADR-0018).
  It could not before: a vendor tenant session cannot publish an outbox event or notify
  into the *buyer's* organisation under forced RLS, so `quotations.quote_submitted` went
  unpublished and BR-402's "tell the buyer the vendor acknowledged" half was unsendable.
  Core migration 0003 adds one `SECURITY DEFINER` function, `outbox_publish_on_behalf`,
  whose guard is a **missing grant**: the application role serves every request — a
  vendor's included — and may not call it, so only another `SECURITY DEFINER` function
  written in a migration can. Neither RLS rule is widened, and the notice itself is still
  written on the buyer's side by a relay handler.

## Order (by screen owner, after the 26 Nov split)

Three people now work in parallel. The only hard ordering left is between modules that
depend on each other.

### Ayush

| Step | Branch label | Contents | Blocked by |
|---|---|---|---|
| ~~Y1~~ | ~~`users-and-access`~~ | ~~List users; invite a user.~~ **Done 30 Nov 2026**: `GET/POST /access/users`, resend link, roles and scopes at creation. | — |
| ~~Y2~~ | ~~`org-chart`~~ | ~~Org chart (wizard step 3).~~ **Done 4 Dec 2026.** | — |
| ~~Y3~~ | ~~`org-setup-gaps`~~ | ~~Stock guard "off", the CAPEX rule, modules on/off, renaming designations.~~ **Done 4 Dec 2026.** | — |
| ~~Y4~~ | ~~`projects`~~ | ~~`projects` platform module.~~ **Done 30 Nov 2026**: projects, departments, teams, scoped visibility, events. Savitri's **Project Teams** is unblocked (she builds on `projects.public`). | — |
| ~~Y5~~ | ~~`ai-gateway`~~ | ~~`ai_gateway` platform module and the deterministic parsing library.~~ **Done 8 Dec 2026**: the capability registry (five named, versioned capabilities, each gated on the *asking* module's licence), `submit` / `run` / `result` / `usage` with a provenance row per ask, schema validation of whatever a provider returns, append-only results, read-only endpoints, and the parsing library (`read_table` re-exported from `app.core.sheets`, plus PDF, .docx and sheet text with every fragment numbered). **No provider produces values**: `none` and `simulated` are the only adapters, the simulated one returns nothing unless `GOXL_AI_FIXTURES` is on, and production refuses both — choosing a paid provider is **D24** and needs approval. So the three half-finished screens are **unblocked in plumbing, not in output**: each consumer (capex tender reading, quotations comparison advice, rfq vendor matching) is its own piece of work with its own review-and-accept flow, and until D24 every one of them shows the manual path. What drives `run` in a deployment is the same open decision as the relay's `drain()`. Accuracy measurement against a labelled set is still M11. | — |
| ~~Y0~~ | ~~`relay`~~ | ~~Outbox relay and idempotent consumer framework.~~ **Done 30 Nov 2026.** | — |
| ~~Y6~~ | ~~`capex`~~ | ~~CAPEX drafts, BOQ import, **Project & CAPEX Setup**.~~ **Done 4 Dec 2026**: all four steps and one atomic create. **Tender reading was wired on 8 Dec (Y7, in this module)**; the calendar and the Material Master write-back are open. | — |
| ~~Y7~~ | ~~`tender-plan`~~ | ~~Tender documents and extraction review. **Tender & Project Plan**.~~ **Done 8 Dec 2026**, and built **inside `capex`** rather than as a module of its own: the tender file's purpose, the file and the capability that reads it are already capex's (`tender.extract_conditions.v1` is gated on `capex.setup`, and `documents.public.read_bytes` serves only the owning module), so a separate module would have split the register or forced Y5's gate to change. Two tables (`capex_tender_documents`, `capex_tender_conditions`), nine routes, and **the first consumer of `ai_gateway`**: `extract` submits and runs the capability over the registered tender files and records whatever comes back as **pending** suggestions — nothing accepts one but a person, a correction keeps the model's own wording in `ai_text`, and an AI suggestion is rejected, never deleted. `risk` stays empty until a person rates it. With no provider approved (**D24**) a reading produces nothing and says to type the conditions in, which is the required behaviour. **The third tab is deliberately not built**: the procurement bar chart needs lead times (**BRG-C1**) and a release-RFQ-by rule (**BRG-C3**), both unanswered, and the schedule is screen 6 — `overview` names it as absent instead of drawing invented numbers. Who may settle a clause is new open question **O-10**. | Y4, ~~Y5~~, `documents` (built) |
| ~~Y8~~ | ~~`requisitions`~~ | ~~**Material Requisitions**.~~ **Done 4 Dec 2026**: material and small-store requisitions, the approved-quantity check, approval through the engine and the decision back through the relay. Service requisitions open (O-7); the stock guard waits on Inventory & Assets. | — |
| ~~Y9~~ | ~~`rfq`~~ | ~~**RFQ Management**.~~ **Done 4 Dec 2026**: queue, counts, create from an approved requisition, two-vendor rule, eligibility re-checked at release, the Manager/Officer release rule, chase and close. Quotes are Y10. | — |
| ~~Y10~~ | ~~`quotations`~~ | ~~Quote intake and **AI Quotation Comparison**.~~ **Done 5 Dec 2026**: the vendor's quote through the portal, BR-304 sealing until the deadline, the landed-rate comparison and BR-305 ranking, BR-306 flags, the award with a non-L1 reason and the `order` ladder through the relay. The **AI recommendation is absent, not invented**: Y5 is in since 8 Dec, so the gateway exists, but no provider is approved (D24), so the comparison still serves `recommendation: null` rather than an empty box dressed as advice. `quotations.quote_submitted` is published from 7 Dec (ADR-0018), with no commercial terms in the payload; who should be told a quote arrived is **O-8**. | — |
| ~~Y11~~ | ~~`purchase-orders`~~ | ~~Purchase orders — Ayush's half of the shared screen.~~ **Done 5 Dec 2026**: one PO per approved award, issued by the relay when the `order` ladder approves (idempotent on the award), BR-401 numbering `PO-<year>-<0001>`, copied terms and the delivery due date, the print view, cancel with a reason, and the vendor's list / acknowledge / dispatch through the portal. `received_quantity` and `call_off_id` are served as `null` and named in `not_available` — they are Aarya's half. Three rules are open (see the module spec): whether a revised PO returns to the `order` ladder and from what value, who closes a PO and on what, and whether to hold a PO when a vendor is suspended between award and approval. **BR-402's notice to the buyer was added 7 Dec** (ADR-0018). | — |
| ~~Y12~~ | ~~`analytics`~~ | ~~**Dashboard** and **CEO Summary**.~~ **Done 9 Dec 2026.** A module that **owns no table and depends on nothing**: its dozen readers are registered at start-up by `wire_analytics` from whatever the installation has, because hard-depending on every module it can show would make a dashboard licence a licence for everything. Four named views as the prototype has them, the designation-to-view map copied from its own `viewOf`, and the figures read live from each owner's `public` — `capex` plans and the new `capex.tender_risk_counts`, requisitions, RFQs against the company's own minimum quotations, and the new `purchase_orders.committed` (per project and per month, which Projects & Budget and Department Views also needed). The CEO Summary's "AI summary (simulated)" card is served as **deterministic sentences** labelled as such, and a sentence whose figure is missing is not written. Fourteen figures the prototype draws are **named absent with a reason** instead of zeroed; `pending_approvals` needs `workflow` to publish a summary — new open question **O-11**. | most of the above — they read everyone's numbers |

| Y13 | `planner` | **AI Procurement Planner** (screen 6), taken from the later pool on 29 Dec 2026. Owns the plan rows and the nudges; depends on nothing. Built because the two rules it waited on were answered on 11 Dec: the vendor supplies the lead time (BRG-C1) and the company's Super Admin sets the release-by head-start (BRG-C3). No AI: the suggestion column is named absent until a provider is approved (D24), and the nudge is deterministic. | — |
| Y14 | `procurement_assistant` | **AI Procurement Assistant**, the part that needs no AI provider, taken from the later pool on 29 Dec 2026. Owns the conversations; depends on nothing. Answers twelve questions by rule, each read through the asker's own licence, permission and projects. Free-form questions wait on D24. | — |

**Ayush's list is finished.** Y7 went in on 8 Dec — where the AI gateway first meets a
person, the extraction review — and Y12 on 9 Dec. Y12 came last because it reads
everyone's numbers, and the sources that are still Aarya's (delivery / GRN, invoices) are
named as absent on the screen; each one she finishes becomes a panel there with no change
to `analytics`.

Two screens still wait on a **decision, not on code**: the AI quotation recommendation and
AI vendor ranking in RFQ can both be wired to `ai_gateway.public`, but with no provider
approved (D24) either would show "enter the values by hand". Tender reading *is* wired now,
because that screen needs the review flow and the hand-entry path whether or not a provider
ever answers; the other two would buy a code path nobody can see working.

### Aarya
Vendor fields, the contractor kind, the **approval engine**, `payables`, `service_orders`,
`inventory` and `reporting` are done. Next: Receive Material, the delivery / GRN /
invoices half of the shared purchase-order screen — **now unblocked, because
`purchase_orders.public` is on `main`** — purchase invoices and GST verification part 2,
bulk orders and call-offs, and analytics and reports.

### Savitri
Material Master, Service Master (categories must match the 15 product and 12 service vendor
categories), Notification Center, and Project Teams once Ayush's `projects` module is in.

### Later pool
Empty: every screen in it has been taken (Market Rate Intelligence 8 Dec, Negotiation & Auction
25 Dec, AI Procurement Planner and AI Procurement Assistant 29 Dec 2026).

## Branches
- **Naming:** `claude/<name>-<label>-<slug>`, e.g. `claude/ayush-y4-projects`,
  `claude/aarya-approval-engine`, `claude/savitri-material-master`.
- **Base:** start from `main`. If the work depends on something not yet merged, start from
  that branch and target its PR; GitHub retargets to `main` when the base merges.
- **Updating:** merge the base into the head. No rebase or force-push on a branch with an
  open PR, or on one someone else uses.
- **Never** commit to another person's branch, and never change another person's screens.
  Cross-screen needs go through the owning module's `public` interface or a request to its
  owner.
- **Shared files** (`backend/app/main.py`, `backend/alembic.ini`, the test harness,
  architecture docs): one-line, owner-scoped changes; conflicts resolved by Ayush as
  coordinator.
- **Merge into `main`**, not into a session branch — see the current-state note above.

## Every PR
Area report (scope, modules, database, security, acceptance tests) in the description;
ruff, mypy --strict, the full suite, and the boundary and tenant-isolation tests run and
reported; CI result reported from GitHub; registers updated when a decision or gap is
touched.
