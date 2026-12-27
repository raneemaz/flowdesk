# FlowDesk: remediation plan

**Date:** 2026-12-26
**Source:** [MASTER-AUDIT.md](MASTER-AUDIT.md). The audit text is kept as it was; finding statuses are tracked here and in [REMEDIATION-LOG.md](REMEDIATION-LOG.md).
**Status:** Stages 0–8 committed on `security/apply-patches` (not pushed or merged); Stage 9 (release gate) done; see FINAL-REPORT.md. Per-finding statuses below match REMEDIATION-LOG.md.

## 1. Baseline (Phase 1 inspection)

| Item | Result |
|---|---|
| Worktree | `.claude/worktrees/apply-patches` |
| Branch | `security/apply-patches` |
| HEAD | `709ac5a` (same as `main`; nothing committed on the branch yet) |
| Uncommitted changes | 184 paths: security patches F6–F26 except F9, W1–W4, invitation acceptance, invoice precision fix, audit docs. Staged and unstaged changes are mixed. **These must not be reset, stashed or discarded.** |
| Preview backend | :5001; `DATABASE_URL` uses `search_path=patchpreview`; `REDIS_URL` uses db 5; `FLASK_ENV=development` (from `preview-backend.bat`) |
| Preview frontend | :5174 |
| Test database | schema `patchtest` (pytest wipes it; never the `public` schema) |
| Backend suite | 1674 passed, 1 skipped |
| Frontend suite | 56 files, 280 tests passed; `tsc -b` clean |

**Re-verification against current code:** every finding F-01..F-25 is still present.
- F-01: `invoices/service.py:620-646` and `analytics/service.py:333,630` sum with no currency grouping; `InvoiceFormPage.tsx:61` defaults to `"USD"`.
- F-02: 13 `perPage: 100` call sites (4 customer lists, 8 employee lists, 1 calendar).
- F-03: `payments/routes.py` has POST and GET only; `invoices/service.py:530` refuses to cancel once paid.
- F-04: `customer_requests/service.py` `_REQUEST_TRANSITIONS` is strictly linear.
- F-05: no Sentry, no request ID anywhere.
- F-06: `backup_db.sh:3-5` still points to the removed README Deployment section; no OPERATIONS doc.
- F-07: one beat entry (weekly AI sweep).
- F-08: no `path: "*"` and no `errorElement` in `router.tsx`.
- F-09, F-10: `queryClient.ts` has no global error handling; `client.ts:100` calls `response.json()` unguarded.
- F-11: `payments/schemas.py` `payment_date: date` has no upper bound.
- F-12: `refetchOnWindowFocus: false`, no `refetchInterval`.
- F-13: no `MAX_CONTENT_LENGTH`; task comment body explicitly unbounded.
- F-14: no frontend caller of `/export`.
- F-16: `models/department.py:28` has no unique constraint on name.
- F-17: invoice `currency` is a 3-character check only; no due ≥ issue check.
- F-18: only `/health`.
- F-19: CI has no Playwright, lint or dependency scan; `playwright.config.ts` uses `reuseExistingServer: true` on 5000/5173.
- F-20: `backend/scripts` has only backup and restore.
- F-23: no `beforeunload` or `useBlocker`.
- Celery: no `task_acks_late`.
- Member deactivation: `update_member` doesn't touch assignments.

## 2. Product decisions needed before the affected stage

The spec's §35 reserves some of these for the product owner, and the remediation brief says "Do not invent business rules", so I won't choose them myself.

| # | Question | Spec reference | Blocks | Recommendation |
|---|---|---|---|---|
| D1 | Currency policy: one currency per organization, or multi-currency invoices? | §35 #5 (open) | F-01, F-17, F-21 | **New invoices default to the organization's currency, and other currencies stay allowed. Every total is grouped by currency and labelled.** No data migration needed, existing invoices stay correct, and nothing is hidden. |
| D2 | Payment correction: void only, or credit notes too? Who may do it? | §35 #7 (open); Module 5 "corrections are controlled and auditable" | F-03 | **Void with a required reason, Owner and Accountant only.** The payment row stays visible, marked voided with who, when and why. It's excluded from totals and the invoice status is recomputed. After all payments are voided, the invoice can be cancelled. Credit notes come later. |
| D3 | Customer requests: allow non-linear moves? | FR-019 lists the states in one line; FD-037 says "only permitted status transitions succeed" | F-04 | **Add four transitions:** in_progress → resolved; waiting → in_progress; resolved → in_progress (reopen); new/assigned → closed (with a reason; Owner, Manager or Support only). Closed stays terminal. |
| D4 | Payment dates in the future? | not in spec | F-11 | **Refuse dates after today in the organization's timezone.** |
| D5 | Retention and deletion policy | §35 #10 (open) | F-15, F-25 retention part | Defer. I'll fix the policy wording and write an operator procedure only after you decide. |

