# Cost & Margin Control (`costing`)

Screens: Add your BOQ, Cost & Margin Control, Our Rules, BOQ Revisions & Extras. Design: Meridian Procurement Suite v2.5.

## What it does
1. **A BOQ becomes a project.** An Excel, CSV or text PDF is read into a draft. A person checks the lines, sets the margin, and the project, its items in the Masters and its CAPEX limits are made together through the CAPEX module's own door.
2. **What each line may cost.** Material (from consumption norms), labour, consumables, overheads and the contract's terms give a planned cost and a margin. From the target margin comes the most that may be paid for an item.
3. **Our Rules.** The company writes what it has learnt in a sentence: wastage, a rate limit, a preferred or a barred vendor. Plain word rules read the sentence, not AI. A rule applies only once a lead agrees to it.
4. **Revisions and extras.** A revised BOQ is compared with the current one. Nothing changes until somebody with the right approves it.

## Rules worth knowing
- Money is whole paise, half up. A rate that nobody entered is an estimate and says so.
- An award above the project's limit, or against an agreed rule, needs a written reason. The approvers see it. `quotations` asks through `costing.public.check_purchase`.
- Only the Super Admin creates a project from a BOQ (`costing.create` is in no role).

## For other modules
`costing.public`: `boq_for`, `with_boq`, `check_purchase`. Reads only. Event: `costing.items_changed`.
