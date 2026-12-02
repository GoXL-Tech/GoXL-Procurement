# Module specification — `payables` (optional): Party Ledger and Payments

Owner: Aarya · Sources: journey PDF screen 22 (JM p.32–33), BR-506 to BR-510, ADR-0008
(record payments, never initiate them), approval matrix §3 (payment ladder).

## Part 1 — built (1 Dec 2026)

| Area | What it does |
|---|---|
| Ledger | One line per money event with one vendor: date, type, reference / UTR, particulars, project, debit, credit, running balance. **Credit** = the company owes more; **debit** = paid or advanced. Balance payable = credits − debits (negative = advance with the vendor). Lines are append-only; a mistake is corrected by a reversing line. |
| Opening balance | `POST /payables/opening-balances`: what the company owed the vendor (`we_owe`) or had advanced (`advance`) when it started, "as on" a past date. One per vendor; to change it, reverse it (`POST /payables/entries/{id}/reverse`, reason required) and enter it again. |
| Advance / on-account payment | `POST /payables/payments` (BR-509): only to vendors the company has approved. It is sent to the **payment approval ladder** (workflow; default up to ₹5 L Super Admin, above Super Admin then CEO). |
| Release | `POST /payables/payments/{id}/release` by Accounts once approved (BR-506): date, mode (NEFT, RTGS, IMPS, UPI, cheque, demand draft), UTR if known. Pays only to the vendor's primary bank account **verified by this company**; otherwise the payment is held. The bank name, IFSC and last 4 digits are kept, never the full number. Writes the ledger debit and publishes `payables.payment_released.v1`. Nothing is sent to a bank (ADR-0008). |
| UTR | Added at release or later (`…/utr`); a UTR is used once per company (any case). Payments without a UTR are counted and listed (BR-508). |
| Cancel / reverse | Cancel before release (the approval is withdrawn). A released payment that did not go through (bounced cheque) is reversed with a reason: the ledger gets a reversing line and the payment shows "reversed". |
| Screens | `GET /payables/summary` (total payable, advances, payments recorded, without UTR, awaiting approval, ready to release), `GET /payables/parties` (party-wise summary), `GET /payables/parties/{vendor}/ledger` (dates, project filter, brought-forward balance), `…/ledger.csv` (formula-safe export, recorded), `GET /payables/payments`. |
| Vendor: My statement | `GET /payables/me/statements` (each company and what it owes the vendor) and `…/{company}` (the lines). Read through a database function that returns only the vendor's own lines, without internal notes or projects (BR-510). |
| Rights | `payables.view`: Procurement Manager and Officer, Accounts, CEO. `payables.pay`: Accounts. `payables.manage` (opening balances, reversals): Accounts. Super Admin: everything. Licensable capability `payables.ledger`. |
| Privacy | Forced RLS: a company sees only its own ledger; a vendor only its own statement. Every action is in the history log. |

## Part 2 — next
Upload a bank statement (Excel / CSV: UTR or reference, debit amount, date — screen 22),
match payments automatically by UTR and amount, match or mark matched by hand, and the
"matched with bank" counts.

## Later (needs bills, which need purchase orders)
Payments against specific bills, TDS, retention held / released, debit and credit notes,
ageing, and payments against RA bills and retention (screen 22 payment register).

## Open questions
| # | Question | Now |
|---|---|---|
| L1 | TDS rates / sections, retention percentage and release rules (screen-specifications gap) | Not built (needs bills) |
| L2 | Can the Super Admin / CEO release payments, or only Accounts? (client question) | Accounts and the Super Admin |
