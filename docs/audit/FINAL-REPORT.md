# FlowDesk: remediation final report

**Date:** 2026-12-27
**Branch:** `security/apply-patches`, 9 commits ahead of `main` (`50c3bcc` … `bc7b99a`). Not pushed, not merged, not deployed.
**Sources:** [MASTER-AUDIT.md](MASTER-AUDIT.md) (the audit, 63/100, NOT READY), [REMEDIATION-PLAN.md](REMEDIATION-PLAN.md) (statuses), [REMEDIATION-LOG.md](REMEDIATION-LOG.md) (evidence per finding).

**Everything below was verified locally.** Nothing has run in production or staging. Where a check needed an account, a staging database or a Linux host that I don't have, it says so.

## 1. Verdict

**READY FOR STAGING. Not yet ready for production with real customers.**

Every audit release blocker is fixed in code and verified locally. What stands between this branch and production is verification that needs real infrastructure, plus one open product decision:

1. Merge and deploy the branch to a staging environment, and run `flask db upgrade` (6 additive migrations).
2. On staging: a full-database restore drill (F-06), real Sentry delivery with alert rules (F-05), the CI workflow on GitHub (F-19), Celery's redelivery on Linux, and a gunicorn load test.
3. **D5 (retention and deletion).** The Privacy Policy promises access, copy and deletion, but there's no tooling for any of them. Launching to real customers with that promise unbacked is a legal risk, not a code risk. Either build an operator procedure or soften the promise before launch.

## 2. Readiness score

The audit's ten categories and weights are unchanged. Scoring: 1 = passed, 0.5 = partly met; untested items excluded. Where the audit didn't list its items (UX, data integrity, error handling, production readiness), I treated its open findings in that category as the failed items, and say so in the basis column.

| Category | Weight | Audit | Now | Basis now |
|---|---:|---:|---:|---|
| Business logic and workflows | 20% | 54% | 100% | 12 of 12: request workflow (D3), payment correction (D2), reminders, date rules and currency now pass; cancel rules pass (cancel after void) |
| Functional completeness | 15% | 45% | 95% | 9.5 of 10: 404, export UI, pickers past 100, calendar, seed now pass; PDF still partial (exports checked by bytes, invoice PDF not opened visually) |
| Security and authorization | 15% | 94% | 98% | 23.5 of 24: body limit now 413; "patches unmerged" stays partial until the branch is deployed |
| UX and usability | 10% | 45% | 95% | Audit findings F-08, F-09, F-10, F-12, F-21, F-22 fixed; F-23 half (invoice form only, dialogs not covered) |
| Data integrity | 10% | 55% | 95% | F-01, F-11, F-13, F-17 fixed; F-16 half (service check without a database constraint; a simultaneous-create race remains) |
| Error handling and recovery | 5% | 43% | 93% | 6.5 of 7: F-08, F-09, F-10 fixed; F-05 half (real Sentry delivery unverified) |
| Performance and scalability | 10% | 75% | 92% | 5.5 of 6: F-25 and F-26 fixed; production capacity still untested |
| Accessibility | 5% | 90% | 100% | 5 of 5 tested: F-24 fixed; contrast and screen readers still untested |
| Compatibility and responsiveness | 5% | 100% | 100% | 5 of 5 tested configurations; Stage 8 layout changes rechecked in Chromium only |
| Production readiness | 5% | 45% | 80% | 8 of 10: F-18, F-20 and migration downgrade testing fixed; F-05, F-06 and F-19 each half (need accounts, staging or a push) |
| **Overall** | | **63** | **96 / 100** | |

**The score does not override section 1.** It measures what is built and locally proven; the remaining risk sits in the deployment and in D5, which the categories barely weigh.

## 3. Stage 9 verification (re-runs of audit phases 4, 5, 8 and 9)

### Per-role workflows: 35 of 35 passed

Run against a scratch server (port 5003, schema `demoseed`, Redis DB 7), logged in as each demo role:

