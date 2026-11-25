# PR sequence and branch strategy

Status: proposed for founder review (22 Nov 2026).

## Current state (honest)
- PRs #1–#5 are open, stacked, unmerged. `main` = Phase 0 revision 3.
- PR #5's branch has **two local commits not yet on GitHub** (`03e81de`, `7871622`);
  GitHub access from this session has been failing ("repository not found").
- This planning set lives on a **local docs-only branch** `claude/ayush-architecture-plan`
  stacked on PR #5's head. It is not pushed and has no PR, so it does not compete with
  PR #5; it will be offered for review after PR #5 is resolved.

## Order

| Step | PR | Owner | Contents | Gate before next |
|---|---|---|---|---|
| 0 | #1 → #5 | Ayush | Phase 0 docs, foundation, identity, organisations, access + Super Admin policy | Founder review, CI green, merged in order |
| 1 | docs | Ayush | This architecture plan (ownership, dependencies, specs, contracts, registers) | Founder approval |
| 2 | 5b | Ayush (foundation) | Org chart (wizard step 3), user invitations | Review |
| 3 | #6 | Ayush (foundation) | Approval engine (ADR-0012) with founder seeds | Review |
| 3b | relay | Ayush (foundation) | Outbox relay and idempotent consumer framework (events are written today but never delivered) | Review — needed before any event-driven integration |
| 4 | #7 | **Aarya** | Vendors (global profile, Layer A/B) | Aarya's review process |
| 5 | A1 | Ayush | `documents` + `ai_gateway` (simulated provider labelled, production-refused) + deterministic parsing library | Review |
| 6 | A2 | Ayush | `projects` platform module | Review |
| 7 | A3 | Ayush | `materials` (catalogue, project lines, import) | Review; BRG-M1–M3 answered |
| 8 | A4 | Ayush | `services` | Review |
| 9 | A5 | Ayush | `capex` drafts, step 1, BOQ import (CSV / XLSX / paste / template; workbook BOQ sheet) | BRG-P4/P5 answers for those parts |
| 10 | A6 | Ayush | Tender documents and extraction review (deterministic text + simulated suggestions) | — |
| 11 | A7 | Ayush | Step 3 CAPEX, step 4 departments and team, atomic create, calendar, events | BRG-Q2 (rounding) **must** be answered |
| 12+ | A8… | Ayush | Requisitions (needs #6), RFQ + quotations (needs #7 contract X1, X2), negotiation, purchase orders | Specs reviewed per module |

Steps 2–3 (foundation) and Aarya's #7 can proceed in parallel with steps 5–8 once PR #5
is resolved, because A1–A4 depend only on merged foundation. Nothing in Workstream A
that needs the approval engine (requisitions onward) starts before #6 is reviewed.

GitHub assigns PR numbers in creation order, so "A1…A7" are labels; the PR titles carry
them (e.g. "A2 — projects platform module").

## Branches
- **Naming:** `claude/ayush-<label>-<slug>` for Ayush's work (e.g.
  `claude/ayush-a2-projects`); Aarya's work uses her own prefix. Foundation work keeps
  `claude/phase1-<slug>`.
- **Worktree:** Ayush's business modules in a separate worktree
  (`../GoXL-Procurement-ayush`) so foundation fixes on PR branches never mix with module
  work.
- **Base:** while the stack is unmerged, a new branch starts from the head of the PR it
  depends on and its PR targets that branch; GitHub retargets it to `main` when the base
  merges. Once #1–#5 are merged, new branches start from `main`.
- **Updating:** merge the base into the head (no rebase or force-push on a branch with an
  open PR or one someone else uses).
- **Never** commit to another developer's branch. Cross-workstream changes are proposed to
  the owner (issue or PR comment), not pushed.
- **Shared files** (`app/main.py`, `alembic.ini`, harness, architecture docs): one-line,
  owner-scoped changes; conflicts resolved by the coordinator.

## Every PR
Area report (scope, modules, database, security, acceptance tests) in the description;
ruff, mypy --strict, full suite, boundary and tenant-isolation tests run and reported;
CI result reported from GitHub; registers updated when a decision or gap is touched.
