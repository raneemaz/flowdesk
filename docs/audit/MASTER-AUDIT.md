# FlowDesk: master application audit

**Date:** 2026-12-26
**Build audited:** branch `security/apply-patches`, uncommitted (all security patches plus the invitation flow), in the worktree `.claude/worktrees/apply-patches`. `main` (709ac5a) is what is deployable today; where `main` differs, it says so.
**Environment:** local only, on Windows 10.
- Preview backend on :5001 (Flask dev server, Postgres schema `patchpreview`, Redis db 5).
- Preview frontend on :5174.
- Your own data (`public` schema, ports 5000/5173) was not touched.
- No staging or production system was accessed.

**Method:**
- Read the code and docs.
- Ran 64 scripted API checks (`probe.py`) and probed business rules by hand.
- Explored as a real user in the built-in browser.
- Ran Playwright across Chromium and WebKit at desktop, tablet and phone sizes.
- Loaded realistic data volumes (20,000 tasks, 3,000 customers, 5,000 invoices, 60,000 activity rows, 20,000 notifications) and took latency and concurrency measurements, plus Postgres query plans.
- Ran the full backend suite (1,674 passed, 1 skipped) and frontend suite (280 passed), `npm audit` (0 vulnerabilities) and a production build.

Evidence files (scratchpad, not in the repo):
- API probe and results: `C:\Users\hp\AppData\Local\Temp\claude\s\145533801367\scratchpad\probe.py` and `probe_results.json`
- Load test: `C:\Users\hp\AppData\Local\Temp\claude\s\145533801367\scratchpad\loadtest.py`
- Browser audit spec, per-browser reports and screenshots: `C:\Users\hp\AppData\Local\Temp\claude\s\145533801367\scratchpad\pw\`

---

## 1. Executive summary

FlowDesk's foundations are stronger than most applications at this stage:
- **Security works.** Tenant isolation, role checks, CSRF, session revocation and payment idempotency all held under direct API abuse: 22 of 23 security checks passed.
- **Money is handled carefully.** Decimals are used throughout, invoices are locked once issued, and concurrent payments cannot overpay.
- **Production fails closed.** It refuses to start without secrets, SMTP, Redis or email verification.
- **It's fast.** List and analytics endpoints answer in about 30 ms with 20,000 tasks.

It fails real users in five places:

1. **Financial totals add different currencies together.** The invoice form defaults every invoice to USD, whatever currency the organization uses. The dashboard, analytics and AI report then sum USD, EUR and anything else into one unlabelled number (F-01).
2. **Dropdowns and the calendar silently stop at 100 records.** A business with more than 100 customers cannot invoice customer 101 or log a request for them. In a month with 3,397 tasks due, the calendar showed only 100 (F-02).
3. **Mistakes with money can't be undone.** A mistyped payment is permanent: it can't be voided or corrected, and its invoice can't be cancelled (F-03).
4. **The customer-request workflow is a one-way line.** Fixing an issue requires falsely marking it "Waiting for customer" first. Requests can't be reopened, and spam can't be closed (F-04).
5. **Operating it blind.** There is no error tracking, no request IDs and no alerting, and backup restore has never been verified. The deployment and backup instructions were removed from the README, though the backup script still points to them (F-05, F-06).

Also missing: the deadline and overdue reminders the spec requires (F-07), a real 404 page (F-08), and a sensible reaction to an expired session or a server outage (F-09, F-10).

**Weighted score: 63 / 100.**

**Verdict: NOT READY** for production with real customers. It is close to **READY FOR STAGING** once the patches branch is merged and F-01, F-02 and F-06 are fixed. See section 20.

---

## 2. Application and user-role map

**Purpose.** Operations workspace for small businesses: people, work, customers, billing and insight in one place. It is multi-tenant: one account can belong to several organizations.

| Role | Main goals | Must never |
|---|---|---|
| Owner | Configure the org, invite and manage people, see everything including finance | Lose the org by demoting themselves (enforced: MB-1, MB-2) |
| Manager | Run departments, tasks, customers and requests; approve reviewed work | See finance (decision W4); invite Owner, Manager or Accountant roles |
| Employee | Do assigned tasks; see own work and notifications | Create or assign tasks, approve their own review, see invoices or others' private data (AZ-1..7, WF-6, WF-7: all enforced) |
| Accountant | Invoices, payments, financial reports | Manage people or permissions |
| Customer Support | Customers and the request workflow | Financial administration |

**Main workflows:**
- Email-first sign-up: verify the address, then set name and password.
- Create an organization, invite people, they accept.
- Tasks: create, assign, To Do → In Progress → Under Review → Completed. Cancelled is terminal.
- Requests: create, assign, New → Assigned → In Progress → Waiting → Resolved → Closed.
- Invoices and payments: draft, issue, take payments, Paid. Overdue is derived; Cancelled is allowed only with no payments.
- Analytics: overview, employees, departments, finance.
- AI weekly report (Celery, hourly sweep) and the assistant.
- Activity log, notifications, settings (organization, logo, members, invitations, my account).

**What it stores:**
- Accounts (Argon2 password hashes), memberships, departments, employee profiles.
- Tasks with comments and history; customers; requests with comments and history.
- Invoices, line items and payments; activity logs; notifications.
- AI reports and usage counters (Redis); logos (database); sessions (Redis).

---

## 3. Feature inventory (summary)

There are 37 frontend routes and 94 backend routes. All 22 authenticated and public pages rendered without page errors in Chromium and WebKit.

| Area | Frontend | Backend | Gaps |
|---|---|---|---|
| Auth | Register, verify, login, forgot/reset, my account, change password | 12 endpoints | No account deletion or data export (F-15) |
| Organizations | Create, switch, settings, logo | 4 endpoints | No organization deletion (F-15) |
| Invitations | Settings → members and invitations; accept page; home list (new) | 6 endpoints | Expiry is enforced on read only (fine) |
| Employees and departments | Directory, profile, departments page | 6 endpoints | Duplicate department names allowed (F-16) |
| Tasks | List, board, calendar, my tasks, detail, comments, history | 10 endpoints | Calendar capped at 100 (F-02); no attachments (spec says optional) |
| Customers | List, detail, archive | 5 endpoints | Dropdowns elsewhere capped at 100 (F-02) |
| Requests | List, detail, comments, history | 11 endpoints | Linear workflow (F-04) |
| Invoices and payments | List with summary, form, detail, PDF link, record payment | 11 endpoints | Mixed currencies (F-01); no void or correction (F-03); no credit note |
| Analytics | Overview, employee, department, finance | 4 GET + **4 export endpoints** | **Exports have no button anywhere in the UI** (F-14) |
| Activity, notifications | Activity page, notification center, unread badge | 4 endpoints | Badge never refreshes (F-12) |
| AI | Reports list and detail, generate, assistant | 5 endpoints | Not exercised live: no API key (NOT TESTED) |
| Background jobs | — | 1 beat job (weekly AI reports) | No reminders or overdue notifications (F-07) |
| System | — | health, OpenAPI, Swagger UI | No readiness check covering Redis (F-18) |

Backend routes with no frontend caller: the 4 analytics exports, plus the docs and health routes, which are expected. No frontend action calls a missing backend route.

---

## 4. Workflow and state-transition maps

**Tasks** (enforced server-side; probe WF-1..8 passed):
```
to_do ──► in_progress ──► under_review ──► completed (terminal)
  │            ▲   │             │
  │            └───┼─────────────┘  (Owner/Manager return for revision)
  └────────────────┴──► cancelled (terminal, from any non-terminal state)
