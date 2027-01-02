# Project Schedule (`schedule`)

Design: Meridian Procurement Suite v2.5.

## What it does
- **A draft from the BOQ.** Each line goes to one of 18 stages by the words in it. Each stage has a usual place in the project's time and a stage it follows. A project without a BOQ uses its approved materials and services.
- **Changes by people.** Name, start, days, what it follows, gangs. What follows an activity moves with it; a circle is refused.
- **Plans that follow**: material and work by month, people by trade, work orders to place, value by month. Excel has the same.
- **Baseline.** Freezing keeps the dates that progress is measured against and gives the procurement plan its dates.
- **Documents.** Time limits ("within 30 days") and the completion period are read from PDF, Word and text with plain rules. A limit can become a milestone. A scan or a drawing is kept and says that it was not read.

## Assumptions, all from the design, in `stages.py`
Order and place of the stages, gangs and their output in a day, days from order to delivery by kind of material, 21 days for buying, work orders 45 days (subcontract) or 30 days (labour) ahead, ₹850 for a person's day. Without a BOQ the labour for a material is taken as 12% of its value. An activity is *delayed* when it is more than 10 points behind.

## Rules worth knowing
- Reading never writes: the first draft is somebody's decision.
- Lines that a BOQ change adds join the activity of their stage; those that fit none are reported.
- Drafting again replaces the activities, the baseline and the progress; the documents stay.

## For other modules
`schedule.public.view`. It uses `planner.public.set_dates`, wired in `app/main.py`; a company without the planner only freezes its baseline.
