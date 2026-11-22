# Source material checklist

Updated 22 Nov 2026 (revision 3, founder brief v2.0). "Location" is where a copy lives in this repository, if any.

## Received

| Item | Version | Location | Notes |
|---|---|---|---|
| Founder brief v2.0 ("Master Product & Execution Prompt — Go Procurement Suite") | 2.0, 22 Nov 2026 | chat message; summarised in `docs/founder-requirements/` | Primary direction. Supersedes the earlier execution brief |
| Earlier execution brief ("Master Execution Prompt — Meridian") | 22 Nov 2026 | chat message only | Superseded where it differs |
| Claude Code Implementation Plan (PDF) | 1.0 | not committed | Received twice, identical. §11 prompt truncated |
| Testing Manager Playbook (PDF) | 1.0 | not committed | §11 prompt truncated |
| User journey and screen map (PDF, 33 pp.) | 17 Nov 2026 | not committed | Screens 18–22 show placeholders instead of images |
| Screen Flow walkthrough (HTML) | — | screenshots extracted | 40 screenshots, 1200×750, desktop only |
| Journey diagram (`Procurement-Suite-user-journey.png`) | — | received inline in chat, not as a file; transcribed in `six-stage-journey.md` | Six-stage overview |
| Reference screenshots | — | `docs/reference/screens/` (40) | Two show demo passwords |

## Missing — blocking

| # | Item | Blocks |
|---|---|---|
| M1 | **Reference app source** (the Go Procurement Suite reference app, branded with the example tenant "Meridian": HTML/CSS/JS or framework project, including its simulated data) | Frontend technology decision, visual parity, tokens, approval default values, the 11 unspecified screens, Phase 1 frontend shell |
| M2 | ~~PRD~~ — resolved: founder brief v2.0 is the baseline; `docs/product/PRD.md` derived from it | — |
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
| M10 | ~~Approval defaults~~ — resolved from JM p.2–3 and screenshot 03, except G1, G2 | ADR-0006 |
| M11 | AI golden-set documents: sample tenders, BOQs, quotations (PDF, scans, Excel), invoices, GSTR-2B files | AI evaluation (playbook §7) |
| M12 | Integration provider choices and credentials (email first) | ADR-0009 |
| M13 | Brand assets: Go Procurement Suite logo and colour tokens (the screen-flow page uses GoXL green #1B4332 and lime #C8E600; the app screenshots use a navy sidebar) | ADR-0001 |
| M14 | Original application source for the 7 menu groups' full navigation (sidebar is cut off below "Bulk Orders & Call-offs" in every screenshot) | Frontend |

## Repository state

`ayush-kumar-24/GoXL-Procurement` was unreachable from this session for part of 22 Nov 2026
and access was restored the same day. Branch `claude/exciting-wright-nmaspm` is the only
branch and is the repository's default; there is no `main` to open a pull request against.