```
Gaps:
- There's no way back from Cancelled if it was a mistake.
- A completed task can still be edited (WF-4 returned 200). That may be intended, but nothing records which fields changed.

**Customer requests** (as implemented, `backend/app/customer_requests/service.py:298-304`):
```
new ─► assigned ─► in_progress ─► waiting_for_customer ─► resolved ─► closed
```
Every other move is refused with 422. The real-life paths are missing (F-04):
```
in_progress ─► resolved           (fixed without needing the customer)
waiting_for_customer ─► in_progress   (customer replied)
resolved ─► in_progress           (reopen: "it's still broken")
new/assigned ─► closed            (spam, duplicate, withdrawn)
```

**Invoices:**
```
draft ──issue──► sent ──payment──► partially_paid ──payment──► paid
  │                │                                   (overdue derived on read
  └──cancel──►  cancelled ◄──cancel (only with no payments)   while unpaid past due)
```
Missing exits: void or correct a payment, refund, credit note, write-off (F-03).

---

## 5. Requirements coverage matrix (spec v1)

| Requirement | Status | Evidence |
|---|---|---|
| FR-001/002 registration, login, sessions | Met | Suite; probe SS-1, SS-2; W1 email verification |
| FR-003 invitations | Met on the branch, **unmet on `main`** | Browser walkthrough of the new flow; `main` has no accept page |
| FR-004 workspace fields | Met | Settings page |
| FR-005 multi-tenancy | Met | TN-1..6 |
| FR-006..009 employees, departments | Met (duplicate names allowed) | DI-7, DI-8 |
| FR-010..016 tasks | Partly | Calendar capped at 100 (F-02); overdue shown on dashboard |
| FR-017..022 customers, requests | Partly | Linear workflow (F-04); 100 cap (F-02) |
| FR-023..027 invoices, payments, PDF | Partly | No correction path (F-03); currency (F-01) |
| FR-028 financial dashboard, "invoiced ≠ collected" | **Not met** | Sums across currencies (F-01) |
| FR-030..034 analytics | Met (single currency only) | Load test 200s |
| FR-035 CSV/PDF export for authorized users | **Not met in the UI** | No caller (F-14) |
| FR-036/037 activity log, immutable | Met | Suite |
| FR-038 notification triggers | **Partly**: deadline approaching, overdue and invitation received are missing | F-07 |
| FR-039 notification center | Met; badge goes stale | F-12 |
| FR-040..042 AI | NOT TESTED live | No key |
| NFR-005 server-side validation | Partly | F-11, F-13, F-17 |
| NFR-007 no leaked internals | Met | SE-4 |
| NFR-009 backups supported and documented | **Not met**: documentation removed; restore never verified | F-06 |
| NFR-010 pagination | Met on the API; the UI works around it with a cap of 100 | F-02 |
| NFR-011 responsive | Met | No overflow at 390, 768 or 1366 px |
| Spec §13 security scenarios | Met | AZ, TN and FN probes |
| Spec §14 background jobs | **Mostly not met** (1 of 6 jobs exists) | F-07 |
| Spec §15 Playwright tests in quality gates | Not met: e2e exists but CI doesn't run it | F-19 |
| Spec §16 seed and demo data | Not met | F-20 |
| Spec §17 backup, restore and rollback documented | Not met | F-06 |

---

## 6. Tested vs untested

**Tested and passed:**
- Authorization and tenant isolation (13 checks).
- Task workflow (8 checks).
- Invoice locking, overpayment, idempotency, concurrent payments and archived customers (9 checks).
- Session revocation, CSRF, security headers, clean 404 JSON.
- Pagination cap.
- Responsive layout in Chromium (desktop, Pixel 7, tablet) and WebKit (desktop, iPhone 13).
- Labels, accessible names, one h1 per page, `lang`, visible focus ring.
- Latency at volume; concurrency up to 50 parallel clients (dev server).
- `npm audit`; backend and frontend suites; production build.

**Tested and failed:** F-01..F-04 and F-08..F-17. See section 7.

**NOT TESTED** (each with the reason):
- **Firefox:** Playwright's Firefox failed to start on this machine (`spawn UNKNOWN`).
- **Edge:** not run separately; it is Chromium-based.
- **Real Safari or iOS devices:** WebKit emulation only.
- **Screen readers, colour contrast, zoom to 400%:** no axe-core installed and no screen reader available.
- **AI features live:** no API key, by your choice earlier.
- **Production server throughput:** gunicorn doesn't run on Windows, so the numbers come from the dev server.
- **Backup and restore:** this database user can't create a database; it needs a staging database.
- **Email delivery:** no SMTP server here.
- **Turnstile in the browser:** no keys.
- **PDF rendering visually:** the WeasyPrint suite passed, but I did not open a PDF this round.
- **Python dependency CVEs:** pip-audit isn't installed.
- **HTTPS, DNS, CDN behaviour:** no deployment to look at.
- **Slow-network throttling:** not run.
- **Closing a tab mid-operation:** not run. Payments are idempotent by design.

---

## 7. Confirmed defects

Format per finding:
- **Sev**: severity. **Lik**: likelihood, 1–5. **UI**: user impact, 1–5. **BI**: business impact, 1–5.
- **Conf**: confidence. **Blocks**: whether it blocks release.

### F-01: Financial totals add different currencies together; the invoice form ignores the organization's currency
- **Type:** Data integrity. **Sev:** P1. **Lik** 4, **UI** 4, **BI** 5. **Effort:** M. **Conf:** High. **Blocks:** Yes.
- **Who:** Owner, Accountant.
- **Where:**
  - `backend/app/invoices/service.py:600-626`: `func.sum(Invoice.total)` with no currency filter or grouping.
  - Analytics finance and the AI snapshot use the same approach.
  - `frontend/src/pages/InvoiceFormPage.tsx:61`: `currency: "USD"` hard-coded default.
  - `InvoiceListPage.tsx:94-96`: totals shown without a currency.
- **Steps:**
  1. In one organization, issue EUR invoices totalling 383.50.
  2. Issue a USD invoice of 1,000.00.
  3. Open Invoices.
- **Expected:** totals per currency, or only the organization's currency. Each figure labelled.
- **Actual:** `total_invoiced: "1383.50"` (evidence: the `financial-summary` API response this session). It is shown as "Invoiced 1383.50" with no currency.
- **Root cause:** a currency per invoice was added without currency-aware aggregation, and the form default ignores `organization.currency`.
- **Impact:** wrong revenue, collected and outstanding figures, which feed the AI's "facts". A EUR business that doesn't notice the USD default produces invoices in the wrong currency.
- **Fix:**
  - Default the form to `organization.currency`.
  - Either restrict invoices to the organization's currency, or return totals grouped by currency and label every money figure.
  - Format with `Intl.NumberFormat`.
- **Verify:** an API test with two currencies, and a UI test that checks the currency label.

### F-02: Dropdowns and the calendar silently load only the first 100 records
- **Type:** Bug / functional completeness. **Sev:** P1. **Lik** 4 for any business past 100 customers. **UI** 5, **BI** 4. **Effort:** M. **Conf:** High. **Blocks:** Yes.
- **Where:**
  - `InvoiceFormPage.tsx:41` and `InvoiceListPage.tsx:45`: `listCustomers({perPage:100})`.
  - `RequestListPage.tsx:71`: the same.
  - `TaskCalendarPage.tsx:70`: `listTasks({…, perPage:100})`.
  - Employee pickers in `TaskListView.tsx:71`, `TaskDetailPage.tsx:71`, `RequestDetailPage.tsx:83` and 6 more: `perPage:100`.
- **Steps:** with 3,003 active customers, open New invoice and look for a customer past the first 100. Open the Calendar for December 2026, which has 3,397 tasks due.
- **Expected:** every customer reachable, using a search box or typeahead. The calendar shows every task due, or says how many are hidden.
- **Actual:** only 100 customers are offered. The calendar drew at most 4 dots per day, when there were about 110 tasks per day (screenshot `chromium-mobile_tasks_calendar.png`). Nothing tells the user records are missing.
- **Impact:** customers past the 100th can't be invoiced, and requests can't be created for them. The calendar misleads about workload.
- **Fix:** a searchable customer combobox backed by `?search=`. Page through the calendar range or fetch per week, and show "+N more" per day. The same for employee pickers in larger organizations.
- **Verify:** a seeded test with 150 customers and 150 tasks due in one month.

### F-03: Payments cannot be voided or corrected; an invoice with a payment cannot be cancelled
- **Type:** Business logic gap. **Sev:** P1. **Lik** 3, **UI** 4, **BI** 4. **Effort:** M–L. **Conf:** High. **Blocks:** Yes, for anyone handling real money.
- **Where:**
  - `backend/app/payments/routes.py`: POST and GET only.
  - `backend/app/invoices/service.py:513-530`: cancel is refused once any payment exists.
- **Steps:** record 20.00 by mistake on an invoice, then try to undo it.
- **Expected:** a void or reversal of the payment that keeps the audit record, or a credit note.
- **Actual:** `DELETE …/payments/{id}` gives 404 (no such route), and cancelling the invoice gives 422. The wrong amount stays in "collected" for ever.
- **Fix:** add a payment reversal (a negative or "voided" record with a reason, Owner or Accountant only, recorded in the activity log). Add a credit note or "write off balance" for invoices.
- **Verify:** API tests for void, then cancel; totals recomputed.

### F-04: The customer-request workflow is a one-way line
- **Type:** Business logic gap. **Sev:** P1. **Lik** 5 (every resolved request). **UI** 4, **BI** 3. **Effort:** S. **Conf:** High. **Blocks:** No, but it corrupts request analytics from the first day.
- **Where:** `backend/app/customer_requests/service.py:298-317`.
- **Evidence (API, this session):**
  - in_progress → resolved gives **422**.
  - waiting_for_customer → in_progress gives **422**.
  - resolved → in_progress gives **422**.
  - new → closed gives **422**.
- **Impact:**
  - Staff must mark requests "Waiting for customer" when they aren't, so waiting-time metrics become false.
  - Reopened issues need a new request, so their history is lost.
  - Spam must be deleted, which leaves no record.
- **Fix:** allow in_progress → resolved, waiting → in_progress, resolved → in_progress (reopen, Owner/Manager/Support), and new/assigned → closed with a reason. Update the assignee-allowed subset and the tests.

### F-05: No error tracking, request correlation or alerting
- **Type:** Operational risk. **Sev:** P1. **Lik** 5, **UI** 3, **BI** 4. **Effort:** S–M. **Conf:** High. **Blocks:** Yes, for production with paying users.
- **Evidence:**
  - No Sentry or other error tracker.
  - No request ID is generated or logged; there is no `X-Request-ID`.
  - Plain-text logs; no metrics, dashboards or alerts.
  - Celery jobs log only.
- **Impact:** when a user reports "it failed", nobody can find the matching server error or worker job.
- **Fix:**
  - Add Sentry (frontend and backend) with tenant and user IDs only, no personal data.
  - Add a request-ID middleware that echoes the ID to the client and into logs and Celery headers.
  - Set up uptime alerting on `/health`.
  - Add Celery queue-depth monitoring.

### F-06: Backup restore never verified, and the operational documentation was removed
- **Type:** Operational risk. **Sev:** P1. **Lik** 2, **UI** 5, **BI** 5. **Effort:** S. **Conf:** High. **Blocks:** Yes.
- **Evidence:**
  - `backend/scripts/backup_db.sh:3-5` says "see backend/README.md's Deployment section". That section no longer exists: the READMEs were trimmed in d410c60.
  - There's no runbook, rollback procedure or restore drill.
  - NFR-009 and spec §17 require these to be documented.
- **Fix:**
  - Restore `docs/OPERATIONS.md`: deploy, migrate, roll back, back up, restore, rotate secrets, incident contacts.
  - Turn on the managed provider's point-in-time recovery.
  - Run and record one restore drill into a staging database.

### F-07: Reminder and overdue notifications don't exist
- **Type:** Missing feature. **Sev:** P2. **Lik** 5, **UI** 3, **BI** 3. **Effort:** M. **Conf:** High.
- **Where:**
  - `backend/app/celery_app.py`: the beat schedule has only the weekly AI sweep.
  - Notification types created: task_assigned, task_comment_added, request_*, invoice_paid.
- **Missing per FR-038 and §14:**
  - Deadline approaching.
  - Task overdue.
  - Invoice overdue.
  - Invitation received (in-app).
  - Invitation expiry handling.
- **Impact:** work slips with no warning. "Overdue" is visible only to someone who goes looking.
- **Fix:** a daily beat job per organization, in the organization's timezone, that is idempotent (one notification per entity per day).

### F-08: Unknown URLs, and any rendering error, show React Router's developer screen
- **Type:** Bug / UX. **Sev:** P2. **Lik** 3, **UI** 3, **BI** 2. **Effort:** S. **Conf:** High.
- **Where:** `frontend/src/routes/router.tsx:54-92`: no `path: "*"` route and no `errorElement`.
- **Evidence:** `/this-page-does-not-exist` shows "Unexpected Application Error! 404 Not Found … Hey developer 👋" (screenshot this session). Any exception thrown while rendering shows the same screen.
- **Fix:** add a catch-all route with a friendly 404 (logged in or out), and a root `errorElement` that offers "Reload" and "Go home" and reports to Sentry.

### F-09: An expired or revoked session leaves the app shell up and shows "Authentication required." in each panel
- **Type:** Bug / UX. **Sev:** P2. **Lik** 4 (7-day sessions, or a password change on another device). **UI** 3. **Effort:** S. **Conf:** High.
- **Where:** `frontend/src/lib/queryClient.ts:3-10` has no global 401 handling; `AuthContext.tsx:119` checks only at start-up.
- **Evidence:** after ending the session on the server, clicking Tasks showed the full navigation, a "+ New task" button and "Authentication required." (screenshot).
- **Fix:** a QueryCache/MutationCache `onError` that sets the auth state to logged out on any 401, then navigates to `/login` with `state.from`. The login redirect fixed earlier today makes the return trip work.

### F-10: Server outages look like being logged out; non-JSON errors crash parsing
- **Type:** Error handling. **Sev:** P2. **Lik** 3, **UI** 3. **Effort:** S. **Conf:** High for the redirect (observed); Medium for HTML responses (from the code).
- **Evidence:**
  - With the backend stopped, a logged-in user opening `/tasks` was sent to `/login` with no message. Logging in then said "Something went wrong. Please try again."
  - `frontend/src/api/client.ts:100` calls `response.json()` with no guard. A 502 or 504 HTML page from a proxy or Render throws `SyntaxError`.
- **Fix:**
  - Tell "unreachable" (network error, 502/503/504) apart from 401.
  - Show a banner: "Can't reach FlowDesk. Retrying…".
  - Guard the parse: if the response isn't JSON, raise an `ApiError(status, "SERVER_UNAVAILABLE")`.

### F-11: Future-dated payments are accepted and counted as collected
- **Type:** Data integrity. **Sev:** P2. **Lik** 2, **BI** 3. **Effort:** XS. **Conf:** High.
- **Evidence:** probe FN-6: a `payment_date` of 2030-01-01 returned 201 and appears in `recent_payments` and `total_collected`.
- **Where:** `backend/app/payments/schemas.py:17` has no upper bound.
- **Fix:** refuse dates after "today" in the organization's timezone. If post-dated cheques matter, model them as scheduled payments, not collected ones.

### F-12: The notification badge and list never refresh while the app is open
- **Type:** UX. **Sev:** P2. **Lik** 5, **UI** 2. **Effort:** XS. **Conf:** High.
- **Where:**
  - `frontend/src/components/TopBar.tsx:45-50`: fetched once; TopBar stays mounted.
  - `queryClient.ts`: `refetchOnWindowFocus: false`.
  - No `refetchInterval` anywhere.
- **Impact:** "You were assigned a task" never appears until a reload.
- **Fix:** `refetchInterval: 60_000` and refetch on window focus for the unread-count query.

### F-13: No request body size limit
- **Type:** Security / data integrity. **Sev:** P2. **Lik** 2, **BI** 3. **Effort:** XS. **Conf:** High.
- **Evidence:** probe DI-3: a task with a 2 MB description returned 201. There is no `MAX_CONTENT_LENGTH` anywhere, and text fields such as task and request descriptions, notes and comments have no `max_length`.
- **Impact:** one user can bloat the database and the AI snapshot, slow lists down, or tie up workers.
- **Fix:** set `MAX_CONTENT_LENGTH` (for example 1 MB, with the logo route's own limit kept), and add `max_length` (for example 10,000) to free-text fields.

### F-14: Analytics CSV/PDF exports exist in the backend but there is no button for them
- **Type:** Missing feature (FR-035). **Sev:** P2. **UI** 3. **Effort:** S. **Conf:** High.
- **Where:** 4 `…/analytics/*/export` routes (`backend/app/analytics/routes.py`); nothing in `frontend/src` calls them.
- **Fix:** add an "Export CSV" / "Export PDF" menu on each Analytics tab for permitted roles.

### F-15: No account, organization or data-export path; the Privacy Policy promises these rights
- **Type:** Missing feature / legal-operational. **Sev:** P2. **Lik** 2, **BI** 4. **Effort:** M. **Conf:** High.
- **Evidence:**
  - There's no route to delete an account or an organization, or to export data.
  - `PrivacyPolicyPage.tsx` promises access, copy and deletion.
  - Doing this by hand means editing tables linked by foreign keys (activity logs reference memberships). It is technically possible and operationally impossible.
- **Also:** the policy says "Deleting a task … removes it permanently". The activity log keeps the title in its metadata (for example `customer_requests/service.py:548`). That is a small contradiction.
- **Fix:** at minimum, an operator script (anonymize a user; export or delete an organization) documented in OPERATIONS.md. Better, self-service "Delete my account" and "Export organization data". Reword the deletion sentence in the policy.

### F-16: Duplicate department names allowed
- **Type:** Data integrity / UX. **Sev:** P3. **Effort:** XS. **Conf:** High.
- **Evidence:** probe DI-8: a second "Kitchen" returned 201. `models/department.py:28` deliberately has no unique constraint.
- **Fix:** a unique index on `(organization_id, lower(name))` where status = active, or a warning in the UI.

### F-17: Invoice date and currency sanity
- **Type:** Data integrity. **Sev:** P3. **Effort:** XS. **Conf:** High.
- **Evidence:**
  - FN-11: issue date 2027-02-01 with due date 2027-01-01 returned 201.
  - FN-13: currency "XYZ" returned 201. `models/invoice.py:189-198` checks only that it's 3 characters.
- **Fix:** require due ≥ issue (or ≥ today when issuing). Validate the currency against ISO 4217, for example a list or `babel`.

### F-18: The health check ignores Redis; no readiness endpoint
- **Type:** Operational. **Sev:** P3. **Effort:** XS.
- **Where:** `backend/app/health/routes.py`. Its docstring mentions a readiness probe that doesn't exist.
- **Impact:** if Redis is down, every authenticated request fails, yet `/health` reports ok, so the platform keeps routing traffic.
- **Fix:** add `/health/ready`, which checks the database and Redis, and point the platform health check at it.

### F-19: CI doesn't run end-to-end tests, linting or dependency scanning
- **Type:** Operational / tech debt. **Sev:** P3. **Effort:** S.
- **Evidence:** `.github/workflows/ci.yml` runs the backend suite, typecheck, frontend unit tests and the build only. There's no `playwright test`, no ruff/eslint and no Dependabot.
- **Also:** `frontend/playwright.config.ts` reuses any server already running on 5000/5173 (`reuseExistingServer: true`). Run locally while your own dev servers are up, the e2e test writes accounts into your real development database.
- **Fix:**
  - Add a CI job with Postgres and Redis services running Playwright.
  - Use dedicated ports for e2e, with `reuseExistingServer: false`.
  - Add Dependabot, plus `pip-audit` and `npm audit` steps.

### F-20: No seed or demo-data script (spec §16)
- **Type:** Missing feature. **Sev:** P3. **Effort:** S.
- **Impact:** every demo, QA pass or screenshot starts from an empty organization, and every new developer re-creates data by hand.

### F-21: Money shown without thousands separators or a currency symbol
- **Type:** UX. **Sev:** P3. **Effort:** XS.
- **Evidence:** the mobile Invoices summary showed "15431446.50" and "10313415.00" (screenshot `chromium-mobile_invoices.png`).
- **Fix:** one `formatMoney(amount, currency, locale)` helper used everywhere. This partly fixes F-01.

### F-22: Mobile list screens put the filters before the results
- **Type:** UX. **Sev:** P3.
- **Evidence:** on a 390 px screen, Invoices, Tasks and Customers show about 1.5 screens of filter controls before the first row.
- **Fix:** collapse the filters behind a "Filters" button on small screens.

### F-23: Unsaved-changes loss
- **Type:** UX. **Sev:** P3.
- **Evidence:** no `beforeunload` or `useBlocker` anywhere. A half-built multi-line invoice is lost on Back, or when a sidebar link is clicked.

### F-24: Small touch targets
- **Type:** Accessibility (WCAG 2.2 SC 2.5.8). **Sev:** P3. **Conf:** Medium.
- **Evidence:** 20–143 interactive elements per page under 24×24 px. They are mostly inline table links, which are exempt, plus calendar "+" buttons and board card controls, which are not.
- **Fix:** give the calendar "+" and board controls a minimum hit area of 24 px (44 px on touch).

### F-25: Activity and notification lists scan and sort the whole table
- **Type:** Performance. **Sev:** P3. **Conf:** High (from the query plans).
- **Evidence:** `EXPLAIN ANALYZE` of the activity list shows a Seq Scan of 60,026 rows plus a top-N sort (13.8 ms). Notifications use an index scan of 20,000 rows plus a sort (6.6 ms). Both grow linearly with no retention.
- **Fix:**
  - Composite indexes `(organization_id, created_at DESC)` on `activity_logs` and `(recipient_membership_id, created_at DESC)` on `notifications`.
  - Consider dropping the low-selectivity single-column indexes (`status`, `priority`, `entity_type`, `action`, `type`) once composites cover the real queries.
  - Set a retention policy for read notifications.

---

## 8. Missing features (summary, essential vs optional)

**Essential:**
- Payment void and credit notes (F-03).
- Searchable pickers (F-02).
- Reminders (F-07).
- Export UI (F-14).
- 404 and error pages (F-08).
- Account and organization deletion or export tooling (F-15).

**Valuable:**
- Global search across tasks, customers and invoices.
- Recurring invoices.
- Sending invoices to customers by email: there's a PDF but no "send" action.
- Bulk actions on tasks (assign, close).
- Saved filters.
- Task attachments (spec says optional).
- Undo for status changes.
- Email notifications (spec says "later").

**Optional:** Kanban drag between columns on touch, keyboard shortcuts, dark mode.

## 9. Missing business logic
- Request reopen and resolve paths (F-04).
- Payment reversal and refunds (F-03).
- Currency policy (F-01).
- Future-date guards (F-11, F-17).
- Un-cancel a task cancelled by mistake.
- When an employee is deactivated, their open tasks and requests keep them as assignee. Nothing prompts reassignment. Evidence: `backend/app/organizations/settings.py` `update_member` changes role and status only; it never touches assignments.
- Change tracking: no audit of field edits after a task is completed, or of customer detail changes.

## 10. Security findings
- **Passed:** 22 of 23 live checks.
  - Tenant isolation through URL, body and foreign keys (TN-1..6).
  - Role enforcement (AZ-1..7, WF-6, WF-7).
  - Mass assignment refused (SE-1).
  - CSRF (SE-2).
  - Server-side logout (SS-1).
  - Security headers: `nosniff`, `DENY`, CSP `default-src 'none'`, `no-referrer`; HSTS in production (`app/__init__.py:147`).
  - Clean error JSON (SE-4).
  - `npm audit`: 0 vulnerabilities.
- **Open:**
  - F-13: no body size limit.
  - The earlier 26-finding scan and 14-point audit are fully patched **only on the uncommitted branch**. `main` still has every one of them. **Release condition: merge and deploy the branch.**
- **Not tested:** Python dependency CVEs (pip-audit unavailable); Turnstile end to end.

## 11. UX and accessibility findings
- **UX:** F-08, F-09, F-10, F-12, F-21, F-22, F-23.
- **Positive:** the empty states are useful ("No tasks assigned to you", "Nothing due soon"), and the invited-employee journey now works end to end.
- **Accessibility violations:**
  - F-24, target size.
  - No other automated violations found: every input labelled, every control named, one h1 per page, `lang="en"`, visible focus rings in Chromium and WebKit, no horizontal scrolling at 390 px.
- **Not tested:** contrast, screen readers, 400% zoom, reduced motion.

## 12. Performance findings (measured)

Measured on the Flask dev server (a single process), the same machine as the client, with 20k tasks, 5k invoices, 60k activity rows and 20k notifications:

| Endpoint | p50 ms | p95 ms |
|---|---:|---:|
| tasks list | 31 | 39 |
| tasks filtered | 31 | 32 |
| invoices list | 21 | 35 |
| customers list | 15 | 31 |
| financial summary | 21 | 36 |
| analytics overview (6 months) | 44 | 50 |
| analytics employees | 32 | 48 |
| analytics finance | 35 | 47 |
| activity | 32 | 51 |
| notifications | 26 | 32 |

| Parallel clients | Throughput (req/s) | Avg ms | p95 ms | p99 ms | Errors |
|---:|---:|---:|---:|---:|---:|
| 1 | 36 | 28 | 44 | 50 | 0 |
| 5 | 83 | 60 | 91 | 110 | 0 |
| 10 | 79 | 123 | 189 | 238 | 0 |
| 25 | 74 | 319 | 411 | 441 | 0 |
| 50 | 68 | 647 | 803 | 835 | 0 |

- **First bottleneck:** the single dev-server process saturates at about 80 req/s. Latency then grows linearly with no errors, and it recovers immediately when load drops. This is not production capacity: production runs gunicorn with 2 sync workers (`backend/Dockerfile`), which I couldn't measure on Windows.
- **Rough estimate, not measured:** 2 workers × about 30 ms ≈ 60 req/s per instance. That's enough for hundreds of concurrent office users, not thousands.
- **Bundle:**
  - Entry chunk 389 KB (121 KB gzipped).
  - Charts 442 KB (123 KB gzipped), loaded lazily.
  - zod schemas 124 KB (37 KB gzipped).
  - Routes are lazy-loaded. Acceptable.
- **Risks:**
  - F-25 (index shape).
  - WeasyPrint PDF generation runs inside a web worker; a few large PDFs at once can block both workers.
  - Email is sent synchronously with a 10 s SMTP timeout inside register and invite requests.

## 13. Data integrity findings
- F-01, F-11, F-13, F-16, F-17.
- **Positive:** money precision was fixed earlier today; overflow is rejected with a rollback; payments are idempotent and safe under concurrency (8 parallel payments on an 80.00 invoice → exactly 2 accepted, 60.00 paid); department deletion keeps its tasks (soft delete); archived customers can't be invoiced.

## 14. Production readiness findings
- **Positive:**
  - Fails closed without its secrets and settings.
  - Non-root Docker image.
  - Migrations run as a separate pre-deploy step.
  - Connection pool with `pre_ping` and recycling.
  - Redis-backed sessions and rate limits, so instances can be scaled out.
  - Logos stored in the database, so no shared disk is needed.
  - CI gates on tests.
- **Gaps:**
  - F-05: observability.
  - F-06: backups and documentation.
  - F-18: readiness.
  - F-19: CI scope.
  - F-20: seed data.
  - No migration downgrade testing.
  - No documented Celery worker or beat deployment for Render. The README only shows local commands.
  - Deployment notes from earlier sessions are still pending: Turnstile and trusted-proxy env vars, Celery queues `ai_interactive,ai_scheduled`, logo re-upload, and reviewing who holds the Accountant role.

## 15. Hidden assumptions and unanswered product questions
1. **Single currency?** Is each organization meant to bill in one currency? (This decides the F-01 fix.)
2. **Correcting payments:** who may correct a payment, and must the original stay visible?
3. **Reopening requests:** should a closed request be reopenable, or only a resolved one?
4. **Notification email:** is email a must-have now? Small-business staff rarely keep a web app open.
5. **Retention:** how long are activity logs and notifications kept? There's currently no limit.
6. **Company size:** what's the expected maximum? The UI assumes 100 or fewer employees and customers in several places.
7. **Post-dated cheques:** do they exist in your market? (F-11)
8. **Deletion requests:** who handles a privacy-policy deletion request, and with what tool? (F-15)
9. **Week one:** expect complaints about "I didn't know I was assigned" (F-12, F-07), "can't find customer X" (F-02) and "I entered the payment wrong" (F-03).
10. **Month one:** expect "the totals look wrong" (F-01) and "the request stats make no sense" (F-04).
11. **Six months on:** activity and notification growth (F-25), and the first restore request (F-06).

---

## 16. Ranked improvement backlog

| Rank | ID | Item | Sev | Effort | Blocks |
|---:|---|---|---|---|---|
| 1 | — | Commit, review, merge and deploy `security/apply-patches` (patches plus invitation flow) | P0 on `main` | S | **Yes** |
| 2 | F-01 | Currency-safe totals and org-currency default | P1 | M | **Yes** |
| 3 | F-02 | Searchable pickers; complete calendar | P1 | M | **Yes** |
| 4 | F-06 | Operations doc and verified restore drill | P1 | S | **Yes** |
| 5 | F-05 | Sentry, request IDs, uptime alert | P1 | S–M | **Yes** |
| 6 | F-03 | Payment void/reversal and credit note | P1 | M–L | **Yes**, for paid use |
| 7 | F-04 | Request transitions | P1 | S | No |
| 8 | F-09/F-10 | Global 401 and outage handling | P2 | S | No |
| 9 | F-08 | 404 and error boundary | P2 | S | No |
| 10 | F-13 | Body and text size limits | P2 | XS | No |
| 11 | F-07 | Daily reminders and overdue notifications | P2 | M | No |
| 12 | F-12 | Refresh the badge | P2 | XS | No |
| 13 | F-11/F-17 | Date and currency validation | P2/P3 | XS | No |
| 14 | F-14 | Export buttons | P2 | S | No |
| 15 | F-15 | Deletion and export tooling; policy wording | P2 | M | No |
| 16 | F-18/F-19/F-20 | Readiness probe, CI e2e and scanning, seed script | P3 | S | No |
| 17 | F-21..F-25 | Polish, accessibility, indexes | P3 | XS–S | No |

## 17. Weighted application score

Scoring: 1 = passed, 0.5 = partly met, 0 = failed. Untested items are excluded.

| Category | Weight | Score | Basis |
|---|---:|---:|---|
| Business logic and workflows | 20% | 54% | 6.5 of 12: task rules, invoice lock, overpay, idempotency, concurrency, onboarding pass; request workflow, payment correction, reminders, date rules, currency fail; cancel rules partial |
| Functional completeness | 15% | 45% | 4.5 of 10: routes render, CRUD, notification center, settings pass; 404, export UI, 100-cap pickers, calendar, seed fail; PDF partial |
| Security and authorization | 15% | 94% | 22.5 of 24: body limit fails; patches unmerged counts as partial |
| UX and usability | 10% | 45% | 4.5 of 10 |
| Data integrity | 10% | 55% | 5.5 of 10 |
| Error handling and recovery | 5% | 43% | 3 of 7 |
| Performance and scalability | 10% | 75% | 4.5 of 6; production capacity untested |
| Accessibility | 5% | 90% | 4.5 of 5 tested; contrast and screen reader untested |
| Compatibility and responsiveness | 5% | 100% | 5 of 5 tested configurations; Firefox and real devices untested |
| Production readiness | 5% | 45% | 4.5 of 10 |
| **Overall** | | **63 / 100** | The weights are unchanged |

The score does not override the blockers below.

## 18. Release blockers
1. The patches and invitation flow exist only as uncommitted work. **On `main`, invited employees cannot join (a P0 core workflow), and every earlier security finding is open.**
2. F-01: financial figures are wrong once two currencies exist, and the form defaults to USD.
3. F-02: customers past the 100th can't be invoiced; the calendar under-reports.
4. F-06: no verified restore, and no operations documentation.
5. F-05: no error tracking or alerting.
6. F-03: no way to correct a payment. This blocks paid or financial use; a free beta can tolerate it.

## 19. Regression testing plan
- **Backend (pytest):**
  - Two-currency invoices give per-currency or refused totals.
  - Void payment, then cancel the invoice.
  - Each new request transition, with role scoping.
  - Future payment date refused.
  - Due before issue refused.
  - ISO currency.
  - `MAX_CONTENT_LENGTH` returns 413.
  - Reminder job idempotent across two runs.
  - `/health/ready` with Redis down.
- **Frontend (vitest):**
  - Catch-all route and `errorElement`.
  - 401 from any query sends you to `/login` with `from`.
  - Network error shows the "can't reach" banner and does not log you out.
  - The customer combobox searches the server.
  - The calendar shows "+N more".
  - `formatMoney`.
- **E2E (Playwright, in CI, dedicated ports):**
  - Invite → accept → employee sees the organization.
  - Invoice → issue → pay → void.
  - Request through every path.
  - Run on Chromium and WebKit at phone and desktop sizes.
- **Keep the probe:** turn `probe.py` into `backend/tests/test_api_probe.py` (the cross-tenant and concurrency cases) so these stay covered.
- **Load:** rerun the load test against a gunicorn staging instance with seeded volume before launch. Record p95 and errors at 10, 25 and 50 parallel clients.

## 20. Final release recommendation
**NOT READY** for production with real customers.

**Path to READY FOR STAGING:**
1. Merge and deploy the patches branch.
2. Fix F-01 and F-02.
3. Write OPERATIONS.md.

**Path to CONDITIONALLY READY:**
- Add F-05 and F-06 (Sentry, request IDs, a verified restore).
- Add F-03, or limit the launch to a free beta with no real money recorded.
- Fix F-04, F-08 and F-09.

---

# Phase 18: distributed systems, scalability and infrastructure

## Architecture today (spec §17; deployment not inspected live)
```
Browser ──HTTPS──► Vercel CDN (static React build)
   │
   └──HTTPS /api──► Render web service: gunicorn ×2 sync workers (Flask)
                          │            │             │
                          ▼            ▼             ▼
                     Managed      Redis (sessions,   SMTP
                     Postgres     rate limits, AI    (invites,
                     (pool 5)     budgets, Celery    verification)
                                  broker)
                                      ▲
                     Celery worker(s) ┘ queues ai_interactive / ai_scheduled ──► Anthropic API
                     Celery beat (hourly weekly-report sweep)
```

## Classification

| # | Technology | Verdict | Why (evidence) |
|---|---|---|---|
| 1 | Load balancing | **Already provided by the platform / Not applicable now** | Render balances across instances. The app is stateless: sessions in Redis (`config.py:42`), logos in Postgres (W3). Sticky sessions not needed. Point the platform health check at a readiness probe (F-18). |
| 2 | CDN | **Already implemented (frontend, by hosting)**; **Unnecessary for the API** | Static assets are content-hashed by Vite. API responses send `Cache-Control: no-store` (`app/__init__.py:145`) and logos `private` (`organizations/routes.py:170`), so there is no cache-poisoning or cross-user caching risk. |
| 3 | Application caching | **Unnecessary now** | p95 under 51 ms for the heaviest reads at volume. A cache adds invalidation risk to financial numbers for no measured gain. Revisit for analytics only if p95 passes 300 ms in production. |
| 4 | Rate limiting | **Already implemented** | Flask-Limiter on Redis (shared across instances); login challenge and Turnstile; AI budgets per user and organization. The 429 and Retry-After behaviour is covered by the suite (`tests/test_auth_login_challenge.py`). The trusted-proxy secret blocks client-IP spoofing (W1). |
| 5 | Horizontal scaling | **Ready, not needed yet** | Stateless web tier, shared Redis and DB, migrations outside the container start, Celery separate. Before scaling out: keep pool size × instances × workers under the DB connection limit (5 per worker by default). Gunicorn's graceful shutdown is the default. Rolling deploys need backward-compatible migrations: there's no policy written. |
| 6 | Database indexing | **Already implemented, with targeted changes recommended** | Every foreign key and filter column is indexed. Plans show a seq scan plus sort for activity and notifications (F-25). Add 2 composite indexes; consider dropping 5 low-selectivity ones. |
| 7 | Replication | **Unnecessary for read scaling**; **Required for backup/PITR** | The read load is tiny. What matters is the managed provider's backups and point-in-time recovery, with a verified restore (F-06). No read replicas: they would introduce stale reads into financial screens. |
| 8 | Sharding / partitioning | **Unnecessary** | 20k tasks and 60k activity rows give 30 ms queries. Partition `activity_logs` by month only past roughly 50–100 million rows. |
| 9 | Consistent hashing | **Not applicable** | One Redis, one database; nothing is partitioned. |
| 10 | Eventual consistency | **Not applicable to the core; already correct where used** | Finance is strongly consistent: transactions plus row locks (FN-8). AI reports are async and show their period, which is acceptable. Notifications are written in the same transaction as their cause. |
| 11 | Message queue | **Already implemented (Celery on Redis); hardening recommended** | Two queues isolate scheduled from interactive AI (F11 patch). Missing: `task_acks_late` and a visibility timeout (a worker crash loses the job until its Redis expiry), a dead-letter queue, queue-depth monitoring (Flower or metrics). Producer-side transactional outbox: optional, since jobs are created from the request and ids are checked on read. |
| 12 | Idempotency | **Already implemented for payments; recommended for invoice creation** | The same key returns the same payment; the same key with a different amount gets 409 (FN-4, FN-5). Creating tasks, invoices or customers has no key; the UI disables submit while pending, but a network retry could duplicate. Low risk except for invoices. |
| 13 | Microservices | **Unnecessary** | A modular monolith with clear service layers per domain is right for this team and load. Splitting would add network failures, distributed transactions over invoices and payments, and operating cost, and solve no measured problem. |
| 14 | Circuit breakers / fault tolerance | **Partly implemented; optional beyond that** | The AI provider has timeouts, bounded retries and budget caps; a failed AI call never stores a fake report. SMTP has a 10 s timeout but runs synchronously in request handlers. **Recommended:** move email to Celery with retry and backoff. A full circuit breaker is optional. |
| 15 | Observability | **Missing: required** | F-05 and F-18. Required: error tracking, request IDs across web and worker, structured JSON logs, uptime and queue alerts, slow-query logging (`log_min_duration_statement`). Distributed tracing is optional at this size. |
| 16 | Scalability testing | **Done locally (indicative); required on staging** | See section 12. The measured bottleneck is the single process at about 80 req/s with 0 errors to 50 parallel clients, recovering instantly. Production capacity is **not measured**. |

## Bottlenecks, in the order they'll appear
1. **Web worker count:** 2 sync workers, with PDF and email blocking inside requests. Expect it at roughly 50–60 req/s per instance, an estimate. Fix: more workers or a threaded worker class, and move PDF and email to Celery.
2. **Database connections when scaling out:** pool 5 × workers × instances against the provider's limit. Fix: PgBouncer, or adjust `DB_POOL_SIZE`.
3. **Unbounded growth** of activity and notifications (F-25): years away at small-business volume.
4. **Redis as a single point of failure:** sessions, rate limits and broker all live there. If it goes down, everyone is logged out and AI stops. Use a managed Redis with persistence, and add the readiness check.

## Risk register
| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| Redis outage logs everyone out | 2 | 4 | Managed Redis with high availability; readiness probe; clear outage message (F-10) |
| Worker crash loses an AI job | 2 | 2 | `acks_late`; job expiry already informs the user |
| DB connection exhaustion on scale-out | 2 | 4 | Pool budget; PgBouncer |
| Restore fails when needed | 2 | 5 | Restore drill (F-06) |
| Silent failures nobody sees | 4 | 4 | Sentry and alerts (F-05) |
| SMTP slowness stalls sign-ups and invites | 3 | 2 | Celery email queue |

## Cost and complexity trade-offs
| Add | Monthly cost (typical) | Complexity | Worth it now? |
|---|---|---|---|
| Sentry (free tier) | $0–26 | Low | **Yes** |
| Uptime monitor | $0 | Low | **Yes** |
| Managed Postgres point-in-time recovery | Usually included in paid tiers | Low | **Yes** |
| Second web instance | About the cost of one more instance | Low (already stateless) | When p95 passes 300 ms or for zero-downtime deploys |
| Read replica | High | Medium (stale reads) | No |
| Kubernetes or microservices | High | High | No |

## Scaling roadmap
1. **Now:** observability, readiness probe, restore drill, email and PDF moved to Celery, `acks_late`.
2. **At about 50 active organizations:** 2 web instances, 3–4 gunicorn workers each, PgBouncer, composite indexes, a load test on staging.
3. **At about 500 organizations or 10M activity rows:** activity retention or partitioning; consider a dedicated analytics read model only if the measurements call for it.

## Technologies that should not be introduced yet
Microservices, sharding, consistent hashing, read replicas, an application or query cache, Kafka or other brokers, a service mesh, Kubernetes, distributed tracing beyond request IDs.

## Production scalability verdict
The architecture is sound and ready to scale out. It is stateless, uses a shared session store and has no local files. Capacity on production hardware is unmeasured. Locally, one process served about 80 req/s with zero errors up to 50 parallel clients, at realistic small-business data volumes. That's enough for an early launch. Observability (F-05) is the gap to close first: without it you won't know when the limits are being reached.
