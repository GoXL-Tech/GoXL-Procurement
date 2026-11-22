# Source material checklist

Updated 22 Nov 2026. "Location" is where a copy lives in this repository, if any.

## Received

| Item | Version | Location | Notes |
|---|---|---|---|
| Execution brief ("Master Execution Prompt") | 22 Nov 2026 | chat message only | Should be committed as `docs/product/execution-brief.md` if it is to be the requirements baseline |
| Claude Code Implementation Plan (PDF) | 1.0 | not committed | Received twice, identical. §11 prompt truncated |
| Testing Manager Playbook (PDF) | 1.0 | not committed | §11 prompt truncated |
| User journey and screen map (PDF, 33 pp.) | 17 Nov 2026 | not committed | Screens 18–22 show placeholders instead of images |
| Screen Flow walkthrough (HTML) | — | screenshots extracted | 40 screenshots, 1200×750, desktop only |
| Journey diagram (image) | — | not committed | Six-stage overview |
| Reference screenshots | — | `docs/reference/screens/` (40) | Two show demo passwords |

## Missing — blocking

| # | Item | Blocks |
|---|---|---|
| M1 | **Reference app source** (the "Meridian Procurement Suite" prototype: HTML/CSS/JS or framework project, including its simulated data) | Frontend technology decision, visual parity, tokens, approval default values, the 11 unspecified screens, Phase 1 frontend shell |
| M2 | **Product Requirements Document** (cited by the plan as "PRD release gates") | Release criteria; precedence of rules |
| M3 | Decisions in `open-decisions.md` marked "before Phase 1" | Phase 1 backend |

## Missing — needed later

| # | Item | Needed by |
|---|---|---|
| M4 | Full text of plan §11 and playbook §11 prompts | Confirm nothing beyond the rest of the documents |
| M5 | Screens or written behaviour for: CEO Summary, Dashboard, Projects & Budget, Market Rate Intelligence, Bulk Orders & Call-offs, Service Orders, Inventory & Assets, Analytics & Reports, Past Data & Forecast, Notification Center, AI Procurement Assistant | The phase that builds each |
| M6 | Six Vendor Portal tabs; service and store-item requisition forms; Receive Material sub-tabs; Designation defaults tab | Phases 2–5 |
| M7 | Mobile (390×844) reference for every screen, or confirmation that the prototype's own responsive CSS is the reference | Visual regression |
| M8 | Full list of the 26 modules and 16 rights in Access Control, and the 13 designations' default permissions | RBAC seed data |
| M9 | Per-business-model differences (EPC, civil, manufacturer, general contractor) | ADR-0007 |
| M10 | Approval ladder default values | ADR-0006 |
| M11 | AI golden-set documents: sample tenders, BOQs, quotations (PDF, scans, Excel), invoices, GSTR-2B files | AI evaluation (playbook §7) |
| M12 | Integration provider choices and credentials (email first) | ADR-0009 |
| M13 | Brand assets: logo, product name decision | ADR-0001 |

## Repository state

The GitHub repository `ayush-kumar-24/GoXL-Procurement` was reachable on 21 Nov 2026 and
branch `claude/exciting-wright-nmaspm` was pushed then. On 22 Nov 2026 the repository
returns "not found" to this session (renamed, deleted, or access withdrawn), and it no
longer appears in the list of repositories this session can reach. Work is committed
locally; it cannot be pushed until access is restored.
