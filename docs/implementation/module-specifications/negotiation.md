# Negotiation & Reverse Auction (`negotiation`) — screen 16

Owner: **Aarya** (taken from the later pool, 25 Dec 2026). Built 25 Dec 2026.

Sources: `founder-requirements/screen-specifications.md` §16, business rules **BR-304** and
**BR-309 … BR-314**, `role-screen-access.md` (rows "Negotiation & Auction", "Propose a
negotiation", "Technical OK for negotiation", "Procurement OK for negotiation", "Run a
negotiation / auction"), and the reference prototype (`p-negotiation`, `startRound`,
`liveAuction`, the vendor's "Submit revised rate").

Where no document answers a question, the module follows the prototype and the answer is
listed under **Founder questions** with the default that is built. Most defaults are company
settings, so a different answer is a setting, not new code.

## What it does

| Step | Built |
|---|---|
| 1. Shortlist | `GET /negotiations/rfqs/{rfq_id}/suggestion` lists the RFQ's ranked quotes; technically compliant quotes less than 8 % above L1 are pre-selected (prototype). `POST /negotiations` proposes a shortlist of **at least two** quoting vendors (BR-310). Refused when the RFQ is already awarded, has fewer than two quotes, or already has a negotiation. |
| 2. Approvals | `POST /{id}/approve-technical` (Engineering) and `/approve-commercial` (Procurement). The same person cannot give both (as every two-step approval, founder W5). The negotiation opens when both are in. On the **Simple** rule preset both are skipped (prototype "Simple flow"). |
| 3. Rounds | `POST /{id}/rounds`: a **sealed** re-quote or a reverse **auction**, a deadline of 1, 24, 48 or 72 hours, at least two invited shortlisted vendors, and an internal **target note** that no vendor ever sees (BR-311). **One round at a time** (BR-312). A round past its deadline is over by itself; `POST /{id}/rounds/close` closes it early ("End auction now"). |
| 4. Bids (vendor) | `GET /negotiations/me/requests` (the prototype's "Negotiation requests"), `POST /negotiations/me/rounds/{round_id}/bid` ("Submit revised rate"). A revised **basic** rate must be lower than the vendor's current rate, by at least the company's minimum drop. It is costed to a **landed** rate in the database with the vendor's own first-offer freight and other charges, and ranked on that (BR-305). In an auction a vendor sees **only its own rank** ("L2 of 3"), never another rate. |
| 5. Finalise | `POST /{id}/finalise`: the vendor, the final rate (its latest offer, or a lower one agreed and typed in), remarks. The active round is closed. The detail shows the reduction from the first offer and the saving (first landed − final landed) × quantity. Nothing is awarded (BR-309). |
| Cancel | `POST /{id}/cancel` with a reason; a new negotiation may then be proposed. |
| Settings | `GET/PUT /negotiations/settings`: minimum drop per bid (basis points) and last-minute extension (minutes, and the window in which a bid extends the deadline). Defaults 0 and off. Changed by the Super Admin (`negotiation.settings`). |
| Screen data | `GET /negotiations` (list and counts: waiting for approval, open, finalised, negotiated saving), `GET /{id}` (shortlist with the first offer, each round's bid, current rate, reduction, rank; rounds; approvals; the result; what this person may do). |

**Switched off for the general-contractor business model** (BR-314): its profile already
hides the `negotiation` module, so the screen is not there for such a company.

## Who may do what (role defaults, `acc_0023`)

| Permission | Roles (besides the Super Admin, who holds every permission) |
|---|---|
| `negotiation.view` | CEO, Procurement Manager, Procurement Officer, Engineering Head, Accounts & Finance |
| `negotiation.propose` | Procurement Manager, Procurement Officer |
| `negotiation.approve_technical` | Engineering Head |
| `negotiation.approve_commercial` | Procurement Manager |
| `negotiation.run` | Procurement Manager |
| `negotiation.settings` | nobody by default |

Everyone sees only negotiations on RFQs of projects they may see. The internal target is
shown only to people who may propose or run negotiations.

## How a vendor's bid is protected

`org_id` is always the buying company. A vendor never reads these tables: two
`SECURITY DEFINER` functions refuse any context that is not a vendor and narrow to that
vendor themselves.

- `negotiation_requests_for_vendor()` returns the rounds it was invited to, its own current
  rate and, in an auction, its own rank. It never returns the target or another vendor's rate.
- `negotiation_bid_submit()` checks that the vendor is invited, the round is still open and
  before its deadline, and the rate is lower by the minimum drop. It then costs the landed rate
  and applies the last-minute extension.

Bids are append-only (a trigger refuses changes).

## Fairness fixes (QA, 2 Jan 2027)

- **The last-minute extension only ever moves the deadline later** (`neg_0002`). Before, a
  bid inside the window set the deadline to "now + extension", which could end the auction
  early when the extension was shorter than the time left.
- **No award while a negotiation is running.** Quotations refuses the award while the RFQ
  has a negotiation waiting for approval or open; it is made once the negotiation is
  finalised (at the negotiated rate, BR-313) or cancelled. The award and a negotiation
  proposal take the same lock on the RFQ (`rfq.public.hold_award_or_negotiation`), so two
  clicks at the same moment cannot both go through.
- **The two shortlist approvals hold at the same moment too.** Each approval is saved only
  if, at that instant, it is still empty and the other one is not the same person's.
- **No bids once the buying company switches Negotiation off** (or loses the licence): the
  bid is refused with "this round is closed", and the vendor's list shows the round closed.

Smaller problems, fixed the same day (`neg_0003`):

- **One change at a time.** Every change on the buying side (approve, start or close a
  round, finalise, cancel) first holds the negotiation, so two people acting at once get
  a clear refusal, never a server error.
- **A big drop is asked about once more.** A bid more than 20 % below the vendor's current
  rate is refused until it is sent again with `confirm_big_drop` (the portal's tick box),
  because a bid can never be taken back (founder question 9).
- **A repeated bid is answered plainly.** The same bid sent again (a second click, or a
  retry after the reply was lost) answers 200 with `already_received: true` and stores
  nothing.
- **Ties.** At the same landed rate, the vendor that reached it first ranks higher, for the
  buyer and in the vendor's own rank; vendors still on the same first offer share it
  (founder question 10).
- **Exact times.** The deadline check, the bid's stamp, the extension and a manual close
  use the real clock, so no bid is ever stamped after the close or the deadline.
- **The audit trail.** The buying company's log now has every bid
  (`negotiation.bid_submitted`, with the vendor), every extension
  (`negotiation.round_extended`, old and new deadline) and every round that ran out by
  itself (`negotiation.round_expired`, written when the negotiation is next read). The
  vendor's own log has its bids too.
- **The list** reads the same number of queries however many negotiations there are.
- **The portal** updates an open round every 15 seconds (never while a bid is being
  typed); the target box is labelled "Internal target (vendors never see this)".

## Tables (`neg_0001`, forced RLS on `org_id`)

`negotiations` (one live per RFQ), `negotiation_vendors` (the shortlist with each first
offer), `negotiation_rounds` (one open per negotiation), `negotiation_bids` (append-only),
`negotiation_settings` (the company's auction rules), `negotiation_round_extensions`
(`neg_0003`).

## For other modules

| What | Who uses it |
|---|---|
| `negotiation.public.negotiated_rates(db, rfq_id)` — the finalised result: the chosen vendor and every shortlisted vendor's negotiated basic and landed rate | **Quotations (Ayush)**: redo the comparison and the award with these rates (BR-313) |
| `negotiation.public.in_negotiation(db, rfq_id)` | **RFQ (Ayush)**: show the "Negotiation" stage; Analytics & Reports counts it in the funnel |
| `negotiation.public.vendor_requests(db)` | Vendor Portal: the dashboard's "Negotiation requests" box and "Revised rate requested" tasks |
| Event `negotiation.shortlist_proposed` | **Notification Center (Savitri)**: tell the Engineering and Procurement approvers |
| Event `negotiation.round_started` (invited vendors, kind, deadline; no rate, no target) | **Notification Center (Savitri)**: tell the invited vendors |
| Event `negotiation.round_closing_soon` (the invited vendors that have not bid yet; no rate, no target) | **Notification Center (Savitri)**: remind them in their own inbox |
| Event `negotiation.finalised` (every negotiated rate and the chosen vendor) | **Quotations (Ayush)**, BR-313 |

## Founder questions: now each company's own "Auction rules" (2 Jan 2027)

Each buying company answers these differently, so every answer that is a choice is a row of
`negotiation_settings` (`neg_0004`), changed by the Super Admin in **Auction rules** on the
Negotiations screen (`PUT /negotiations/settings`; a rule left out keeps its value). The
default is what a new company starts with, and what the demo shows.

| # | Question | Setting | Default | Choices |
|---|---|---|---|---|
| 1 | Minimum drop per auction bid? | `min_drop_bp` | any lower bid (0) | 0–50 % |
| 2 | Extend the auction for a last-minute bid? | `extend_minutes`, `extend_window_minutes` | no (0, 0) | both 1–60 minutes, or neither |
| 3 | What does a vendor see in an auction? | `vendor_sees` | `rank`: only its own rank | `rank_and_lowest` (and the lowest landed rate among the invited, never whose), `nothing` |
| 4 | Vendors revise the basic rate; ranking is on the landed rate? | — | yes (BR-305) | fixed: the landed rate is the fair comparison |
| 5 | Maximum number of rounds? | `max_rounds` | no limit (0) | 1–20; one open at a time always (BR-312) |
| 6 | May the Simple preset skip the two shortlist approvals? | `simple_skips_approvals` | yes | no: Simple also needs both approvals |
| 7 | Are vendors left off the shortlist told? | — | no | fixed: they are never told of the negotiation at all, so nothing leaks to them |
| 8 | Who inside the company sees the internal target? | `target_visible_to` | `propose_or_run` | `run_only`, `all_viewers`; never a vendor (BR-311) |
| 9 | How big a drop in one bid is asked about again? | `confirm_drop_bp` | more than 20 % (2000) | 0 (never ask) – 90 % |
| 10 | Who ranks higher at the same landed rate? | `tie_rule` | `first_reached`: the vendor that reached it first | `shared`: the same rank |

## A vendor the company does not approve now (2 Jan 2027)

A shortlisted vendor the company has since suspended, blacklisted or deactivated is shown
**"Approved now: No"** on the shortlist. It cannot be invited to a round, its bids are
refused ("this company has not approved you as a vendor at the moment"), its rounds show
closed in its portal with the reason, and the negotiation cannot be finalised with it —
the award would refuse it anyway (PO-3). Reinstated, it may bid again.

The Vendor Portal dashboard reads the same rounds (`vendor_requests`), so its "Negotiation
requests" count and tasks leave out rounds of a company that switched Negotiation off and
rounds the vendor may not bid in.

## On time: the timed job `negotiation.rounds_on_time` (2 Jan 2027)

Every five minutes, for every licensed buying company (`jobs.py`, the suite's scheduler):

- a round past its deadline is closed (stamped at its deadline) and written to the audit
  trail as `negotiation.round_expired` **then**, not only when someone next opens the screen;
- a round closing soon — under two hours left, or in the last quarter of a shorter round
  (15 minutes of a one-hour round) — sends `negotiation.round_closing_soon` once
  (`negotiation_rounds.reminded_at`) for the invited vendors that have not bid in it yet, and
  logs `negotiation.round_reminded`. The Notification Center puts "Round N on RFQ X closes
  soon" in each of those vendors' own inbox, after checking in the vendor's own context that
  the round is still open for it. No rate, rank or target is in the event.

## Not built

| Part | Why |
|---|---|
| ~~Comparison and award at the negotiated rate (BR-313)~~ | **Built 26 Dec 2026** (Ayush, `quotations`): the statement, the ranking, the award and the purchase order all take the rates a finalised negotiation settled; the RFQ queue and detail carry the Negotiation stage. |
| Alerts to approvers and invited vendors | Notification Center events are Savitri's; the events are published. |
| ~~Deadline reminders~~ | **Built 2 Jan 2027**: the timed job above. |
| Live push of auction ranks | The vendor's screen reads again every 15 seconds while a round is open; push can come later. |
| The screens | The new front end (Ayush). |
