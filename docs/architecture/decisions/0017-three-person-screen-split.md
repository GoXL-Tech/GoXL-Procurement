# ADR-0017: Three-person split, by screen

**Status:** Accepted (26 Nov 2026). Supersedes decision 1 of ADR-0015 (two workstreams) and
the unassigned-module decision of 25 Nov 2026 (BRG-O1).

**Source:** Team Task Split, 26 Nov 2026 — `docs/implementation/team-task-split.pdf`.

## Context
ADR-0015 divided the work into two workstreams by **module**: Ayush took projects through
purchase orders, Aarya took vendors through finance. On 25 Nov everything still unassigned
was given to Aarya. A third developer, Savitri, has since joined, and the team found that
"who owns which module" did not answer the question people actually asked each morning,
which is **which screen am I building right now**.

## Decision
1. **Work is divided by screen, not by module.** The 35 screens are split: Ayush 13, Aarya
   13, Savitri 4, and 4 kept for later; Ayush and Aarya each also take one half of the
   shared purchase-order screen. The table is in
   `docs/implementation/ownership-register.md` §1.
2. **Module ownership follows the screens.** Where a module serves one person's screens,
   that person owns it. Changes from ADR-0015: `materials` and `services` move from Ayush
   to Savitri; a new `notifications` module is Savitri's; the org chart moves from Aarya
   back to Ayush; `analytics` (Dashboard, CEO Summary) is Ayush's while `reporting`
   (Analytics & Reports, Past Data & Forecast) is Aarya's.
3. **The 4 hardest screens are deferred, not assigned**: AI Procurement Planner, Market
   Rate Intelligence, Negotiation & Auction, AI Procurement Assistant. They sit on top of
   the main buying flow, so the system works without them. Whoever is free picks one up.
   Two of them came from each of Ayush's and Aarya's earlier lists, which is why both still
   have exactly 13.
4. **The platform base stays shared.** Login, permissions, history log and file storage may
   be changed by anyone, in small separate commits, telling the others. Ayush continues to
   coordinate module boundaries and integration contracts.
5. **Nobody changes another person's screens.** Cross-screen needs go through the owning
   module's `public` interface or a request to its owner. The automated boundary checks
   stay in force.
6. **Back end first, for every screen.** The front end is connected only after the back end
   is complete and checked (confirms the decision of 25 Nov).

## Consequences
- ADR-0015's decisions 2–5 stand: `materials` and `services` remain separate optional
  modules, `projects` / `documents` / `ai_gateway` remain platform modules, cross-workstream
  integration stays on the X1–X8 contracts, and ungiven business rules stay unimplemented.
- `capex` hard-depends on `materials` and `services`, which now have a different owner, so
  the contract between them has to be published before Project & CAPEX Setup can be built
  (open question O-3 in the register).
- Project members live in Ayush's `projects` module while the Project Teams screen is
  Savitri's, so one of the two must be given a published interface (O-2).
- "Site Purchases", assigned to Aarya on 25 Nov, is not among the 35 screens and currently
  has no owner (O-1).
- The roadmap's phase order is unchanged; only who builds each piece has changed.
