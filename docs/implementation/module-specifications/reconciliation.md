# Material Reconciliation (`reconciliation`)

Design: Meridian Procurement Suite v2.5. Needs a project made from a BOQ (`costing`).

## What it does
For each material and consumable of a project, one row:

| Figure | Where it comes from |
|---|---|
| BOQ needs | The BOQ lines and the company's norms (`costing`), added up over the lines that use the material |
| Ordered | Purchase orders in force, and what was ordered before this system was used |
| Received | Quantity accepted in Receive Material against those orders. For what the client supplies free, a person enters it |
| Work done % | Entered: how far the work that uses this material has come |
| Should have used | BOQ needs x work done |
| Actually used | Entered |
| Result | More than 3% above is **excess use**, more than 3% below is **under**, otherwise it **matches** |

An order above the BOQ's need is marked as well, beside the result.

## Rules worth knowing
- Nothing is copied: need, ordered and received are read each time. Only what a person enters is stored, by the BOQ's own key for the material, so an approved BOQ change keeps it.
- A material that left the BOQ stays in the list with a need of zero while there is an order or a use for it.
- Without Purchase Orders or Receive Material the figure is left out; it is not shown as zero.
- No rates or amounts are sent, so store people may see the page.
- Consumables counted in "sets" are an allowance in money and have no quantity to reconcile, as in the buying list.
- Cash purchases at site are not tied to a purchase order and are not in "Received".

## Rights
`reconciliation.view` and `reconciliation.record`: Procurement Manager, Project Manager, Engineering Head, Engineer-in-Charge, Procurement Officer, Store Manager, Store In-charge, each on the projects they may see. Every entry is in the audit log.

## For other modules
`reconciliation.public`: `overview`. Reads only.

## What it needed from other modules (two small additions, nothing changed)
- `costing.public.boq_for`: each line also says what the client supplies free (`client_supplies`).
- `purchase_orders.public.bought`: each line also has the quantity accepted (`received`), beside its value.
