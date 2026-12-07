# Module specification — `project_teams` (Project Teams screen, read side)

Owner: **Savitri** · Kind: platform · Status: **built 5 Dec 2026**, sites and stores added
**7 Dec 2026**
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
| Sites and stores, and naming their manager / in-charge | Aarya's `inventory` module (`inventory_stores`, O-6): `POST`/`PATCH /inventory/stores`, read here through `inventory.public.stores_of` |

## What this module adds

Read-only, and only what the screen shows and nothing else answered:

| Endpoint | Permission | Gives |
|---|---|---|
| `GET /project-teams/{project_id}` | Super Admin | the project; one entry per person with name, account status, every role they hold on this project, and their other projects; and the project's sites and stores |
| `GET /project-teams/roles` | Super Admin | the role codes a person may be given, the same list assignment checks against |

Composed from three public interfaces and one port only: `projects.public`
(`require_visible`, `team`, `projects_of`, `get`, `visible`), `identity.public`
(`tenant_users`), `access.public` (`buyer_role_codes`) and the store directory port
described below. No table, no migration, and nothing written.

### Sites and stores (added 7 Dec 2026)

O-6 is settled: **sites and stores are Aarya's**, in `inventory` (`inventory_stores`), and
Project Teams reads them through `inventory.public.stores_of(db, project_id)`. The panel
adds four fields beside the team:

| Field | Meaning |
|---|---|
| `stores_available` | whether the stores could be read for this company at all |
| `stores` | one entry per site or store: `id`, `name`, `kind`, `active`, ordered by name |
| `stores_total` | how many there are |
| `stores_active` | how many are still in use |

`project_teams` is platform and `inventory` is optional, so neither may import the other
(ADR-0010, rule 2) and a platform screen must not be made to need a licence somebody may
not hold. So the screen asks through a **store directory port** (`directory.py`), and the
composition root (`app/main.py`, `wire_project_stores`) registers one function when
`inventory` is installed — the same shape as the project directory the two Masters use. The
stores are read inside the caller's own transaction and under the caller's row-level
security, so only the caller's own company is ever named.

**Not available is not an error.** `stores_available` is `false`, with an empty list and
zero counts, in three cases: the deployment has no Inventory module, the company is not
licensed for `inventory.core`, or it has switched the module off. In all three the team
panel still answers in full. A licensed project that simply has no store yet is
`stores_available: true` with an empty list — a different thing, and the screen can say so.
Nothing about the Inventory module is disclosed to a company that has not licensed it.

**The manager and in-charge of a store are not shown.** The screen specification lists
them, but `inventory.public.stores_of` returns `id`, `project_id`, `name`, `kind` and
`active` only, and reading `inventory_stores` directly is forbidden by the module boundary.
Adding them needs `stores_of` (or a second capability) to report them, which is Aarya's
call on her own module — recorded as a gap, not worked around here.

### Rules kept

1. **Super Admin only.** `role-screen-access.md` gives screen 8 to the Super Admin alone,
   so both endpoints refuse (**403**) anybody else, however many project permissions they
   hold. Nothing changes for an ordinary employee: they still see exactly the projects they
   are assigned to, and their team, through Ayush's `projects` endpoints.
2. **Still read through `require_visible`.** A project outside what the reader may see
   answers **404**, never 403, so another company's project ids cannot be probed.
3. **Other projects, subject to access permissions.** A member's other project is listed
   only when the reader may see it too. One they may not see is left out silently — no
   code, no name, and no count, so its existence does not leak. A Super Admin sees every
   project of their own company, so in practice none is held back from them.
4. **A person appears once**, with all their roles on this project, so somebody who is both
   project manager and engineer-in-charge is one row.
5. **A switched-off account still shows**, as `status: "disabled"` with `active: false`, so
   the screen can mark it; `members_active` counts only the active ones.
6. **No contact details.** Name and status only. E-mail and telephone are not reported: the
   screen does not ask for them and a team list is readable by every member of a project.
7. **Buyers only.** A vendor organisation is refused (403) whatever its permissions say.

## Permissions

No new permission and no new role. Reading is limited to the Super Admin, read from the
company's own role list through the existing `access.public.SUPER_ADMIN` and
`access.public.user_roles` — the same check every other Super Admin-only action in this
codebase uses, so a company that re-grants the role needs no change here. The permission on
the token is not consulted for this screen. Writing is untouched and stays on Ayush's
`projects.team.manage`.

## Tests — `backend/tests/test_project_teams.py` (27)

The panel showing each person, their roles and status; one person with two roles appearing
once; a disabled person shown as inactive and not counted as active; an empty team; no
contact details in the reply; other projects listed; a Super Admin seeing every other
project of the company; a project the reader may not see left out with no hint (checked on
`service.screen` with a reader who is not a Super Admin, since a Super Admin sees them
all); this project never listed among the others; every project permission short of the
role refused and the Super Admin allowed; the role taken from the company's role list, not
from the token; an employee keeping their own project and team access through `projects`
and still getting 404 for a project they are not on; a vendor refused; 401 unsigned; one
company never seeing another's team even as its own Super Admin; an unknown project; every
offered role really accepted by the existing assignment endpoint; the role list Super Admin
only; assignment and removal through the existing endpoints; and no write endpoint existing
under `/project-teams`.

For the sites and stores: a project's stores listed beside its team, ordered by name, with
their kind and whether each is still in use, and the active count; a licensed project with
no store yet reported as available and empty; a company without the `inventory.core`
licence still getting its whole team, with the stores reported as not available and
Inventory's own endpoints answering 404 to it; a licensed company that has switched
Inventory off treated the same way; a deployment with no store directory registered at all
answering in full; one company never seeing another's stores (its project is 404 and no
store name appears); and no store write endpoint existing under `/project-teams`.

## Not in this module

- **Adding, changing or removing a site or store**, and naming its manager and in-charge.
  All of that is Aarya's, in `inventory`; this screen only reads what is there. A site with
  bulk allocations or call-offs that cannot be removed is her module's rule too.
- Any change to `projects`: its tables, its endpoints and its decisions are untouched.
