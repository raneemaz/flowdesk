# Master audit: progress log

Audit target: branch `security/apply-patches` (all security patches plus the invitation flow, uncommitted), in the worktree `.claude/worktrees/apply-patches`. This is the release candidate. `main` lacks the patches and is noted only where it differs.

Environment: Windows 10, local only. Preview servers: backend on :5001 (schema `patchpreview`, Redis db 5), frontend on :5174. No staging or production access. Browser: the Claude built-in browser (Chromium) only.

Final report: [MASTER-AUDIT.md](MASTER-AUDIT.md).

## Phase 1: application map (done)

**Problem.** A multi-tenant business-operations SaaS for small businesses: employees, departments, tasks, customers and requests, invoices and payments, analytics, activity history, notifications, and AI weekly reports plus an assistant (spec `docs/FlowDesk_Specification.md`).

**Stack.**
- Backend: Flask with SQLAlchemy and Alembic, Postgres, Redis (sessions, rate limits, AI budgets), Celery (AI jobs and one beat schedule), WeasyPrint (PDFs), Anthropic (AI).
- Frontend: React 19, TypeScript, Vite, Tailwind v4, React Query, react-hook-form with zod.

**Roles.** Owner, Manager, Employee, Accountant, Customer Support (spec 7.2, `backend/app/authz/permissions.py`).

**Size.**
- Backend: 94 `/api` routes, 17 models, 1,674 backend tests.
- Frontend: 37 frontend routes, 280 frontend tests.

**Main workflows.**
- Sign-up: email-first, verification link, then name and password.
- Create an organization, then invite members.
- Departments, then the employee directory and profiles.
- Task lifecycle: To Do → In Progress → Under Review → Completed, plus Cancelled.
- Requests: New → Assigned → In Progress → Waiting → Resolved → Closed.
- Invoices: Draft → Sent → Partially Paid / Paid / Overdue / Cancelled, with payments.
- Analytics, AI report (Celery job), assistant.

**Background jobs.** Only one scheduled job (the hourly beat for weekly AI reports). Overdue invoices are refreshed on read. There are no deadline-reminder, overdue-task or invoice-overdue notification jobs (the spec's section 14 lists them).

**Documentation.** README, backend README, docs/API.md, docs/DATABASE.md, openapi.yaml, `backup_db.sh` and `restore_db.sh`. There is no seed or demo-data script (spec section 16 requires one).

## Phase log (all phases done 2026-12-26; details in MASTER-AUDIT.md)

| Phase | Status | Result |
|---|---|---|
| 1 Map | Done | Section 2 of the report |
| 2 Feature completeness | Done | F-02, F-07, F-08, F-14, F-15, F-20 |
| 3 Exploratory (browser) | Done | Invited-employee journey; session expiry (F-09); backend down (F-10); 404 (F-08) |
| 4 Workflows | Done | Task workflow passes; request workflow linear (F-04); payments irreversible (F-03) |
| 5 Functional | Done | 100-record caps (F-02); badge stale (F-12); export UI missing (F-14) |
| 6 Data integrity | Done | F-01, F-11, F-13, F-16, F-17; concurrency and idempotency pass |
| 7 Security | Done | 22/23 live checks pass; F-13; patches unmerged |
| 8 UX | Done | F-21, F-22, F-23 |
| 9 Accessibility | Done (automated plus keyboard) | F-24; contrast and screen reader NOT TESTED |
| 10 Errors | Done | F-09, F-10 |
| 11 Performance | Done (dev server) | About 30 ms p95 at volume; about 80 req/s single process; F-25 |
| 12 Compatibility | Done | Chromium and WebKit at desktop, tablet and phone sizes pass; Firefox NOT TESTED (would not launch) |
| 13 Production readiness | Done | F-05, F-06, F-18, F-19 |
| 14 Hidden gaps | Done | Report sections 8, 9 and 15 |
| 15 Cross-layer | Done | Export routes unused; currency mismatch; no missing endpoints |
| 16–17 Scoring, report | Done | 63/100; NOT READY |
| 18 Infrastructure | Done | Report, Phase 18 section |

## Test data left in the preview schema
`patchpreview` holds the bulk test data (20k tasks, 3k customers, 5k invoices, 60k activity rows, 20k notifications) and the accounts `preview-owner@example.com` and `preview-invitee@example.com`. It is safe to drop the schema; the `public` schema was never touched.

## Tools unavailable
- Firefox, Safari, Edge, and real mobile devices (Chromium with viewport emulation only).
- Screen readers (accessibility is checked via the accessibility tree and keyboard only).
- k6, Locust and Lighthouse: not installed. A Python load script is used instead.
- Any staging or production environment, backups on real infrastructure, and DNS/HTTPS.
