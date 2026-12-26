# FlowDesk: remediation log

One entry per finding as it's worked on. Each entry gives the reproduction, root cause, fix, changed files, tests run with exact results, workflow check, and final status. The plan is in [REMEDIATION-PLAN.md](REMEDIATION-PLAN.md); the original findings are in [MASTER-AUDIT.md](MASTER-AUDIT.md), unchanged.

## Baseline: 2026-12-26, before any remediation

- **Worktree:** `.claude/worktrees/apply-patches`. **Branch:** `security/apply-patches`. **HEAD:** `709ac5a`. 184 uncommitted paths, left untouched.
- **Preview:** backend :5001 (schema `patchpreview`, Redis db 5, development); frontend :5174. Both running.
- **Backend:** `pytest -q -x` with `DATABASE_URL=TEST_DATABASE_URL=<patchtest schema>`, `FLASK_ENV=testing`. Result: **1674 passed, 1 skipped** (14 min 3 s).
- **Frontend:** `npx vitest run`: **56 files, 280 tests passed**. `npx tsc -b --noEmit`: clean.
- **Findings re-checked against the code:** F-01..F-25 all still present (details in REMEDIATION-PLAN.md section 1).

## Entries

_None yet. Remediation has not started; waiting for approval and decisions D1–D4._
