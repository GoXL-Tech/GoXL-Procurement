# ADR-0003: Administrative roles and vendor approval authority

**Status:** Proposed. Needs confirmation.

## Context
The reference has one "Super Admin" who is at once the software owner (registers companies),
the company's top administrator (users, workflows, projects) and a business approver
(appears in approval chains, verifies vendors). With self-registration and many tenants
these are different people with different trust levels.

The execution brief says the buyer organisation's procurement administrator should be the
default vendor approver, "subject to confirmation of the final admin model".

## Proposal
Split the reference's Super Admin into two roles:

| Role | Belongs to | Can do | Cannot do |
|---|---|---|---|
| Platform Administrator | Provider | Tenants, packages, entitlements, platform health | Read a tenant's procurement data by default; act in approval chains |
| Organisation Administrator | A buyer (or vendor) organisation | Users, roles, projects, workflows, rules for its own organisation | See any other organisation |

- Where the reference's approval chains name "Super Admin", the production chain names
  Organisation Administrator. The screen label can stay configurable.
- Vendor relationship approval is a **permission**, `vendors.relationship.approve`, not a
  hard-coded role. Default holders: Organisation Administrator and Procurement Manager.
  Each buyer can reassign it in Access Control.
- The approver cannot be the same user who created the relationship request on the buyer
  side (separation of duties), unless the organisation has a single administrator.
- Platform support access to tenant data is off by default, time-limited when granted, and
  audited.

## Needs confirmation
1. The two-role split.
2. Default holders of vendor approval (Procurement Manager as well as the administrator?).
3. Whether the platform operator performs any vendor vetting of its own before a vendor
   appears to buyers (see ADR-0004).
