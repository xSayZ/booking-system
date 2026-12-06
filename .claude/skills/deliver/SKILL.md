---
name: deliver
description: Deliver one roadmap item (e.g. "/deliver P0-1") end-to-end through the agent team. Designer spec if UI is involved, then programmer implementation, then reviewer, looping until approved. Use when the user asks to work on, implement or finish a roadmap item or feature.
---

# Deliver a roadmap item with the agent team

Argument: a roadmap ID from `docs/ROADMAP.md` (e.g. `P0-1`) or a short feature description.
The main session is the **lead**. It coordinates and never writes product code itself.

## 1. Frame
- Read the item in `docs/ROADMAP.md` and its acceptance criteria. If it's a free-text feature,
  write acceptance criteria first and confirm them with the user.
- Create a branch: `git switch -c <type>/<id>-<slug>` (type is feat, fix, sec or chore).
- Decide which roles are needed:
  - UI layout, flow, copy or theming → **designer** first
  - any code → **programmer**
  - always → **reviewer**

## 2. Design (only if UI is involved)
Spawn `designer` with the item and acceptance criteria. Ask it for a spec in
`docs/design/specs/`. Show the user the spec's flow and wireframe, and get a go-ahead before
building if the change is user-visible and non-trivial.

## 3. Implement
Spawn `programmer` with the item ID, acceptance criteria, spec path (if any) and the instruction
to follow its report format. One item per programmer run.

## 4. Review loop (max 3 rounds)
Spawn `reviewer` on the branch diff. Pass it the item's acceptance criteria.
For UI changes, also spawn `designer` for a UX/A11y audit, in parallel with the reviewer.
- **APPROVE** (and designer OK) → go to step 5.
- **REQUEST CHANGES / NEEDS WORK** → send the findings verbatim to a programmer (or designer,
  for pure styling) run, then review again.
- **BLOCK**, or no approval after 3 rounds → stop and bring the open findings to the user.
  Don't keep looping.

## 5. Finish
- Run the CI checks locally once more (see `CLAUDE.md` → Commands) and report the real results.
- Update `docs/ROADMAP.md`: tick the item and add follow-ups the agents reported as new items.
- Commit only if the user has asked for commits in this session. Use Conventional Commits:
  `sec(auth): enforce admin role on admin routes (P0-1)`.
- Give the user a summary: what changed, the review verdict, checks run, and follow-ups.