## 3. Findings and remediation details

Format per finding:
- **FE**: affected frontend. **BE**: affected backend. **DB**: database impact. **Deps**: dependencies.
- **Fix**: proposed solution. **Risk**: regression risk. **Verify**: verification method.
- **Status**: current status. Statuses use the brief's set: NOT FIXED / FIXED AND VERIFIED / FIXED BUT NOT FULLY VERIFIED / PARTIALLY FIXED / BLOCKED / NOT APPLICABLE.

### Priority 1: security and data integrity

**B-0: Patches and invitation flow uncommitted** (release blocker, P0 on `main`)
- **FE/BE:** 184 paths.
- **DB:** 3 migrations, not yet applied anywhere but local schemas.
- **Fix:** commit the current state as a baseline commit on `security/apply-patches` before any remediation, so every fix below is a separate, reviewable diff. Merging to `main` and deploying are separate steps that you control.
- **Risk:** none to the code. Needs your explicit "commit".
- **Verify:** `git log` shows the baseline; the suite still passes.
- **Status:** FIXED AND VERIFIED, Stage 0 (baseline commit 50c3bcc on `security/apply-patches`; not merged to `main`).

**F-01: Totals mix currencies; form ignores organization currency** (P1, blocker)
- **FE:** `InvoiceFormPage`, `InvoiceListPage` summary, `AccountantDashboard`, `SummaryWidgets`, `AnalyticsPage` (finance tab).
- **BE:** `invoices/service.py` financial summary; `analytics/service.py` finance and overview money; `ai/snapshot.py` and assistant finance tools (they call the same services).
- **DB:** none; read-side only.
- **Deps:** D1; shares `formatMoney` with F-21.
- **Fix:** default the form to `organization.currency`. Aggregations `GROUP BY currency`, with the API returning `totals_by_currency` as a list and the existing scalar fields kept for one release, filled only when a single currency exists, so old clients don't break. The UI shows one line per currency.
- **Risk:** API shape change for analytics, dashboard and AI facts; the AI prompt needs updating so it doesn't add figures.
- **Verify:** pytest with EUR + USD invoices and payments, checking each total per currency. Vitest checks the labels and the default currency. A browser check reproduces the audit case (383.50 EUR + 1,000 USD).
- **Status:** FIXED AND VERIFIED (locally), Stage 1.

**F-11: Future-dated payments counted as collected** (P2)
- **BE:** `payments/schemas.py` or service (needs the organization timezone, so the check goes in the service).
- **DB:** none.
- **Deps:** D4.
- **Fix:** 422 if `payment_date` is after today in the organization's timezone. FE: `max` on the date input.
- **Risk:** timezone edge at midnight; a test for both sides is needed.
- **Verify:** pytest for today accepted, tomorrow refused, and the timezone boundary.
- **Status:** FIXED AND VERIFIED (locally), Stage 1.

**F-13: No request body or text size limit** (P2, security)
- **BE:** `config.py` (`MAX_CONTENT_LENGTH`, 1 MB); a 413 handler in `errors.py`; `max_length` 10,000 on descriptions, notes, comments and resolution notes in the tasks, customers, requests, invoices and payments schemas. The logo route keeps its own limit.
- **DB:** none; columns stay `Text`.
- **Deps:** none.
- **Risk:** existing rows over the limit can't be re-saved unchanged. I'll check whether the preview data has any.
- **Verify:** pytest: a 2 MB body gets 413 with the JSON envelope; 10,001 characters get 422; logo upload still works.
- **Status:** FIXED AND VERIFIED (locally), Stage 1.

**F-17: Due before issue accepted; any 3-letter currency accepted** (P3)
- **BE:** `invoices/schemas.py` create and update validators; the organization currency validator.
- **DB:** none (no constraint added to existing rows).
- **Deps:** D1 (the list of allowed currencies).
- **Fix:** due ≥ issue; currency in an ISO 4217 list (a static list in code, no new dependency).
- **Risk:** existing invoices with odd currencies stay readable; only writes are validated.
- **Verify:** pytest.
- **Status:** FIXED AND VERIFIED (locally), Stage 1.

