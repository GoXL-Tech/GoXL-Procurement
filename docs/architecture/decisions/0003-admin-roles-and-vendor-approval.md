# ADR-0003: Administrative roles and approval authority

**Status:** Accepted in principle (founder brief v2.0 §7, §8). Details proposed.

## Decision
- **Super Admin** stays as a buyer-organisation designation, exactly as in the reference:
  it administers its own organisation (users, rules, workflows, projects, teams), appears
  in approval chains, and approves the buyer's vendor relationships (Layer B, ADR-0004).
- **Platform Administrator** is a separate provider-level role held by GoXL staff. It
  activates buyer workspaces, assigns packages and entitlements, and performs **global
  vendor verification** (Layer A). It has no access to a buyer's procurement data by
  default and never appears in a buyer approval chain.
- The founder brief calls the Layer A reviewer "the platform's authorised Super Admin". To
  avoid confusing the two roles (brief §7), the code and documents call that role Platform
  Administrator; the screen label can read "Platform Super Admin" if preferred.
- Vendor relationship approval is the permission `vendors.relationship.approve`, held by
  default by Super Admin; the reference's JM p.13 "Super Admin verifies; Procurement
  browses" sets this default. Each buyer may grant it to others in Access Control.
- On a single-buyer (customer-hosted / managed) installation, Platform Administrator
  functions are held by a nominated customer user, normally its Super Admin.
- Platform support access to tenant data is off by default, time-limited, and audited.

## Open
D09: should Procurement Manager also hold vendor-relationship approval by default?
D13: may a buyer choose to work with a vendor that the platform has not yet verified
(e.g. its own long-standing supplier)? Founder brief §8 says unverified vendors must not
participate; recorded as the rule unless the founder relaxes it.
