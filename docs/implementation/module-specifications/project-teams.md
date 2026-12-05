# Module specification — `project_teams` (Project Teams screen, read side)

Owner: **Savitri** · Kind: platform · Status: **built 5 Dec 2026**
Source: founder journey PDF p.17–18, screen specification 8, screenshot 08.

## Purpose

Screen 8 shows, per project, who is on its team: the person, their role on the project,
their status, and which other projects they belong to. The team itself lives in Ayush's
`projects` module (`project_members`), and O-2 settled that Project Teams is built **on
`projects.public`**. This module is that screen's read side and nothing more.

**It owns no table and adds no migration.** It writes nothing: assigning and removing a
person already exist in `projects` and are used as they are.

## What was already built (verified, not rebuilt)

| Requirement | Where it already lives |
|---|---|
| Assign a project manager / engineer-in-charge | `POST /projects/{id}/team` (`projects.team.manage`), `projects.public.assign` |
| Remove a person from a project | `DELETE /projects/{id}/team/{user}/{role}`, `projects.public.remove` |
| A person sees only their assigned projects | `projects.public.require_visible` / `visible` / `listing` |
| Project roles feed the approval engine | `assign` grants the `project` access scope in the same transaction |
| Who is on a project (ids and roles) | `GET /projects/{id}/team`, `projects.public.team` |
| Role codes a project role is checked against | `access.public.buyer_role_codes` |

## What this module adds

Read-only, and only what the screen shows and nothing else answered:

| Endpoint | Permission | Gives |
|---|---|---|
| `GET /project-teams/{project_id}` | `projects.view` or `projects.view_all` | the project, and one entry per person with name, account status, every role they hold on this project, and their other projects |
| `GET /project-teams/roles` | `projects.view` or `projects.view_all` | the role codes a person may be given, the same list assignment checks against |

Composed from three public interfaces only: `projects.public` (`require_visible`, `team`,
`projects_of`, `get`, `visible`), `identity.public` (`tenant_users`) and `access.public`
(`buyer_role_codes`).

### Rules kept

1. **Only your own projects.** The project is read through `require_visible`, so a project
   the viewer is not on answers **404**, never 403: a company's project list cannot be
   probed by trying ids.
2. **Other projects, subject to access permissions.** A member's other project is listed
   only when the viewer may see it too. One they may not see is left out silently — no
   code, no name, and no count, so its existence does not leak.
3. **A person appears once**, with all their roles on this project, so somebody who is both
   project manager and engineer-in-charge is one row.
4. **A switched-off account still shows**, as `status: "disabled"` with `active: false`, so
   the screen can mark it; `members_active` counts only the active ones.
5. **No contact details.** Name and status only. E-mail and telephone are not reported: the
   screen does not ask for them and a team list is readable by every member of a project.
6. **Buyers only.** A vendor organisation is refused (403) whatever its permissions say.

## Permissions

No new permission. Reading uses Ayush's documented `projects.view` / `projects.view_all`,
exactly as his own team read does, and writing stays on `projects.team.manage`. A Super
Admin holds all of them by default (ADR-0016, rule 5), which is what screen 8 needs.

## Tests — `backend/tests/test_project_teams.py` (18)

The panel showing each person, their roles and status; one person with two roles appearing
once; a disabled person shown as inactive and not counted as active; an empty team; no
contact details in the reply; other projects listed; a project the viewer may not see left
out with no hint; this project never listed among the others; a person reaching only their
own projects' teams (404 otherwise); both read permissions and neither; a vendor refused;
401 unsigned; one company never seeing another's team or its people's names; an unknown
project; every offered role really accepted by the existing assignment endpoint; the role
list needing a read permission; assignment and removal through the existing endpoints; and
no write endpoint existing under `/project-teams`.

## Not in this module

- **Sites and stores** (screen 8 also lists them, JM p.17–18). Ownership is still open —
  **O-6** in the ownership register, and `projects.md` says the same. Nothing about sites
  or stores is built or assumed here.
- Any change to `projects`: its tables, its endpoints and its decisions are untouched.