**F-16: Duplicate department names** (P3)
- **BE:** department service: 409 on a duplicate active name, case-insensitive.
- **DB:** optional partial unique index. **Not added if duplicates already exist in your real data** (the migration would fail). Service-level check first.
- **Verify:** pytest.
- **Status:** FIXED AND VERIFIED (locally), Stage 8. Service-level check, no unique index (existing duplicates would block it). See REMEDIATION-LOG.md.

### Priority 2: release blockers and broken workflows

**F-03: No payment void; paid invoice can't be cancelled** (P1, blocker for paid use)
- **FE:** `InvoiceDetailPage`: a "Void payment" action with a reason dialog; voided rows shown struck through.
- **BE:** new `POST …/payments/{id}/void`; recompute in the payments service; `invoices/service.py` cancel allowed when the non-voided total is 0; activity log entry; permission `payments.void` (Owner, Accountant). Summaries and analytics exclude voided payments.
- **DB:** **additive migration**: `payments.voided_at`, `voided_by_membership_id`, `void_reason` (all nullable). No destructive change.
- **Deps:** D2; the F-01 aggregation code (both touch the same sums: do F-01 first).
- **Risk:** every `sum(Payment.amount)` must exclude voided rows. I'll grep and test each one. Idempotency keys stay unique.
- **Verify:** pytest: void → status recomputed → cancel allowed; a Manager or Employee gets 403; cross-tenant gets 404; a double void is idempotent; totals and analytics updated. Browser: record → void → cancel.
- **Status:** FIXED AND VERIFIED (locally), Stage 2.

