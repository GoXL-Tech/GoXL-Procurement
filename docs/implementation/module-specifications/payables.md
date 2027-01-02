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
| Screens | `GET /payables/summary` (total payable, advances, payments recorded, without UTR, awaiting approval, ready to release), `GET /payables/parties` (party-wise summary), `GET /payables/parties.csv` (its export, recorded), `GET /payables/parties/{vendor}/ledger` (dates, project filter, brought-forward balance), `…/ledger.csv` (formula-safe export, recorded), `GET /payables/payments`. |
| Vendor: My statement | `GET /payables/me/statements` (each company and what it owes the vendor) and `…/{company}` (the lines). Read through a database function that returns only the vendor's own lines, without internal notes or projects (BR-510). |
| Rights | `payables.view`: Procurement Manager and Officer, Accounts, CEO. `payables.pay`: Accounts. `payables.manage` (opening balances, reversals): Accounts. Super Admin: everything. Licensable capability `payables.ledger`. |
| Privacy | Forced RLS: a company sees only its own ledger; a vendor only its own statement. Every action is in the history log. |

## Part 2 — built (2 Dec 2026): matching payments with the bank

| Area | What it does |
|---|---|
| Upload | `POST /payables/bank-statements` (Accounts): an Excel .xlsx or CSV statement, at most 5 MB, kept in the documents module. Needs a date column and a debit (or amount + Dr/Cr) column; UTR / reference and narration are read when present. Common bank column names are understood (Date, Value Date, Debit, Withdrawal Amt, Chq / Ref No, UTR, Narration, Description …). Dates in the usual Indian formats or as Excel day numbers; amounts with commas, ₹ or INR. |
| What is kept | Only money going out. Money coming in is skipped; unreadable rows are listed as problems, never guessed. The same file is refused the second time; a line already in an earlier statement (same date, amount and reference) is skipped. Lines are kept exactly as the bank sent them (database guard); only their match status changes. |
| Automatic matching | Right after upload, and on demand (`POST /payables/bank-match/run`): (1) by UTR — the line's reference or narration holds the payment's UTR and the amounts are equal; (2) by amount and date — the payment has no UTR, same amount, bank date within 3 days, and exactly one such pair; the line's reference then becomes the payment's UTR. |
| By hand | Match a line to a payment (a note is required if the amounts differ), unmatch (reason), ignore a line that is not a vendor payment (reason), or mark a payment matched without a line (note, e.g. confirmed by the bank by email) and unmark it. One line matches at most one payment and a payment at most one line. |
| Screens | `GET /payables/bank-statements` (each upload with rows read, kept, skipped, problems, matched / unmatched / ignored), `…/{id}` with its lines, `GET /payables/bank-lines?status=unmatched`, payments filter `bank_match=matched|unmatched`. Summary adds "payments matched with bank", "not matched yet" and "bank lines unmatched". |
| Rights | Upload and match: `payables.pay` (Accounts). Look: `payables.view`. Every action is in the history log. |

## Bills & Payables — built (4 Dec 2026), screen 21

Checked against the journey PDF (screen 21: "every pending bill — legacy invoices and those
raised in the suite"; send payment reminders) and the prototype (legacy bills with invoice
number, vendor, project, description, HSN, amount, invoice and due dates, posted to the
vendor's ledger; service bills due on bill date + payment days; ageing buckets; reminders
to Accounts / Procurement). Payment follows BR-506 (payment approval by amount band, then
Accounts pays and records the UTR).

