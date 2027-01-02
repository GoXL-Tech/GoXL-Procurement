# Work Done & Client Billing (`client_billing`)

Design: Meridian Procurement Suite v2.5. Needs a project made from a BOQ (`costing`).

## What it does
- **Work done** is entered for each BOQ line as the total to date. It cannot go below what has been billed.
- **A running bill (RA-n)** is the work done less what earlier bills hold, at the BOQ's rates.
- **The company's own bill** (Excel or CSV) is compared with the BOQ line by line: rate, quantity, arithmetic, lines it cannot place. A person may choose the BOQ line. Nothing is stored until it is recorded. A PDF is kept with the value typed in.
- **Status**: with the client, certified, received. Retention is held on the certified amount.

## Rules worth knowing
- Work above the BOQ's quantity is allowed and marked; the extra is approved in BOQ Revisions.
- Only the last bill can be deleted, and only before it is certified.
- "Material ordered so far" comes from `purchase_orders` and is left out when the company does not have it.
