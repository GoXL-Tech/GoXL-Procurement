# ADR-0003: Administrative roles, Super Admin appointment and approval authority

**Status:** Accepted. Revised 22 Nov 2026 after founder review of PR #5. **Vendor
verification by the Platform Administrator superseded by ADR-0016 (25 Nov 2026):** each
company checks and approves its own vendors, and its Super Admin holds all rights.

## Roles
- **Super Admin** is a buyer-organisation designation, as in the reference. It administers
  its own organisation, appears in approval chains, and approves the buyer's vendor
  relationships (Layer B, ADR-0004).
- **Platform Administrator** is a provider-level role held by GoXL staff. It activates
  workspaces, assigns packages and entitlements, performs global vendor verification
  (Layer A), and has no access to a buyer's procurement data by default.

## Super Admin appointment policy (founder correction, 22 Nov 2026)
1. **First Super Admin — platform, once.** GoXL activation requires the Platform
   Administrator to name the initial Super Admin from the organisation's own active,
   contact-verified users. Appointment and activation happen in one transaction. The
   platform function refuses if the organisation already has a Super Admin, so the
   bootstrap is one-time.
2. **Further Super Admins — the organisation.** After activation, only an existing,
   active Super Admin may appoint or remove Super Admins (Access Control). Holding
   `access.manage` or any permission override is not enough.
3. **Audit.** Every appointment, removal, permission change, suspension (disable),
   re-enable and recovery step is an immutable audit event (`access.super_admin_appointed`,
   `access.super_admin_removed`, `access.roles_changed`, `access.user_disabled`,
   `access.user_enabled`, `access.recovery_*`).
4. **Last active Super Admin.** It cannot be removed, suspended or disabled. Enforced in
   the service and in the database:
   - the application role cannot update `users.status` directly; the only path is
     `access_set_user_status()`, which refuses to disable the last active Super Admin;
   - a deferred constraint trigger on `user_roles` refuses any change that leaves an
     active organisation with no *active* Super Admin, even for the owner role.
5. **Concurrency.** Every Super Admin change — service, status function and trigger —
   takes the same per-organisation advisory lock, so concurrent operations are serialised
   and cannot remove all Super Admins between them (tested, including a mutation check).
6. **Recovery.** If an organisation loses access to all Super Admin accounts, a recovery
   procedure exists (ADR-0014): explicit platform recovery authority, recorded identity
   verification, four-eyes approval, a code sent to the nominee's verified contact,
   notification of existing Super Admins with a cooling-off period, and full audit.
7. **No self-elevation.** Nobody changes their own roles, overrides, scopes or status;
   grants are limited to permissions the actor holds (re-resolved from the database);
   platform-only permissions are never effective in a tenant; recovery authority is never
   a role default.

## Other decisions
- Vendor relationship approval is the permission `vendors.relationship.approve`, default
  Super Admin (added with the vendors module).
- On a single-buyer installation, platform functions are held by a nominated customer
  user. Platform support access to tenant data is off by default.