| Area | What it does |
|---|---|
| Legacy bill | `POST /payables/bills` (Accounts): vendor, invoice number (once per vendor), invoice date (not in the future), due date or credit days (default 30), amount, description, HSN / SAC (4–8 digits), optional project. Posted to the Party Ledger as owed. A wrong one is cancelled (ledger line reversed), never edited. |
| Import | `POST /payables/bills/import`: Excel or CSV — invoice no, vendor GSTIN, invoice date, amount, due date or credit days, description, HSN / SAC. A preview first; saving is all or nothing (any wrong row saves nothing). Closes the "import format not specified" gap for now; to confirm with the client. |
| Paying | Request payment → **payment approval ladder** → Accounts pays (mode, UTR) to the vendor's verified bank account; the bill becomes paid. |
| Bills from the suite | Modules that raise bills offer them through `register_bill_source` (payables never reads their tables): service orders' RA bills now (net payable, due on bill date + payment days); and purchase invoices (`invoices`, 9 Dec: total incl. GST, due on invoice date + the order's credit days, kind `invoice`). |
| Site purchase bills (9 Dec) | Receive Material's site purchases (≤ ₹50,000, BR-406) send their bill through `add_site_purchase_bill`: an ordinary bill with source `site` (`pay_0006`), on the party ledger, due 15 days after the bill date (prototype), paid like any other bill. Same vendor + bill number refused. |
| Screen | `GET /payables/bills/summary`: total pending, overdue, due in 7 days, **accrued liability (delivered, not invoiced)** and **undelivered commitments** (built 9 Dec, from `invoices` through `register_accrual_source`; unknown only if no module offers them), ageing (not yet due, 1–30, 31–60, over 60 days late), project-wise and vendor-wise (with share). `GET /payables/bills/pending`: every unpaid bill, most overdue first, filters by project and vendor. |
| Reminders | A reminder source for the Notification Center: `bill_overdue` (medium; high once more than 30 days late) and `bill_due` (low; within the company's "bill" lead time, default 5 days), to Accounts / Finance and the Procurement Manager. The screen's "Send payment reminders" is the Notification Center's send for these two kinds. The reminder names the bill, its amount, the vendor and the bill's project (code and name; 2 Jan 2027), and links to the bill. |

## GST Verification part 1 — built (4 Dec 2026), screen 20
Follows the six-stage journey ("a mismatch holds payment"), BR-502, BR-504 and BR-505, and
the prototype's GST screen.

| Area | What it does |
|---|---|
| Invoices | Every purchase invoice in the suite: legacy bills (taxable worked out from the amount and the bill's GST rate, default 18 %) service-order RA bills with an invoice number, and purchase invoices against POs (`invoices`, 9 Dec). Modules offer them through `register_gst_invoice_source`. Tax type CGST + SGST or IGST from the company's state. |
| GSTR-2B | `POST /payables/gst/gstr2b`: the company's GSTR-2B as Excel, CSV or the GST portal's own JSON (supplier GSTIN, invoice no, date, taxable, IGST / CGST / SGST). Stored in documents; the same file twice is refused; unreadable rows are reported. From a JSON file only the B2B invoices are read, and the month is taken from the file; amended invoices, credit notes, imports and the other sections are named as not read, and ITC availability (`itcavl`) is not used, as with a sheet. |
| Matching | GSTIN + invoice number, tax within ₹1 → **matched** (GSTR-1 filed, ITC eligible); different tax → **value mismatch**; not there → **not in GSTR-2B**, or **awaiting GSTR-1** before the 11th of the next month, or **GSTIN cancelled / suspended** from the vendor's GSTIN check; **not checked** before any GSTR-2B. |
| Holds (BR-504) | When the company's "GST hold" rule is on, a problem invoice that is not paid is put on hold automatically and released when it matches. Accounts can also hold / release by hand. A held invoice cannot go for payment approval or be paid; a hold during approval stops the approval. |
| Manual (BR-505) | `mark-reconciled` with a reason: stays reconciled, releases the hold, kept in the history log. |
| Screen | `GET /payables/gst/summary`: ITC eligible / at risk, vendors to chase, payments on GST hold, vendor-wise (with GSTIN status) and HSN-wise totals. `GET /payables/gst/invoices` with filters. |
| Rights | See: `payables.gst.view` (Procurement Manager, Accounts / Finance, CEO). Upload, hold, release, reconcile: `payables.pay`. |
| GST portal sync | `POST /payables/gst/sync` answers "no GSP connected yet". GSTR-3B "tax paid by vendor" stays unknown until a GSP is chosen. |

| Reminder (7 Dec) | A source for the Notification Center's **GST filing / ITC risk** (`gst_risk`, registered as `payables.gst`): one reminder per vendor whose **unpaid** invoices are value-mismatched, missing from GSTR-2B or under a cancelled / suspended GSTIN — "Dear …, N of your invoices (…) do not reflect in our GSTR-2B. Please file / pay GST and share the ARN so that ITC of Rs … can be claimed." To the vendor and Accounts / Finance, e-mail and in-app; high when more than Rs 1,00,000 is at risk (prototype). Invoices still in the vendor's GSTR-1 window or never checked are left out. Only for a company with Bills & Payables and Vendor Management. The vendor copy waits for a real e-mail provider, like every vendor reminder. Accounts also sees the project (the codes, when there are several); the vendor's copy never names it (2 Jan 2027). |

## GST Verification part 2 — built (10 Dec 2026), screen 20 and the Vendor Portal's GST tab
Follows screen-specifications.md §20 ("Ask vendor to file or pay GST", "Verify the proof a
vendor uploads", the Vendor GST compliance tab) and the prototype.

| Area | What it does |
|---|---|
| Vendor GST compliance | `GET /payables/gst/vendors`: per vendor with invoices — GSTIN, GSTIN status, the last three return months (plus any older month still holding a problem) with **GSTR-1** (`filed` when one of the month's invoices is in our GSTR-2B, `not_filed` when one is missing after the 11th of the next month, `due` before that, unknown otherwise), **GSTR-3B** (`paid` only from a verified proof — otherwise unknown until a GSP is connected), the proof, invoices, ITC at risk, proofs to verify. |
| Ask vendor to file / pay GST | Not a second message: every unpaid problem invoice and every vendor to chase carries `reminder_key`, the key of the vendor's GST reminder in the Notification Center; the button sends it with `POST /notifications/events/send` (`notifications.send`), so the wording, channels, the company's rules and the Sent Log stay in one place. |
| Vendor's GST tab | `GET /payables/me/gst/{company}`: the vendor's GSTIN, the return months with GSTR-1 / GSTR-3B / proof and whether it can upload, and its invoices not reconciled (number, date, month, taxable, tax, status, on hold — never the company's notes). `POST /payables/me/gst/{company}/proofs`: the ARN or challan CPIN (10–20 letters and digits, spaces ignored) for a month in which it billed the company; one live proof per month. Only companies the vendor works with. |
| Verify / reject | `POST /payables/gst/proofs/{id}/verify` (`payables.pay`): the vendor counts as filed and paid for that month, and its invoices of the month missing from GSTR-2B (or awaiting / not checked) are **reconciled manually with the ARN as proof** (BR-505), which lifts their GST hold (BR-504). A value mismatch or a cancelled GSTIN is not cleared by a proof. `…/reject` needs a reason; the vendor can then upload another. All recorded in the audit log. |
| Count box | `GET /payables/gst/summary` adds `proofs_to_verify`. |
| Data | `gst_filing_proofs` (`pay_0007`), forced RLS on the company; the vendor writes it while working inside the company's records. |

Still needs a GSP (G1): the GST portal sync and GSTR-3B "tax paid" without a proof.

## GST settings — built (founder, G1, 10 Dec 2026)
Founder: the company picks monthly or quarterly filing, and the GST portal is reached
through a GST data provider's API.

| Area | What it does |
|---|---|
| Settings | `GET /payables/gst/settings` (`payables.gst.view`): `filing_frequency` (`monthly` default, or `quarterly` — QRMP), `gsp_provider` (`cleartax`, `masters_india`, `iris`, `cygnet`, `other`, or none) with its name, `gsp_connected` (false: not built yet), and the choices. `PUT` (`payables.manage`: Accounts / Finance, and Super Admin) — audited (`payables.gst_settings_set`). Table `gst_settings` (`pay_0008`). |
| Sync GST portal | Still 409, now naming the chosen provider ("ClearTax is chosen … the connection is not set up yet: it needs the provider's API account"). The government's GST API is open only to licensed GSPs, usually paid; the connection is built once the founder picks one and its account exists. |

## TDS and retention in the Party Ledger — built (9 Dec 2026), screen 22
Follows the prototype's Party Ledger & Payments screen. TDS and retention are deducted where
the prototype deducts them: on contractors' RA bills, at the rates set on each service order
(`tds_bp`, `retention_bp`, editable per order — "indicative defaults" in the prototype).
Purchase invoices for material carry no TDS or retention, as in the prototype.

| Area | What it does |
|---|---|
| Ledger lines | A verified bill posts its gross (work + GST) as owed and the TDS as a separate debit line ("TDS deducted on …"). Retention is not a line: it stays inside the balance until it is released, and the release is a payment line "Retention released" (prototype). |
| Party-wise summary | `GET /payables/parties` now also gives, per vendor: **billed**, **paid** (payments, advances and retention released), **TDS**, **advance** (advance / on-account payments), **retention held** (inside the balance payable — "incl. retention"), retention released, and how many payments have no UTR. Billed, paid, TDS and advance count live entries only: a reversed entry and its reversal both drop out. |
| Retention held | Told by the module that holds it back, through `register_retention_source` (payables never reads its tables): service orders give the retention on RA bills already in the ledger, on orders whose retention is not yet released. |
| Count boxes | `GET /payables/summary` adds total TDS and total retention held. |
| Export | `GET /payables/parties.csv`: Party, Vendor code, Billed, Paid, TDS, Advance, Balance payable, Retention held, Last payment (the prototype's export columns), largest balance first, formula-safe, recorded in the audit log. |

## Later
Debit and credit notes.

## Open questions
| # | Question | Now |
|---|---|---|
| L1 | TDS sections, and TDS / retention on anything other than contractors' RA bills (e.g. TDS on purchase of goods, Section 194Q); retention release rules beyond "after completion" (screen-specifications gap) | As the prototype: TDS and retention % set per service order, deducted on RA bills, retention released after the order is completed and every bill paid. Material invoices have none. |
| L2 | Can the Super Admin / CEO release payments, or only Accounts? (client question) | Accounts and the Super Admin |
| G1 | Which GSP (GST data provider) — asked of the founder 10 Dec 2026 (ClearTax, Masters India, IRIS, Cygnet …, usually paid), and its API credentials. | GSTR-2B by upload until the connection is built |

## Added for the approved design v2.5 (2 Jan 2027)

- **Vendors** can be searched by name, code, GSTIN or PAN, with type and the account last paid
  to. A vendor's page shows its unpaid bills above the ledger. PAN is read out of the GSTIN.
- **Payments**: missing UTR filter, the register as a file (`GET /payables/payments.csv`), and the
  company's own account it left from (`POST /payables/payments/{id}/paid-from`, `pay_0009`). Once
  a payment is matched, the statement's account name is used where nobody typed one.
- **A different amount in the bank** is flagged where the bank line, matched or carrying the same
  UTR, does not equal the payment.
- **Reminders on demand** from an overdue bill or a GST problem, through the Notification Center;
  the same one goes once a day. E-mail and SMS still wait for a provider.
- **GST**: search, credit at risk only, and the whole invoice.
