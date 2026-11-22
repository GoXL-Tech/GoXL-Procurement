# Open decision register

"Before" = the latest phase that can start without the answer. Each row has a recommended
default so work is not blocked on silence; a default becomes binding only when confirmed.

| ID | Decision | Recommended default | ADR | Before |
|---|---|---|---|---|
| D01 | Supply the prototype source, or confirm it does not exist | — (no default possible) | 0011 | Phase 1 frontend |
| D02 | Public product name; white-labelling allowed? | Meridian Procurement Suite; name configurable | 0001 | Phase 1 |
| D03 | Split Super Admin into Platform Administrator and Organisation Administrator | Yes | 0003 | Phase 1 |
| D04 | Is a self-registered buyer active immediately or after operator activation? | After operator activation | 0002 | Phase 1 |
| D05 | Package given to a newly registered buyer | None until assigned; optional trial package | 0002 | Phase 1 |
| D06 | Email only, or email and mobile OTP | Email only in Phase 1 | 0002 | Phase 1 |
| D07 | Email provider | Any transactional provider; simulated adapter until chosen | 0009 | Phase 1 |
| D08 | Hosting target for SaaS, and the database service | — | — | Phase 1 deployment |
| D09 | Who holds vendor-approval permission by default | Organisation Administrator and Procurement Manager | 0003 | Phase 2 |
| D10 | Add `INFO_REQUESTED` and `BLACKLISTED` relationship statuses | Yes | 0004 | Phase 2 |
| D11 | How relationships start: buyer invites, vendor applies, or both | Both | 0004 | Phase 2 |
| D12 | Searchable vendor directory, or invitation by GSTIN only | Minimal public card, details after acceptance | 0004 | Phase 2 |
| D13 | Does the platform operator vet vendors itself? | No; buyers decide | 0003 | Phase 2 |
| D14 | Required documents for buyer and vendor registration | GST certificate, PAN; cancelled cheque for vendors before first payment | 0002 | Phase 2 |
| D15 | Profile change after approval (GSTIN, PAN, bank) | Flags relationships for re-review; holds payments to new account | 0004 | Phase 2 |
| D16 | Company size model: three sizes or four presets | Four presets (superset) | 0006 | Phase 2 |
| D17 | Approval default values | From prototype source or owner; not guessed | 0006 | Phase 2 |
| D18 | Same user approving consecutive steps | Not allowed | 0006 | Phase 2 |
| D19 | Delegation and escalation of approvals | Out of first release; add later | 0006 | Phase 2 |
| D20 | Module granularity (38 modules for 70 capabilities) | As proposed | 0010 | Phase 1 |
| D21 | Per-business-model differences | Supply list; until then only EPC + GC switch-offs | 0007 | Phase 2 |
| D22 | GSTIN/PAN verification provider | Manual review, format check only | 0009 | Phase 2 |
| D23 | GSTR-2B source: file upload or GSP feed | File upload first | 0009 | Phase 5 |
| D24 | LLM provider and data-residency constraints | — | 0009 | Phase 3 |
| D25 | Market-rate data source | None identified; module stays manual-entry until chosen | 0009 | Phase 6 |
| D26 | Frontend: keep prototype framework, or controlled port if prototype is plain HTML | Depends on D01 | 0011 | Phase 1 frontend |
| D27 | Is the execution brief the requirements baseline in place of the missing PRD? | Yes; commit it to the repository | — | Phase 1 |
| D28 | Create a `main` branch so work can be reviewed as pull requests (access restored 22 Nov) | Create `main` from the current branch | — | Phase 1 |

## Confirmed by the product owner (22 Nov 2026)

| Decision | ADR |
|---|---|
| Buyers and vendors both self-register | 0002 |
| Vendors need buyer approval before procurement eligibility | 0002, 0004 |
| Global vendor profile with independent buyer-specific relationships (many-to-many) | 0004 |
| Record payments only; do not initiate bank payments | 0008 |
| Simulated integrations clearly marked; never presented as verified | 0009 |
| One codebase, one frontend, independent modules, configured packages; modular monolith | 0010 |
| Same frontend experience as the reference; no redesign | 0011 |
| AI never approves, awards, releases POs or pays | system-architecture §5 |
