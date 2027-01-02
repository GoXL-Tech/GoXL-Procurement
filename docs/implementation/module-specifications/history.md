# Module specification — `history` (platform: the history log screen)

Owner: Aarya (part of Analytics & Reports) · Source: founder brief "complete audit trail";
journey PDF screen 17 ("every step carries a digital timestamp and comment").

Shows **who did what, and when**, across the company. It reads the append-only audit log
through `audit.public` (search and filter choices) and owns no tables, so nothing can be
changed from here.

## Built

| Area | What it does |
|---|---|
| List | `GET /history/events`: newest first, 50 per page (up to 200), `next_before_id` for the next page. Each event: when, area (Vendors, Approvals, Users & access, Sign-in & accounts, Company settings, Files, Licences, ...), a plain label ("Relationship invited"), who (name; "System"; or "outside the company" without a name, e.g. the GoXL platform or a vendor), the record it concerns, and its details. |
| Filters | person, area, exact action, record (type and id: the full history of one vendor, approval request, ...), and dates (calendar days in India time, both inclusive). |
| Filter choices | `GET /history/filters`: the areas, actions and people that appear in the company's history. |
| Search and role | `q` looks in what happened, who did it and the record's own data; `role` keeps the events of people holding that role; `total` is how many events match in all. |
| Reading an event | `reference` (the record's number or name), `detail` (one line: the event's own `note`, else its plain values) and the person's role. Modules put `ref` and `note` in the audit data when they record. |
| On screen | The **Audit log** tab of Analytics & Reports. The menu line "Activity Log" stays for the Super Admin and for people without Analytics & Reports. |
| Export | `GET /history/export.csv`: the filtered list, up to 10,000 rows, as a spreadsheet file. Cells that a spreadsheet would run as a formula are made safe. Every export is itself recorded (`history.exported`, with the filters used). |
| Who may see it | `history.view` — the Super Admin by default (every right); the Super Admin can grant it to others (e.g. an internal auditor). Vendor users: not in this release. |
| Privacy | Only the company's own events (database RLS). People outside the company are never named. |

## Audit module changes
- `audit.public.search(...)` and `actions_and_actors(...)` (read, own organisation only).
- `audit_0002`: indexes for filtering by person, action and record.

## Not built yet
1. Vendor admins seeing their own vendor company's history.
2. (Done 10 Dec 2026) The rest of Analytics & Reports - management analytics and the
   reports - is in `reporting` (see reporting.md); this log is its Audit log tab.