- **Owner:** opens tasks, invoices, requests, finance analytics, activity and members; a duplicate department name is refused (409).
- **Manager and Employee:** the manager creates and assigns a task; the employee starts and submits it but can't approve it (403); the manager approves. The employee's task list holds only their own tasks. The manager can't see finance analytics or invoices.
- **Accountant:** creates, issues and part-pays an invoice (status partially paid). A manager's void is refused (403); a void without a reason is refused (422); the accountant's void with a reason works, the status goes back to sent, and the invoice can then be cancelled. Can't create tasks or see requests.
- **Customer Support and assignee (D3):** the assignee starts, waits for the customer and resumes, but can't resolve. Support resolves from in progress, reopens, resolves and closes; closed is terminal; an early close needs a reason. Support and employees can't see invoices; employees can't create customers.

Not covered: each role's UI was not driven in the browser in this stage. The frontend's role gating is covered by vitest, and the API, which is the authorization boundary, was exercised for every role.

### Tenant and security probe: 62 of 62 passed (after two expectation corrections)

The audit's probe, re-run against the preview with updated expectations where the product changed (void exists; duplicate departments refused), plus new checks for the routes added since:

- **Tenant isolation, 9 of 9:** TN-1..6 as in the audit, plus TN-7 (void another organization's payment), TN-8 (move another organization's request) and TN-9 (search another organization's customers), all 404.
- **Authorization, 8 of 8:** AZ-1..7, plus AZ-8 (an employee can't void).
- **Workflows, data rules, money, memberships, sessions:** all pass, including a 2 MB body answered with 413, CSRF refusal, server-side logout, security headers and 8 parallel payments on an 80.00 invoice accepting exactly 2 (60.00 paid).
- **Two first-run "failures" were wrong expectations, verified as correct behaviour:**
  - FN-17: a second void returns 200 and changes nothing (first reason, time and person kept; one activity entry). Idempotent by design, as the Stage 2 code documents.
  - FN-12: an empty **draft** invoice can be saved, but issuing it is refused (422 "Cannot issue an invoice with no line items."). The audit recorded the same result but never raised it as a finding; the spec sets no rule for drafts.

### Dependencies

- `npm audit` (all and production-only): 0 vulnerabilities.
- `pip-audit==2.9.0 -r requirements.txt`, the CI command, run for the first time (the audit couldn't): no known vulnerabilities, 1 ignored (GHSA-rr9w-vmjp-9cg9, Pillow ImageMath; no fixed release; nothing calls ImageMath; reason recorded in `ci.yml`).

### Load test (the audit's script, unchanged; Flask dev server, single process, same machine)

| Endpoint | Audit p50 / p95 ms | Now p50 / p95 ms |
|---|---:|---:|
| tasks list | 31 / 39 | 26 / 36 |
| invoices list | 21 / 35 | 24 / 33 |
| customers list | 15 / 31 | 32 / 34 |
| financial summary | 21 / 36 | 38 / 53 |
| analytics overview | 44 / 50 | 52 / 63 |
| **analytics employees** | **32 / 48** | **472 / 529** before F-26; **36 / 56** after |
| analytics finance | 35 / 47 | 51 / 67 |
| activity | 32 / 51 | 18 / 37 |
| notifications | 26 / 32 | 21 / 35 |

| Parallel clients | Audit req/s, p95 | Now req/s, p95 | Errors now |
|---:|---:|---:|---:|
| 1 | 36, 44 | 31, 60 | 0 |
| 5 | 83, 91 | 73, 115 | 0 |
| 10 | 79, 189 | 59, 185 | 0 |
| 25 | 74, 411 | 60, 522 | 0 |
| 50 | 68, 803 | 63, 890 | 0 |

- **No errors at any level**, and the server recovered immediately, as in the audit.
- Throughput is 10–20% lower. Likely contributors: Stage 6's per-request ID and structured logging, the currency-grouped summaries (Stage 1), and a dev server on a shared machine (one 2.1 s p99 outlier at 10 clients). This is indicative only; the production figure needs gunicorn on staging.
- **F-26 is not a code regression.** The function is unchanged; the preview organization grew from 2 to 122 members when I added test employees in Stage 3 to check the 100-record caps. It was a real scaling defect, fixed after the gate (below).

## 4. New finding

### F-26: Employee performance analytics runs about five queries per member

- **Type:** Performance. **Sev:** P3 now, P2 past a few hundred members. **Conf:** High (measured, code read).
- **Evidence:** `get_employee_performance` (`backend/app/analytics/service.py:382`) loops over every active member and runs five queries for each: membership lookup, name, assigned count, completions and overdue count. About 3.9 ms per member: 472 ms at 122 members; roughly 2 s at 500 (extrapolated).
- **Fix (after your go-ahead):** five queries in total, whatever the member count: the member ids (unchanged), names in one join, and assigned counts, completion rows and overdue counts each grouped by assignee. The per-member arithmetic, the member order and the skipping of a foreign target id are unchanged. No schema change.
- **Tests:** `test_analytics_employee_queries.py` (2). A parity test compares the result with a frozen copy of the old implementation across every scope (all members, one target, an inactive target, a foreign target, `OWN`) on data with in-period and out-of-period, overdue, cancelled, unassigned and other-organization tasks. A query-count test went from 24 queries for 4 members and 84 for 16 (old code) to 5 for both. The 177 analytics, export and AI tests that call this function pass.
- **Live (preview, 122 members, 20,002 tasks):** the old and new implementations give identical results (the preview has no completions in the period, so those fields rely on the unit parity test). The function takes 28 ms instead of 601 ms; the endpoint's p50 went from 472 to 36 ms, p95 from 529 to 56 ms.
- **Status:** FIXED AND VERIFIED (locally).

## 5. Status of every finding

| Finding | Status |
|---|---|
| B-0 Baseline commit | FIXED AND VERIFIED (branch only; not merged to `main`) |
| F-01 Mixed-currency totals | FIXED AND VERIFIED (locally) |
| F-02 100-record caps | FIXED AND VERIFIED (locally) |
| F-03 Payment correction | FIXED AND VERIFIED (locally) |
| F-04 Linear request workflow | FIXED AND VERIFIED (locally) |
| F-05 Error tracking and alerting | FIXED BUT NOT FULLY VERIFIED (needs a Sentry account) |
| F-06 Verified restore and operations docs | PARTIALLY FIXED (full restore BLOCKED on staging) |
| F-07 Reminders | FIXED AND VERIFIED (locally) |
| F-08 404 and error screen | FIXED AND VERIFIED (locally) |
| F-09 Expired session | FIXED AND VERIFIED (locally) |
| F-10 Outage vs logout | FIXED AND VERIFIED (locally) |
| F-11 Future payment dates | FIXED AND VERIFIED (locally) |
| F-12 Notification refresh | FIXED AND VERIFIED (locally) |
| F-13 Size limits | FIXED AND VERIFIED (locally) |
| F-14 Export buttons | FIXED AND VERIFIED (locally) |
| F-15 Deletion and export rights | BLOCKED on D5 (policy wording fixed) |
| F-16 Duplicate department names | FIXED AND VERIFIED (locally; no database constraint) |
| F-17 Date order and ISO currency | FIXED AND VERIFIED (locally) |
| F-18 Readiness check | FIXED AND VERIFIED (locally) |
| F-19 CI scope and e2e isolation | FIXED BUT NOT FULLY VERIFIED (runs only after a push) |
| F-20 Seed data | FIXED AND VERIFIED (locally) |
| F-21 Money formatting | FIXED AND VERIFIED (locally) |
| F-22 Mobile filters | FIXED AND VERIFIED (locally, Chromium) |
| F-23 Unsaved changes | FIXED AND VERIFIED (invoice form only; dialogs not covered) |
| F-24 Touch targets | FIXED AND VERIFIED (locally, Chromium) |
| F-25 List indexes | FIXED AND VERIFIED (locally; retention part on D5) |
| F-26 Employee analytics queries | FIXED AND VERIFIED (locally) |
| Celery hardening | FIXED BUT NOT FULLY VERIFIED (redelivery sweep needs Linux) |
| Member deactivation | FIXED AND VERIFIED (locally; no bulk reassign) |

Final suites after the F-26 fix: backend 1860 passed, 1 skipped (Stage 8: 1858 + 2 new); frontend 356 passed; `tsc` clean; production build OK; OpenAPI valid.

## 6. Deployment order

1. Merge `security/apply-patches` into `main` (review the 9 commits; each stage is one commit).
2. Set the new configuration before the first deploy: the Sentry DSN (optional but recommended), the Celery queues `ai_interactive,ai_scheduled` and a Beat process (reminders run hourly at minute 5), and the earlier pending items in `docs/OPERATIONS.md` (Turnstile, trusted proxy).
3. Take a backup. Run `flask db upgrade` (6 migrations: email verification, organization creator, stored logos, payment void fields, notification dedupe key, list indexes). The last builds its indexes `CONCURRENTLY`, so it doesn't block writes.
4. Deploy web, worker and Beat together. Check `/api/v1/health/ready` reports database and Redis OK.
5. Smoke test: log in, open each list, record and void a test payment on a test invoice, create a request and move it through D3's paths.

## 7. Rollback plan

**Two facts decide every rollback:**

1. **Code from before this release can't run on the upgraded schema.** Migration `3c9e5b7a1d42` renames `organizations.logo` to `legacy_logo_url`, and `main`'s model still maps `logo`. Every request that loads an organization would fail. (Checked against `main:backend/app/models/organization.py`.)
2. **Every commit on this branch can run on the upgraded schema.** From `50c3bcc` on, the code uses the new name, and the other five migrations only add nullable columns, tables and indexes.

So the default is: **roll back within the branch, never below `50c3bcc`, and leave the schema at head.** Schema downgrades exist and are tested (`test_migrations.py`), but they destroy data (stored logos, void reasons, pending registrations), so use them only on a copy.

| Situation | Action |
|---|---|
| A later stage misbehaves | Redeploy the last good stage commit (each stage is one commit: `git log --oneline main..security/apply-patches`). Schema stays at head. |
| **Any payment has been voided** | Don't roll back below `4757076` (Stage 2). Earlier code doesn't know `voided_at` and would count voided payments as money received again. |
| The whole release must go | Roll back to `50c3bcc` (the security patches and invitation flow, with no remediation stages), not to `main`, subject to the row above. |
| It truly must be the pre-release code | Only with a plan for the data: back up, then `ALTER TABLE organizations RENAME COLUMN legacy_logo_url TO logo;` so the old model works. Accept that uploaded logos won't show, email verification stops being enforced, and voided payments count again. Then the Alembic version no longer matches the code; re-run `flask db upgrade` only after redeploying branch code. Untested; rehearse on staging first. |
| Only the reminders misbehave | Stop the Beat process (or remove the `send-daily-reminders` entry). Sent reminders are deduplicated by `dedupe_key`, so restarting never re-sends. |
| Only the F-25 indexes are a problem | `DROP INDEX CONCURRENTLY ix_activity_logs_org_created_at;` and the same for `ix_notifications_recipient_created_at`. Nothing depends on them for correctness. |
| Data damaged | Restore the backup taken in step 3 of section 6. The restore procedure in `OPERATIONS.md` is verified per table only; a full restore drill on staging is still owed (F-06). |

## 8. Not tested, with reasons

- Production or staging anything: no deployment exists for me to use.
- Real Sentry delivery and alert rules: no account.
- Full-database restore: this database user can't create databases; needs staging.
- Gunicorn throughput: gunicorn doesn't run on Windows.
- Celery's redelivery sweep: Linux only.
- The CI workflow itself: runs only after a push, and nothing is pushed.
- Email delivery and Turnstile in the browser: no SMTP server or keys.
- AI features live: no API key, by your earlier choice.
- Firefox (Playwright's Firefox wouldn't start), real iOS and Android devices, screen readers, colour contrast, 400% zoom.
- WebKit recheck of the Stage 8 layout changes (F-22, F-24).
