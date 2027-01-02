# Module specification — `projects` (platform)

Owner: **Ayush** · Consumers: capex, requisitions, rfq, purchase orders (Ayush); Project
Teams (Savitri); approvals and reports (Aarya) · Sources: founder journey PDF p.14–19,
screens 07a–07d, 08 and 09; ADR-0015 (projects is a platform module).

## Why it is a platform module

A project is the spine of the buying flow: requisitions, CAPEX, RFQs, orders, deliveries
and every report hang off one. If it were optional, almost everything would hard-depend on
it anyway. It is always installed, like identity and access.

## Built

| Area | What it does |
|---|---|
| The project | Code (unique per company, not globally), name, business model (EPC, civil & infrastructure, manufacturing capex, other), client, contract value in paise, duration in months, start date, state and location. State is kept because vendor matching uses proximity. |
| Status | `draft` → `active` → `on_hold` / `closed`. A project goes live only when its departments' CAPEX shares total 100%. A closed project cannot be edited. |
| Departments | Name, head, CAPEX share. Shares are **basis points** (10000 = 100%), so 12.5% is exact and "must total 100%" is integer arithmetic, never a float comparison. |
| Writing departments | The whole set of a project is replaced in one call, as the setup wizard does (JM p.16), so the shares are never half-valid. A rejected write changes nothing. A department that stays keeps its id (named by `id`, or by its name), because requisitions and budgets point at it; one that already has requisitions cannot be removed (409), only renamed or given 0%. |
| The team | A person may hold several roles on one project. Assigning is what the founder means by "each person then sees only their assigned projects" (JM p.17–18). |
| One assignment, one truth | Assigning a member also grants that person the `project` scope in `access`, because the approval engine decides whether a Project Manager or Engineer-in-charge may act from those scopes. Removing the last role on a project revokes the scope; removing one of two roles does not. |
| Who sees what | `projects.view_all` (CEO, procurement, finance) sees every project of the company. Everyone else sees only the projects they are on. A project you may not see answers **404, not 403**, so a company's project list cannot be probed. |
| Colleagues only | A member or department head must be an active user of *this* company, checked under RLS. `access.user_active` answers globally — it is SECURITY DEFINER for a pre-authentication check — so it is **not** the right test and is not used here. |
| Events | `projects.created`, `projects.status_changed`, `projects.member_assigned`, `projects.member_removed`, all v1, delivered by the relay. Notifications (Savitri) is the first expected consumer. |

## Endpoints (`/api/v1/projects`)

```
GET    /projects                       list (scoped)          projects.view / view_all
POST   /projects                       create                 projects.manage
GET    /projects/{id}                  detail + share total   projects.view / view_all
PATCH  /projects/{id}                  edit                   projects.manage
POST   /projects/{id}/status           draft/active/hold/close projects.manage
GET    /projects/{id}/departments      list                   projects.view / view_all
PUT    /projects/{id}/departments      replace the set        projects.manage
GET    /projects/{id}/team             who is on it           projects.view / view_all
POST   /projects/{id}/team             assign a role          projects.team.manage
DELETE /projects/{id}/team/{user}/{role} remove a role        projects.team.manage
```

`code` and `business_model` cannot be changed after creation: other modules' records point
at the project by id but people read the code, and a BOQ already priced against one
business model should not silently become another.

## Public interface

```
exists / get / visible / require_visible / listing / sees_every_project
departments / department / total_share_bp / set_departments
team / members / is_member / projects_of
create / update / set_status / assign / remove
```

**This answers open question O-2.** Project Teams is Savitri's screen, but project members
live here. She builds the screen on `projects.public` (`team`, `assign`, `remove`,
`set_departments`) and writes no migration; the boundary checks keep it that way.

## Data

| Table | Holds |
|---|---|
| projects | the project; `code` unique per organisation |
| project_departments | name, head, CAPEX share in basis points; unique name per project |
| project_members | (project, user, role); a person may hold several roles |

Forced RLS on `org_id` everywhere. `created_by` and `assigned_by` carry no foreign key, as
everywhere else in this codebase: the record must outlive the person. A *membership* does
(`project_members.user_id`, cascading), because someone who is gone is not on a team.

## Not built yet

1. **Sites and stores.** Project Teams also adds sites and stores (JM p.17–18), and
   `access` already has `site` and `store` scope types. They are not here, because stock
   and stores belong to Aarya's Inventory & Assets and a site is referenced by requisitions
   and deliveries. **Who owns them is an open question (see O-6 below); nobody is building
   them today.**
2. **The setup wizard** (business model, BOQ upload, tender extraction, CAPEX plan,
   procurement calendar) is `capex`, not this module. This module is what the wizard
   writes into at the end.
3. **Budget figures.** Projects & Budget shows tender value, CAPEX, committed and actual.
   Only the contract value lives here; the rest is computed by `capex` and the ordering
   modules once they exist.
4. **Department Views' numbers** (open requisitions, committed against allocation) need
   requisitions and orders. The department record and its CAPEX share are ready for them.
5. **Reopening a closed project** is possible through the status endpoint but has no rule
   about what it does to closed CAPEX; that waits for `capex`.

## Questions

| # | Question | Now |
|---|---|---|
| O-6 | Who owns **sites** and **stores** — projects, or Aarya's inventory? Project Teams needs both and neither exists. | Nobody. Raised with the team. |
| P1 | May a project's CAPEX shares be changed once requisitions exist against them? | Allowed; no rule yet. |
| P2 | Should closing a project block new requisitions automatically? | Status is recorded; no module enforces it yet. |
| P3 | Is a person on a project always an active user, or may a leaver stay for history? | A leaver's membership cascades away with the user row. |