**F-02: Pickers and calendar capped at 100** (P1, blocker)
- **FE:** a new `CustomerCombobox` and `EmployeeCombobox` (server `?search=`, debounced) replacing the 13 call sites. The calendar fetches every page of its range, or uses a count endpoint, and shows "+N more" per day.
- **BE:** confirm `search` exists on the customers and employees lists (customers has it; I'll check employees).
- **DB:** none.
- **Deps:** none.
- **Risk:** forms that pre-fill a selected customer outside the first page need that record fetched by id.
- **Verify:** vitest for each combobox; browser check with the 3,003 preview customers (pick #2,500) and the December calendar (3,397 tasks).
- **Status:** FIXED AND VERIFIED (locally), Stage 3.

**F-04: Linear request workflow** (P1)
- **BE:** `_REQUEST_TRANSITIONS` and the assignee subset; a reason is required for close-from-new/assigned.
- **FE:** `RequestDetailPage` status menu.
- **DB:** none.
- **Deps:** D3.
- **Risk:** analytics "resolution time" when reopened (use the last resolution).
- **Verify:** pytest per new edge and role; existing edges unchanged.
- **Status:** FIXED AND VERIFIED (locally), Stage 4.

### Priority 3: reliability and operations

**F-05: No error tracking, request IDs or alerting** (P1, blocker)
- **BE:** request-ID middleware (`X-Request-ID` in and out, in every log line and in Celery task headers); JSON log formatter in production; optional `sentry-sdk` initialized only if `SENTRY_DSN` is set, sending user and organization IDs only and no personal data.
- **FE:** optional `@sentry/react` behind `VITE_SENTRY_DSN`.
- **Deps:** none. **Partly BLOCKED:** a real Sentry project and DSN are external accounts I can't create; alerting is platform configuration.
- **Verify:** pytest checks the header echo and that log records carry the ID. The Sentry no-op without a DSN gets a unit test. Delivery: NOT VERIFIABLE locally.
- **Status:** FIXED BUT NOT FULLY VERIFIED, Stage 6. Real Sentry delivery and alert rules need accounts.

**F-06: No verified restore; operations docs removed** (P1, blocker)
- **Docs:** new `docs/OPERATIONS.md` covering deploy, migrate, roll back, back up, restore, Celery worker and beat on Render, env vars, secret rotation, and the incident checklist. Fix the `backup_db.sh` pointer.
- **Drill:** this database user can't create databases. I can drill a **schema-level** dump and restore (`patchpreview` → a new scratch schema, row counts compared). A full restore into a fresh database stays BLOCKED until a staging database exists.
- **Verify:** drill log with counts.
- **Status:** PARTIALLY FIXED, Stage 6. A full-database restore is BLOCKED until a staging database exists.

**F-18: Health ignores Redis** (P3)
- **BE:** `/health/ready` checks the database and Redis with short timeouts; 503 on failure.
- **Verify:** pytest with Redis mocked down; live check by pointing the preview at a dead Redis port.
- **Status:** FIXED AND VERIFIED (locally), Stage 6.

**F-09: Expired session leaves the shell up** (P2)
- **FE:** `QueryCache` and `MutationCache` `onError`: a 401 clears auth and redirects to `/login` with `from`.
- **Verify:** vitest; browser: revoke the session, click Tasks, land on /login, log in, return.
- **Status:** FIXED AND VERIFIED (locally), Stage 5.

**F-10: Outage looks like logout; non-JSON crashes parsing** (P2)
- **FE:** guarded parse in `client.ts` (`SERVER_UNAVAILABLE`); a network error, 502, 503 or 504 doesn't log you out; a "Can't reach FlowDesk" banner with retry.
- **Deps:** F-09 (same error plumbing).
- **Verify:** vitest; browser with the preview backend stopped.
- **Status:** FIXED AND VERIFIED (locally), Stage 5.

**Celery hardening** (audit Phase 18, row 11)
- **BE:** `task_acks_late=True`, `task_reject_on_worker_lost=True`, a visibility timeout above the longest job deadline. AI jobs are already idempotent by job id; I'll confirm before turning this on.
- **Verify:** pytest config test. A worker-kill test is possible locally (Memurai); I'll attempt it.
- **Status:** FIXED BUT NOT FULLY VERIFIED, Stage 6. The automatic redelivery sweep runs only on Linux.

**F-19: CI scope; e2e writes into the dev database** (P3)
- **CI:** Playwright job with Postgres and Redis services; ruff and eslint steps if their configs exist; Dependabot; `pip-audit` and `npm audit`.
- **E2E:** dedicated ports with `reuseExistingServer: false`.
- **Verify:** YAML lint locally. Running CI needs a push: NOT VERIFIED until you push.
- **Status:** FIXED BUT NOT FULLY VERIFIED, Stage 6. The CI workflow runs only after a push.

### Priority 4: missing specification requirements

**F-07: Reminders and overdue notifications** (P2; spec FR-038 and §14)
- **BE:** daily beat job using the hourly sweep in each organization's local time (same pattern as the weekly report). Notifications: deadline approaching (due tomorrow), task overdue, invoice overdue (finance roles), invitation received in-app (for existing users at invite time). Invitation expiry: status sweep. Idempotent via a unique key per (type, entity, recipient, date).
- **DB:** **additive migration**: a dedupe key column or unique index on notifications.
- **Verify:** pytest: two runs create one notification; timezone boundary; tenant scoping. A live beat run on the preview.
- **Status:** FIXED AND VERIFIED (locally), Stage 7. See REMEDIATION-LOG.md.

**F-20: No seed or demo data** (P3; spec §16)
- **BE:** `flask seed-demo` CLI that creates exactly the §16 dataset with fictional names. It refuses to run when `FLASK_ENV=production`, and refuses an organization that already has data.
- **Verify:** run it against a scratch schema; pytest for the production refusal.
- **Status:** FIXED AND VERIFIED (locally), Stage 7. See REMEDIATION-LOG.md.

**F-14: Export buttons missing** (P2; FR-035)
- **FE:** an Export menu (CSV, PDF) on each Analytics tab for permitted roles, using the existing routes. Also investigate the 422 seen on the overview export during the audit.
- **Verify:** vitest; browser download.
- **Status:** FIXED AND VERIFIED (locally), Stage 7. See REMEDIATION-LOG.md.

**F-15: No deletion or export tooling; policy over-promises** (P2)
- **Deps:** D5. Until then: reword the policy sentence about deletion (the activity log keeps titles).
- **Status:** BLOCKED on D5. The policy wording was fixed and verified in Stage 8; deletion and export tooling still wait for D5.

**Member deactivation leaves assignments** (audit section 9)
- **BE/FE:** on deactivation, return the counts of open tasks and requests, and offer reassignment in the UI. No automatic reassignment (that would be a business rule).
- **Status:** FIXED AND VERIFIED (locally), Stage 7. Reassignment is offered through links to the person's filtered task and request lists, where each item is reassigned with the existing assignee control; there is no bulk reassign. See REMEDIATION-LOG.md.

### Priority 5: UX, accessibility, compatibility

| ID | Fix | Verify | Status |
|---|---|---|---|
| F-08 | Catch-all 404 route, root `errorElement` with Reload and Home buttons | vitest; browser | FIXED AND VERIFIED (locally), Stage 5 |
| F-12 | Unread count: `refetchInterval` 60 s and refetch on focus | vitest | FIXED AND VERIFIED (locally), Stage 5 |
| F-21 | `formatMoney(amount, currency)` using `Intl.NumberFormat`, everywhere money is shown (done with F-01) | vitest | FIXED AND VERIFIED (locally), Stage 1 |
| F-22 | Collapse list filters behind a "Filters" button under the `md` breakpoint | Playwright mobile screenshots | FIXED AND VERIFIED (locally, Chromium), Stage 8 |
| F-23 | `useBlocker` and `beforeunload` on dirty invoice, task and request forms | vitest | FIXED AND VERIFIED (locally), Stage 5; invoice form only, dialogs not covered |
| F-24 | 24 px minimum (44 px on touch) for calendar "+" and board controls | Playwright target-size re-scan | FIXED AND VERIFIED (locally, Chromium), Stage 8 |

### Priority 6: performance

**F-25: Activity and notification lists scan and sort**
- **DB:** **additive migration**: composite indexes `(organization_id, created_at DESC)` on `activity_logs` and `(recipient_membership_id, created_at DESC)` on `notifications`. No index drops in this round; that comes later after measurement.
- **Verify:** `EXPLAIN ANALYZE` before and after on the preview data volume.
- **Status:** FIXED AND VERIFIED (locally), Stage 8. Additive migration `e5b1c7d2a904`; the retention part waits for D5. See REMEDIATION-LOG.md.


**F-26: Employee performance analytics runs about five queries per member** (P3; found in Stage 9)
- **BE:** `analytics/service.py` `get_employee_performance` loops over every active member. Replace with grouped queries (assigned counts and completion rows by assignee, names in one join). No schema change.
- **Verify:** the same response for a seeded org; query count independent of member count; p50 well under 100 ms at 122 members (now 472 ms).
- **Status:** FIXED AND VERIFIED (locally), after Stage 9. Five queries in total instead of five per member; endpoint p50 472 → 36 ms at 122 members. See REMEDIATION-LOG.md.

## 4. Dependencies

```
B-0 (baseline commit) ─► every stage (so each fix is its own diff)
D1 ─► F-01 ─► F-21 ─► F-03 (same money sums)   D1 ─► F-17
D2 ─► F-03        D3 ─► F-04        D4 ─► F-11        D5 ─► F-15
F-09 ─► F-10 (shared error plumbing)
F-05 request IDs ─► F-08 error boundary reporting (optional link)
F-07 needs migration ─► run after F-03's migration (linear Alembic history)
```

## 5. Stages

Each stage: reproduce → fix → tests → browser check → regression run → log entry → report to you. I'll stop and ask before anything destructive, anything needing external credentials, and every commit.

| Stage | Findings | Needs |
|---|---|---|
| **0** | B-0 baseline commit | Your "commit" |
| **1: money integrity** | F-01, F-21, F-11, F-17, F-13 | D1, D4 |
| **2: payment correction** | F-03 | D2; additive migration |
| **3: large-data pickers** | F-02 | — |
| **4: request workflow** | F-04 | D3 |
| **5: frontend resilience** | F-08, F-09, F-10, F-12, F-23 | — |
| **6: operations** | F-05, F-18, F-06, Celery hardening, F-19 | Sentry DSN and staging DB for full verification |
| **7: spec gaps** | F-07, F-20, F-14, member deactivation | additive migration (F-07) |
| **8: polish and performance** | F-16, F-22, F-24, F-25, F-15 wording | additive migration (F-25) |
| **9: verification and release gate** | Phases 4, 5, 8, 9 re-runs: workflows per role, tenant probe, security probe, load test, final report | — |

## 6. Proposed first implementation stage

**Stage 0, then Stage 1 (money integrity).**
- Money figures being wrong is the highest-severity open data-integrity finding.
- Its fixes are read-side or validation-only (no migration).
- F-03 depends on the same aggregation code.

Stage 1 changes:
- Backend: currency-grouped summaries in invoices, analytics and AI facts; future-payment refusal; due-date and ISO currency validation; body and text size limits.
- Frontend: organization-currency default; `formatMoney`; per-currency totals on the invoice list, accountant dashboard and finance analytics.
- Tests: about 15 new backend tests, about 6 frontend tests, full suites, and a browser check of the audit's 383.50 EUR + 1,000 USD case.
