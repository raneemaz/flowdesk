# FlowDesk: remediation log

One entry per finding as it's worked on. Each entry gives the reproduction, root cause, fix, changed files, tests run with exact results, workflow check, and final status. The plan is in [REMEDIATION-PLAN.md](REMEDIATION-PLAN.md); the original findings are in [MASTER-AUDIT.md](MASTER-AUDIT.md), unchanged.

## Baseline: 2026-12-26, before any remediation

- **Worktree:** `.claude/worktrees/apply-patches`. **Branch:** `security/apply-patches`. **HEAD:** `709ac5a`. 184 uncommitted paths, left untouched.
- **Preview:** backend :5001 (schema `patchpreview`, Redis db 5, development); frontend :5174. Both running.
- **Backend:** `pytest -q -x` with `DATABASE_URL=TEST_DATABASE_URL=<patchtest schema>`, `FLASK_ENV=testing`. Result: **1674 passed, 1 skipped** (14 min 3 s).
- **Frontend:** `npx vitest run`: **56 files, 280 tests passed**. `npx tsc -b --noEmit`: clean.
- **Findings re-checked against the code:** F-01..F-25 all still present (details in REMEDIATION-PLAN.md section 1).

## Decisions (product owner, 2026-12-26)

- **D1:** new invoices default to the organization currency; other currencies are allowed; totals are grouped and labelled by currency.
- **D2:** void a payment with a required reason, Owner and Accountant only; credit notes later.
- **D3:** add the four request transitions as proposed.
- **D4:** refuse payment dates after today in the organization's timezone.
- **D5:** deferred.

## Stage 0: baseline commit

- `50c3bcc` on `security/apply-patches` ("Apply security patches, invitation acceptance and audit docs"). `main` is untouched.

## Entries

### F-01: totals mixed currencies; form ignored the organization currency (Stage 1)

**Reproduction.**
- New backend tests issued 383.50 EUR and 1,000.00 USD in one organization. All 5 failed before the fix: no per-currency data, and the summary carried one combined total.
- On the preview data (Northwind Bakery), the old summary showed 15,431,446.50, which is 15,431,063.00 USD plus 383.50 EUR added together (audit screenshot `chromium-mobile_invoices.png`).

**Root cause.**
- `func.sum(Invoice.total)` and `func.sum(Payment.amount)` had no currency grouping, in `invoices/service.py` `get_financial_summary`, in analytics `get_overview_metrics` and `revenue_by_day`, and in everything built on them (exports, AI snapshot, assistant tools).
- `InvoiceFormPage` hard-coded `currency: "USD"`.

**Fix.**
- **Backend:**
  - Every money aggregate is grouped by `Invoice.currency`; payments are joined to their invoice for its currency.
  - New response fields:
    - `currency_totals` (summary and finance analytics), with the organization currency first.
    - `currency`.
    - `money_by_currency` (overview).
    - `currency` on each `revenue_by_day` entry and each `recent_payments` entry.
  - The existing scalar fields are kept, but are `null` when more than one currency is involved, so no client can show a mixed sum.
  - CSV/PDF exports: one summary row per currency; Currency columns on revenue and payments.
  - AI: the snapshot, the assistant tools and the weekly-report prompt get per-currency figures (`revenue_over_time_by_currency`). Both system prompts now say never to add or compare amounts in different currencies.
  - Finance redaction: `money_by_currency` was added to the money fields withheld from Managers (`_OVERVIEW_MONEY_FIELDS`, in both places).
- **Frontend:**
  - New `lib/money.ts` `formatMoney` (Intl currency format) and a `PerCurrencyStats` component.
  - The invoice list summary, home finance widget, Accountant dashboard, Owner dashboard, Analytics overview and Analytics finance all show one labelled group per currency.
  - The revenue chart draws one chart per currency.
  - Recent payments show their currency.
  - The invoice form defaults to the organization currency, including when the organization loads after the form mounts.
- **Docs:** `openapi.yaml` (`CurrencyTotals`, `PaymentWithCurrency`, nullable scalars, `money_by_currency`; validated) and `docs/API.md`.

**Files.**
- Backend: `app/invoices/service.py`, `app/invoices/routes.py`, `app/analytics/service.py`, `app/analytics/routes.py`, `app/analytics/export.py`, `app/ai/snapshot.py`, `app/ai/prompt_data.py`, `app/ai/service.py`, `app/ai_assistant/tools.py`, `app/ai_assistant/service.py`, `app/ai_reports/service.py`, `openapi.yaml`.
- Frontend: `lib/money.ts`, `features/money/PerCurrencyStats.tsx`, `features/analytics/charts.tsx`, `features/dashboard/{AccountantDashboard,OwnerDashboard,SummaryWidgets}.tsx`, `pages/{AnalyticsPage,InvoiceListPage,InvoiceFormPage}.tsx`, `types/{analytics,invoice,payment}.ts`.
- Docs: `docs/API.md`.
- No migration.

**Tests.**
- Backend: new tests:
  - `test_invoices_financial_summary.py`: 5 tests (mixed currencies give null scalars; per-currency rows with the organization currency first; single currency keeps its scalars; empty organization gives zeros in its own currency; recent payments carry their currency).
  - `test_analytics_routes.py`: 3 tests (overview per currency; a Manager gets no per-currency money; finance revenue and totals labelled).
  - `test_ai_snapshot.py`: 1 test (`money_by_currency` withheld from the operational half).
- Backend: 10 existing tests updated for the new shape.
- Backend run of the money, analytics, AI and OpenAPI files: **257 passed**, then **21 passed** (OpenAPI).
- Frontend: new tests: `lib/money.test.ts` (4), `features/analytics/charts.test.tsx` (2), InvoiceListPage per-currency test (1), InvoiceFormPage organization-currency default test (1). Existing dashboard, analytics and invoice fixtures were updated. Affected files: **all passed**; `tsc -b` clean.

**Workflow check (preview, Owner, Northwind Bakery).**
- API: `financial-summary` returns `currency: null` and two rows: USD 15,431,063.00 invoiced, 10,313,225.00 collected; EUR 383.50 invoiced, 190.00 collected.
- Browser `/invoices` and `/analytics`: separate "USD" and "EUR" groups, formatted as `$15,431,063.00` and `€383.50`. No combined figure anywhere.

**Regression notes.**
- The API shape change is additive. Old scalar fields are kept, except that they are now `null` when mixed. The frontend was updated in the same change.
- Seen during the check, not part of this change: a 403 on a font file in the preview only, because the worktree's `node_modules` points at the main checkout, which is outside Vite's allowed folders.

**Status: FIXED AND VERIFIED** (locally: tests plus the preview browser check).

### F-21: money shown without separators or currency symbol (Stage 1)

**Reproduction.**
- The audit's mobile screenshot showed "15431446.50" in the summary.
- In code: `features/invoices/calculations.ts` `formatMoney` returned `` `${currency} ${value.toFixed(2)}` ``.
- `InvoiceListPage` rows, `InvoiceDetailPage` line items, totals and payments printed `{invoice.currency} {amount}` raw.

**Root cause.** There was no shared formatter, and each screen built its own string.

**Fix.**
- `lib/money.ts` `formatMoney` (added under F-01) is now the only formatter. `calculations.ts` re-exports it.
- It always shows 2 decimals, so a currency Intl normally shows without decimals, such as JPY, doesn't round away stored cents. An unknown code falls back to "CODE 1,234.50".
- Applied to: invoice list rows; invoice detail unit price, line total, subtotal, tax, discount, total and payment rows; plus every F-01 summary.

**Files.**
- `frontend/src/lib/money.ts`
- `frontend/src/features/invoices/calculations.ts`
- `frontend/src/pages/InvoiceDetailPage.tsx`
- `frontend/src/pages/InvoiceListPage.tsx`
- Tests: `lib/money.test.ts` (+1 JPY case), `InvoiceListPage.test.tsx` (+1: EUR row shows "€12,345.60"), `InvoiceDetailPage.test.tsx` (expectations now "$40.00" and "$60.00").

**Tests.** Invoice, money and customer test files: **36 passed, then 21 passed** after the new cases; `tsc -b` clean.

**Workflow check.**
- Preview, Owner, phone size (375 px): the summary shows "$15,431,063.00", "€383.50" and so on.
- List rows read, for example, "INV-05007 … $1,373.00". No horizontal overflow.
- The PDF uses the backend's own formatting and isn't changed here.

**Status: FIXED AND VERIFIED.**

### F-11: future-dated payments were accepted and counted as collected (Stage 1, decision D4)

**Reproduction.**
- The audit probe FN-6 recorded a payment dated 2030-01-01 and got 201.
- New tests: "tomorrow in UTC" and "tomorrow in Pacific/Pago_Pago (UTC-11)" both returned 201 before the fix. **2 failed**, as expected.

**Root cause.** `payments/schemas.py` had no upper bound on `payment_date`, and `record_payment` didn't check it either.

**Fix.**
- **Backend:** `record_payment` refuses a `payment_date` after today in the organization's timezone, using the same `_today_in_timezone` the overdue logic uses. It returns 422 `VALIDATION_ERROR` with `details.payment_date`.
- The check runs after the idempotent-replay check, so retrying an already-recorded payment still returns it. It runs before the row lock, so nothing is held when it's refused.
- **Frontend:** the payment date input gets `max` set to the organization's today (new `lib/dates.ts` `todayInTimezone`). A refused date is shown under the field ("The payment date can't be after today.") instead of a bare "Validation failed".
- **Docs:** `docs/API.md`, `openapi.yaml`.

**Files.**
- `backend/app/payments/service.py`
- `backend/tests/test_payments_create.py` (+4)
- `frontend/src/lib/dates.ts` (+ `dates.test.ts`, 2)
- `frontend/src/pages/InvoiceDetailPage.tsx` (+1 test)
- `docs/API.md`, `backend/openapi.yaml`

**Tests.**
- Backend: tomorrow (UTC) refused and nothing stored; today in UTC+14 accepted; tomorrow in UTC-11 refused; past date accepted. Payments, summary, analytics and integration files: **98 passed**.
- Frontend: InvoiceDetailPage and lib: **17 passed**; `tsc` clean.

**Workflow check.** The API path is covered end to end by the route tests above. In the browser, the date picker's `max` is set; this is checked by the vitest DOM assertion, not by eye.

**Status: FIXED AND VERIFIED** (locally).

### F-17: due date before issue date, and made-up currency codes, were accepted (Stage 1)

**Reproduction.**
- New tests, all failing before the fix (**9 failed**):
  - An invoice with due 2026-03-09 and issue 2026-03-10 was created.
  - A PATCH moving either date past the other was accepted.
  - Currency "ABC", "US1" or "XXX" was accepted on invoice create and update.
  - Organization create and settings accepted "ABC".
- Preview data (read-only check) shows the same gaps already in stored rows: 1 invoice in "XYZ" (left by the audit probe) and 950 bulk-seeded invoices with due before issue.

**Root cause.**
- The currency validators (`Invoice` and `Organization` models, organization settings) checked only "3 characters" or "letters".
- The invoice service never compared the two dates.

**Fix.**
- New `app/currencies.py`: a static ISO 4217 set of billable currencies plus `normalize_currency`. It leaves out metals, bond units, SDR, fund and test codes, and keeps four recently withdrawn codes so existing records can still be edited.
- Used by both model `@validates` hooks (every write path), `CreateOrganizationRequest` and the settings check.
- `invoices/service.py`: `_ensure_due_date_not_before_issue_date` runs on create and on PATCH against the dates after the change. It returns 422 `VALIDATION_ERROR` with `details.due_date`.
- Equal dates are allowed.
- Only writes are checked; stored rows aren't touched (no migration).
- Frontend: the invoice form shows a refused currency or due date under its field, and the due-date picker gets `min` set to the issue date. The ISO list isn't duplicated in the frontend; the backend stays the source of truth.

**Files.**
- `backend/app/currencies.py` (new)
- `backend/app/models/invoice.py`, `backend/app/models/organization.py`
- `backend/app/organizations/schemas.py`, `backend/app/organizations/settings.py`
- `backend/app/invoices/service.py`
- Tests: `test_invoices_create.py` (+6), `test_invoices_update.py` (+3), `test_organizations_create.py` (+2), `test_settings.py` (+1 case)
- `frontend/src/pages/InvoiceFormPage.tsx` (+1 test)
- `docs/API.md`

**Tests.**
- Backend: invoice create/update, organization create, settings and model files: **133 passed**.
- Frontend: `InvoiceFormPage`: **8 passed**; `tsc` clean.

**Known effect on existing data.** Editing one of the 950 preview drafts with reversed dates, or the "XYZ" invoice, now asks the user to correct it first. Issued invoices are locked anyway, so only drafts are affected. Cleaning up stored rows would be a data change that needs approval, so it isn't done here.

**Status: FIXED AND VERIFIED** (locally; new writes only, as planned).

### F-13: no request body or free-text size limit (Stage 1)

**Reproduction.**
- The audit probe stored a 2,000,000-character task description; it's still in the preview data (the only over-limit row; read-only check).
- New tests failed before the fix (**19 failed**):
  - 17 free-text fields accepted 10,001 characters.
  - A 2 MB JSON body wasn't refused with 413.
  - A 10,001-character organization address wasn't refused.

**Root cause.**
- No `MAX_CONTENT_LENGTH`.
- Free-text schema fields had no `max_length`; the comment schemas said so on purpose ("No max_length cap").

**Fix.**
- New `app/limits.py`: `FREE_TEXT_MAX_LENGTH = 10_000` and `MAX_REQUEST_BYTES = 1 MiB`.
- `MAX_CONTENT_LENGTH` is set in `Config`.
- `FlowDeskRequest` raises the cap for the logo upload route only, to its own limit (logo bytes + multipart overhead), which the view already enforces with its own message.
- The 413 handler returns `PAYLOAD_TOO_LARGE` in the JSON envelope with "The request is too large. The limit is 1024 KB."
- `max_length` is applied to these 17 fields: task description (create and update), task comment body, request description, resolution notes, request comment body, customer address and notes (create and update), department description (create and update), invoice notes (create and update), payment notes, organization address (create and update).
- Columns stay `Text` (no migration).
- Frontend: the shared `Textarea` defaults to `maxLength={10000}`, which covers all 17 text boxes; a caller can override it.
- Docs: `docs/API.md` "Size limits".

**Files.**
- `backend/app/limits.py` (new), `backend/app/config.py`, `backend/app/__init__.py`, `backend/app/errors.py`
- `backend/app/organizations/routes.py` (constant made public)
- Schemas in `tasks`, `customer_requests`, `customers`, `departments`, `invoices`, `payments`, `organizations`
- `backend/tests/test_request_limits.py` (new, 36 tests)
- `frontend/src/components/ui/textarea.tsx` (+ `textarea.test.tsx`, 2)

**Tests.**
- Backend: `test_request_limits` (36), plus organization logo, errors, task and request comments, auth login and financial integration: **162 passed** on an isolated rerun.
- Frontend: `components/ui`: **8 passed**; `tsc` clean.

**Workflow check (preview backend restarted with the change).**
- 2 MB JSON to create a task: **413 `PAYLOAD_TOO_LARGE`**, "The request is too large. The limit is 1024 KB."
- 10,001-character task description: **422**, `details.description`.
- Logo upload with a 1,048,476-byte PNG (request body 1,048,592 bytes, over the 1 MiB general cap): **200 "Logo updated"**, so the logo route keeps its own limit.

**Known effect on existing data.** The preview task with the 2,000,000-character description can't be saved again until it's shortened. No other preview row is over the limit.

**Status: FIXED AND VERIFIED** (locally).

### Cross-finding regression found during the Stage 1 full run

- **Cause:** `tests/integration/test_financial_transactions.py` built its "already overdue" invoice as issued today and due yesterday. F-17 now refuses that, correctly.
- **Change:** the invoice is now issued and due yesterday, and the overview reconciliation window starts yesterday, so the same invoices are compared and the expected figures (950.00 invoiced, 620.00 collected) are unchanged. Integration tests: **4 passed**.
- **Collisions:** four other failures in that run (`test_auth_login`) came from running the limits tests against the same test database at the same time. They passed on the isolated rerun. Lesson: never run two pytest processes against the `patchtest` schema at once.
- **Flaky test:** `src/integration/ownerTasksJourney.test.tsx` failed once in a full frontend run while the backend suite was loading the machine. It passed 3 of 3 in isolation, both with and without the F-13 `Textarea` change: it waits 1 s for a lazily loaded route. This flakiness predates Stage 1 and is noted for Stage 5 (frontend resilience).

## Stage 1 result (2026-12-27)

| Check | Baseline | After Stage 1 |
| --- | --- | --- |
| Backend, full suite (`patchtest` schema, run alone) | 1674 passed, 1 skipped | **1735 passed, 1 skipped, 0 failed** (21 min 44 s) |
| Frontend, `vitest run` | 56 files, 280 tests | **60 files, 296 tests, 0 failed** |
| Frontend, `tsc -b --noEmit` | clean | **clean** |
| OpenAPI spec validation | valid | **valid** |

| Finding | Status |
| --- | --- |
| F-01 mixed-currency totals | FIXED AND VERIFIED |
| F-21 money formatting | FIXED AND VERIFIED |
| F-11 future payment dates | FIXED AND VERIFIED |
| F-17 date order and ISO currency | FIXED AND VERIFIED |
| F-13 request and text size limits | FIXED AND VERIFIED |

All verification is local (the test schema and the preview servers on :5001 and :5174). None of it is production verification. Stage 1 was committed to `security/apply-patches` as `81c4f9c` on 2026-12-27, with the owner's approval.

## Preview data cleanup (2026-12-27, owner-approved)

Done only in the `patchpreview` schema (local preview data), in one transaction with checks before and after. The user's own data (public schema) was not touched.
- **950 invoices with a due date before the issue date** (seeded before F-17): `issue_date` set to `due_date - 14 days`. They weren't all drafts, as I first said: 145 draft, 469 paid, 222 overdue, 114 cancelled. No payment date ended up before its invoice's new issue date.
- **Deleted** the "XYZ" draft invoice (1 line item, no payments) left over from the F-17 probe.
- **Deleted** the task with a 2,000,000-character description left over from the F-13 probe. Its comments and history went with it (cascade).
- **Checked after:** 0 reversed date pairs, 0 payments before their invoice's issue date, only USD and EUR currencies, 0 free-text values over 10,000 characters.

### F-03: a recorded payment could not be corrected, and money could be cancelled away (Stage 2, decision D2)

**Reproduction.**
- `tests/test_payments_void.py` (22 tests) was written before any code change: **21 failed**. The one that passed (a payment from another invoice gets 404) only passed because the route didn't exist yet.
- It also confirmed a second hole in the existing code: `PATCH .../cancel` on an **overdue invoice holding a partial payment returned 200**. `overdue` outranks `partially_paid` as a status, so the cancel check, which looked only at status, let money that had been received be cancelled away.

**Root cause.**
- There was no way to correct a payment. It could only be added, so a mistaken one stayed in the balance and totals for good.
- `cancel_invoice` decided from the status alone, which doesn't show whether money was received.

**Fix (decision D2: void with a required reason, Owner and Accountant only; credit notes later).**
- **Database:** `payments.voided_at`, `voided_by` and `void_reason` (migration `b8d4f2a6c913`, additive, nullable).
  - `voided_by` has a composite FK to the voider's membership in the same organization.
  - Check constraint `ck_payments_void_fields_together`: all three set, or none.
  - A payment row is never edited in amount or deleted.
- **API:** `POST .../invoices/{invoice_id}/payments/{payment_id}/void` with `{"reason": ...}`.
  - Reason: required, 1–500 characters after trimming.
  - Permission: `INVOICE_PAYMENT_MANAGE` (Owner, Accountant). CSRF required. 404 across organizations and for a payment on another invoice.
  - Locks the invoice row, marks the payment, and recomputes the status in the same transaction: partially_paid while other payments still count, sent when none do, overdue once past due.
  - Logs `payment_voided` (amount, invoice, reason; the amount is withheld from non-finance roles as before).
  - Idempotent: a second void returns the payment unchanged and keeps the first reason.
- **Voided payments count nowhere:**
  - Invoice balance and overpayment check (`get_invoice_balance`).
  - Financial summary: collected, outstanding, monthly, recent payments.
  - Analytics `revenue_by_day`.
  - The PDF (through `get_invoice_balance`).
  - AI snapshot and exports (both read the summary).
- **Cancel rule:** `cancel_invoice` also refuses while any payment still counts. Once every payment is voided, the invoice can be cancelled.
- **Frontend (InvoiceDetailPage):**
  - A "Void" button on each payment that still counts, for Owner and Accountant on paid, partially paid or overdue invoices.
  - A dialog that requires a reason and shows the server's error if the void fails.
  - Voided rows stay listed, struck through with "Voided", the date and the reason. "Amount paid" leaves them out.
  - "Cancel invoice" is hidden while a payment still counts.
  - The activity feed reads "voided a payment of 40.00 (reason)".
- **Docs:** `docs/API.md`, `docs/DATABASE.md`, `openapi.yaml` (validated).

**Files.**
- Backend:
  - `app/models/invoice.py`
  - `migrations/versions/b8d4f2a6c913_add_payment_void_fields.py`
  - `app/payments/schemas.py`, `service.py`, `routes.py`
  - `app/invoices/service.py`
  - `app/analytics/service.py`
  - `openapi.yaml`
  - `tests/test_payments_void.py` (new, 22)
- Frontend:
  - `src/types/payment.ts`, `src/api/payments.ts`
  - `src/features/invoices/VoidPaymentDialog.tsx` (new), `permissions.ts`
  - `src/pages/InvoiceDetailPage.tsx` (+5 tests)
  - `src/features/activity/describe.ts` (+ new `describe.test.ts`, 2)
  - Payment fixtures in the dashboard tests
- Docs: `docs/API.md`, `docs/DATABASE.md`.

**Tests.**
- `test_payments_void.py`: **22 passed**. It covers:
  - Status after a void: sent, partially_paid, overdue.
  - The voided row stays listed.
  - The full amount can be recorded again after a void.
  - Replaying a voided payment's key returns it and adds no row.
  - The activity entry.
  - A double void is a no-op.
  - Blank or too-long reasons are refused.
  - Roles: Accountant allowed; Manager, Employee and Support refused.
  - Cross-organization and other-invoice requests get 404; a missing CSRF token gets 403.
  - Cancel works after all payments are voided and is refused for an overdue invoice holding a partial payment.
  - Summary and analytics leave voided payments out.
- Related backend files (payments, invoice cancel, summary, PDF, analytics, export, AI snapshot, integration, activity, OpenAPI): **249 + 59 passed**.
- Frontend: InvoiceDetailPage **15 passed**, activity describe **2 passed**; full run below.

**Workflow check (preview, :5174 against :5001 with the new code).**
- Recorded $150 + $100 on a $250 test invoice (INV-5007): status Paid.
- Voided the $100 with a reason in the dialog: Amount paid $150.00, balance $100.00, row struck through with "Voided on 2026-12-27: Recorded twice by mistake", status partially paid, payment form back.
- An empty reason was refused in the dialog.
- Voided the $150: status Sent, and "Cancel invoice" appeared. Cancelled it: status Cancelled.
- Activity API shows both `payment_voided` entries with amount and reason.
- Not shown in the browser: cancel refused on an overdue invoice holding a payment. The preview has no such invoice because the overdue job hasn't run there; the automated test covers it.

**Migration and rollback.** The upgrade only adds nullable columns, an FK and a check, so it's safe on live data. Downgrade drops the three columns, which **erases every void record** and would make voided payments count again. Don't downgrade once a payment has been voided in production. It's applied to `patchtest` and `patchpreview` only, not to the public schema.

- `tests/test_payment_model.py`: the exact-shape test now expects the three void fields. Two new database-level tests: a half-recorded void is refused by the check constraint, and a voider from another organization is refused by the composite FK. **17 passed**.

**Status: FIXED AND VERIFIED** (locally).

## Stage 2 result (2026-12-27)

| Check | After Stage 1 | After Stage 2 |
| --- | --- | --- |
| Backend, full suite (`patchtest`, run alone) | 1735 passed, 1 skipped | **1756 passed, 1 failed, 1 skipped** (23 min 14 s), see below |
| Backend, `test_payment_model.py` rerun after the fix | | **17 passed** |
| Frontend, `vitest run` | 60 files, 296 tests | **61 files, 303 tests, 0 failed** |
| Frontend, `tsc -b --noEmit` | clean | **clean** |
| OpenAPI spec validation | valid | **valid** |

- **The one failure:** `test_payment_to_public_dict_shape` compares the payment's public dict key for key, and the dict now carries `voided_at`, `voided_by` and `void_reason`. This is an expected change to the API shape, not a regression. The test was updated, and two constraint tests were added to the same file. That file was rerun alone and passed; the full 23-minute suite was not rerun after this test-only change.
- **Not verified in the browser:** cancel refused on an overdue invoice holding a payment (no such invoice in the preview data; covered by `test_payments_void.py`).

| Finding | Status |
| --- | --- |
| F-03 payment correction (void) and cancel-with-money hole | FIXED AND VERIFIED |

All verification is local. Stage 2 was committed to `security/apply-patches` as `4757076` on 2026-12-27, with the owner's approval. The migration is applied to `patchtest` and `patchpreview` only.

### F-02: pickers, name lookups and the calendar silently stopped at 100 records (Stage 3)

**Reproduction (current code, not the audit's list alone).** A search found **14 places** loading "page 1, 100 per page" and treating it as everything. That's more than the audit listed. They fall into five groups:
1. **Customer pickers:** the invoice form, the request form, and the customer filters on the invoice and request lists. Preview has 3,003 customers; only the first 100 could be chosen.
2. **Customer names in lists:** invoice and request rows were named from that same first-100 page. Invoices for customer 101+ showed "—".
3. **Employee names and pickers** on 8 pages (task list, board and detail; request list and detail; activity; departments; employee profile). Employee 101+ couldn't be assigned and showed as "—".
4. **Finding your own membership:** the support dashboard and "My tasks" fallback looked the user up among the first 100 employees, so anyone past the 100th never found themselves.
5. **Lists capped at 100:**
   - The calendar loaded the first 100 tasks of a six-week range. December 2026 in preview has **3,397** tasks due, about 110 a day.
   - Task and request comments and history were capped too. Comments are oldest first, so the newest ones were the ones hidden.

Failing tests written first:
- `tests/test_tasks_calendar.py`: **13 failed** (no such endpoint).
- `customer_name` tests on the invoice and request lists: **2 failed**.

**Root cause.** The API pages everything at 100 at most (correct, NFR-010), but the UI read one page as if it were the whole set and said nothing about the rest.

**Fix.**
- **Backend:**
  - New `GET /organizations/{id}/tasks/calendar?due_date_from&due_date_to`: for each day with tasks, the full count plus the first 3 tasks (most urgent, then newest). Range required, at most 42 days. Same permission and assigned-only scope as the task list.
  - `customer_name` added to invoice and request responses (additive). The list queries load customers with `selectinload`, so there's no N+1.
- **Frontend:**
  - **Calendar:** shows the 3 previews and "+N more" per day. "+N more" opens a dialog listing every task due that day, 50 at a time with "Show more". Phones show dots with a "+N" count, and the agenda list gets "+N more".
  - **`CustomerCombobox`:** a typeahead searched on the server (`?search=`). It says "Showing 20 of 3003. Keep typing to narrow it down." It replaces all four customer selects.
  - **Lists name customers** from `customer_name`, and no longer load customers just for names.
  - **`useEmployeeDirectory` / `listAllEmployees`:** pages through the whole directory, and every employee name lookup and picker uses it.
  - **Own membership:** taken from `GET /organizations` (`membership_id`), with the whole-directory lookup only as a fallback.
  - **Comments and history** on task and request detail page through with "Show more comments (100 of 150)".
- **Docs:** `docs/API.md`, `openapi.yaml` (validated).

**Files.**
- Backend:
  - `app/tasks/schemas.py`, `service.py`, `routes.py`
  - `app/models/invoice.py`, `app/models/customer_request.py`
  - `app/invoices/service.py`, `app/customer_requests/service.py`
  - `openapi.yaml`
  - Tests: `tests/test_tasks_calendar.py` (new, 13); `test_invoices_list.py` (+1), `test_customer_requests_list.py` (+1); shape tests in `test_invoice_model.py` and `test_customer_request_model.py`.
- Frontend:
  - `src/api/tasks.ts`
  - New: `src/features/tasks/DayTasksDialog.tsx`, `src/features/customers/CustomerCombobox.tsx` (+ test, 3), `src/features/employees/useEmployeeDirectory.ts` (+ test, 2), `src/lib/usePagedList.tsx`
  - `src/pages/TaskCalendarPage.tsx` (+2 tests), `InvoiceFormPage.tsx` (+1 assertion), `InvoiceListPage.tsx` (+2 tests), `RequestListPage.tsx`, `TaskDetailPage.tsx` (+1 test), `RequestDetailPage.tsx`
  - The 8 pages that used employees
  - `src/features/dashboard/useOwnMembershipId.ts`, `CustomerSupportDashboard.tsx`, `RoleDashboard.tsx`, `src/pages/HomePage.tsx`, `MyTasksPage.tsx`
  - `src/types/invoice.ts`, `customerRequest.ts`, and the fixtures that use them
- Docs: `docs/API.md`.

**Tests.**
- **Backend:**
  - Calendar: 150 tasks on one day are reported as 150 with 3 previews; 150 tasks over a month add up to 150; range bounds; empty days left out; urgent first; an employee counts only their own tasks; other organizations are excluded (404); bad and over-long ranges get 422; the 42-day grid is accepted; 401.
  - Customer name on invoices (list and detail) and on requests.
  - The two exact-shape tests now expect `customer_name`.
  - Related files: **36 + 134 passed**. Full run below.
- **Frontend:** the full run passed, **63 files, 313 tests**; `tsc` is clean.
- No `perPage: 100` or `1, 100` fetch is left in app code (`grep`); the only match is a comment.

**Workflow check (preview :5174 → :5001, new code).**
- **Calendar, December 2026:** 3 chips plus "+N more" per day. The API's per-day totals add up to **3,397**, matching the database. "+125 more" on 11 December opened the day list: "125 tasks, showing 50", then 100, then all 125, and "Show more" disappeared. At phone width: dots with "+114", and the agenda has "+118 more".
- **New invoice:** the customer box said "Showing 20 of 3003". Typing "Customer 2999" found it; I created a draft for it. The invoice list names it "Customer 2999", and the edit form's customer box shows "Customer 2999".
- **Employees:** I added 120 test employees to the preview org (preview schema only; 122 members). The task assignee picker lists all 122. Assigning to "Preview Employee 120" saved and shows the name.
- **Not checked in the browser:** the request form's customer box and the comment "Show more". The preview data has no task with over 100 comments; the vitest tests cover both.

**Status: FIXED AND VERIFIED** (locally).

## Stage 3 result (2026-12-27)

| Check | After Stage 2 | After Stage 3 |
| --- | --- | --- |
| Backend, full suite (`patchtest`, run alone) | 1756 passed, 1 failed (shape test, fixed), 1 skipped | **1773 passed, 1 failed, 1 skipped** (12 min), see below |
| Frontend, `vitest run` | 61 files, 303 tests | **63 files, 313 tests, 0 failed** |
| Frontend, `tsc -b --noEmit` | clean | **clean** |
| OpenAPI spec validation | valid | **valid** |

- **The one failure is a flaky test that predates this work, not an F-02 regression:** `test_auth_email_verification.py::test_a_re_sent_link_states_its_real_remaining_validity`.
  - Rerun alone three times: failed once, passed twice. No F-02 code is involved.
  - **Cause:** `describe_expiry` rounds the remaining time down to whole hours. The test expects a new link to say "about 23 hours". When the link's creation and the email's wording read the clock on the same Windows clock tick, exactly 24 hours remain and the email correctly says "about 24 hours".
  - The app's wording is right; the test's assumption is wrong. Noted for Stage 5 (flaky tests) next to `ownerTasksJourney.test.tsx`; not changed here.
- **Preview data added for the check:** 120 test employees (`preview-emp-001..120@example.com`, unusable password) in the `patchpreview` schema, plus one draft invoice for "Customer 2999". Not in the user's public schema.

| Finding | Status |
| --- | --- |
| F-02 100-record caps (pickers, names, calendar, own membership, comments and history) | FIXED AND VERIFIED |

All verification is local. Stage 3 was committed to `security/apply-patches` as `a5e7ff6` on 2026-12-27, with the owner's approval.

### F-04: the customer-request workflow was a one-way line (Stage 4)

**Reproduction (current code).** `_REQUEST_TRANSITIONS` in `backend/app/customer_requests/service.py` allowed only `new → assigned → in_progress → waiting_for_customer → resolved → closed`. New failing tests showed that each move the audit named got **422**:
- in_progress → resolved
- waiting_for_customer → in_progress
- resolved → in_progress
- new/assigned → closed

In total, **15 new tests failed** before the fix. The frontend mirrored the same chain (`features/requests/permissions.ts`), so the buttons didn't exist either.

**Root cause.** FD-037 read FR-019's one-line list of states as the only allowed path. The owner decided otherwise (decision **D3**, 2026-12-27): add the four moves, with a required reason and Owner/Manager/Support only for closing early, and keep Closed terminal.

**Fix.**
- **Backend:**
  - The transition table gains the four moves (D3).
  - The assignee's own moves gain waiting_for_customer → in_progress ("customer replied"). Resolving, closing and reopening stay Owner/Manager/Support. These are exactly the roles with full `CUSTOMER_REQUEST_MANAGE` scope.
  - A new optional `reason` on the status body:
    - **required** (trimmed, non-blank) for new/assigned → closed;
    - optional with any other real status change;
    - `422` without a status change.
    - It's stored as a `close_reason` (or `status_reason`) history entry. No migration: the history table already holds free text.
  - The graph, role and reason checks now run before anything is written, so a refused move leaves no partial notes or history.
  - Reopening keeps the earlier resolution notes and notifies the assignee (the existing "status changed" notification).
  - Analytics already counts open requests by current status, so a reopened request counts as open again. There is no resolution-time metric that reopening could distort.
- **Frontend:**
  - `permissions.ts` mirrors the new table.
  - Clearer button labels: **Reopen**, **Customer replied** and **Close without resolving**.
  - Closing early opens a `CloseRequestDialog` that requires a reason.
  - The history shows "*Name* closed it because: *reason*".
- **Docs:** `docs/API.md` (a transition table with roles); `openapi.yaml` (the `reason` field and the endpoint description; validated).

**Files.**
- Backend: `app/customer_requests/service.py`, `schemas.py`, `routes.py`; `openapi.yaml`; `tests/test_customer_requests_status.py` (+26 cases; one old "skip" case, assigned → closed, removed because D3 now allows it with a reason).
- Frontend: `src/features/requests/permissions.ts`, `src/features/requests/CloseRequestDialog.tsx` (new), `src/api/customerRequests.ts`, `src/pages/RequestDetailPage.tsx`, `src/pages/RequestDetailPage.test.tsx` (+4 tests).
- Docs: `docs/API.md`.

**Tests.**
- **Backend:**
  - Every new move by an owner.
  - Closing new and assigned requests with a reason (history records it trimmed).
  - Reason missing, empty or blank gives 422 and nothing is written.
  - A reason over 10,000 characters, or a reason without a status change, gives 422.
  - Closed stays terminal, even for a reopen.
  - Reopening keeps the notes.
  - Managers and Support can reopen and close early.
  - The assignee can resume, but can't resolve, reopen or close early (403, nothing written).
  - An accountant can't reopen (403).
  - Reopening notifies the assignee.
  - Results: the status file **45 passed**; all request, analytics and OpenAPI files **307 passed**.
- **Frontend:** the request page **14 passed**: Customer replied as the assignee (no Resolved button); Reopen as owner; close requires a reason, then sends it; the close reason shows in the history. Full run **63 files, 317 tests**; `tsc` is clean.

**Workflow check (preview :5174 → :5001, new code).**
- On the preview's **"spam"** request (New), *Close without resolving* opened the dialog. Submitting empty showed "Say why this request is being closed." and sent nothing.
- With a reason it closed. The history reads "Olive Owner closed it because: Spam, not a real customer request", and the page offers no further moves.
- On **"Oven broken"** (Resolved), *Reopen* moved it to In Progress; the history keeps the earlier trail plus "Resolved to In Progress".
- Then Waiting for Customer → *Customer replied* → Resolved, straight from In Progress. The buttons offered at each step matched the table. These three clicks were driven by a script in the page rather than by pointer. The history API shows the four new `status_changed` entries in order.
- **Not checked in the browser:** the assignee and employee view. It's covered by the vitest and pytest role tests; the preview's employees have unusable passwords.

**Status: FIXED AND VERIFIED** (locally).

## Stage 4 result (2026-12-27)

| Check | After Stage 3 | After Stage 4 |
| --- | --- | --- |
| Backend, full suite (`patchtest`, run alone) | 1773 passed, 1 failed (flaky), 1 skipped | **1795 passed, 1 failed, 1 skipped** (13 min) |
| Frontend, `vitest run` | 63 files, 313 tests | **63 files, 317 tests, 0 failed** |
| Frontend, `tsc -b --noEmit` | clean | **clean** |
| OpenAPI spec validation | valid | **valid** |

- The one failure is the same pre-existing flaky test as in Stage 3: `test_auth_email_verification.py::test_a_re_sent_link_states_its_real_remaining_validity`, caused by hours being rounded down on a coarse clock tick. It's unrelated to F-04 and still noted for Stage 5.
- **Preview data changed for the check (patchpreview only):** the "spam" request is now closed with a reason; "Oven broken" went through reopen, waiting, resume and resolve, and is Resolved again.

| Finding | Status |
| --- | --- |
| F-04 linear request workflow (D3) | FIXED AND VERIFIED |

All verification is local. Stage 4 was committed to `security/apply-patches` as `dc771aa` on 2026-12-27, with the owner's approval.

## Stage 5: frontend resilience (F-08, F-09, F-10, F-12, F-23) and the two flaky tests

Each finding was reproduced against the current code with a failing test first, then fixed, then checked in the preview (:5174 → :5001).

### F-08: unknown URLs and render errors showed React Router's developer screen

- **Reproduction:** no catch-all route and no `errorElement` in `src/routes/router.tsx`. The new tests failed: `/this-page-does-not-exist` and a page that throws.
- **Fix:**
  - `src/pages/StatusPages.tsx` (new) has two pages:
    - `NotFoundPage`: "Page not found" and "Go to FlowDesk".
    - `RouteErrorPage`: "Something went wrong", **Reload the page** and "Go to FlowDesk". It shows no error text; the details go to the console.
  - `router.tsx` now exports `routes`, wrapped in a root route whose `errorElement` is `RouteErrorPage`, with a `*` catch-all.
  - A chunk that fails to load after a deploy lands on the same recoverable screen.
  - Reporting to an error tracker is F-05 (Stage 6); for now the error is logged to the console only.
- **Tests:** `src/routes/errorRoutes.test.tsx` (2).
- **Browser:** `/this-page-does-not-exist` shows the FlowDesk "Page not found" card.
- **Status: FIXED AND VERIFIED**

### F-09: an expired or revoked session left the app shell up, with "Authentication required." in each panel

- **Reproduction:** nothing reacted to a 401 after start-up. The new tests failed.
- **Fix:**
  - `src/api/client.ts`: a 401 with `UNAUTHENTICATED` or `SESSION_ENDED` notifies `onSessionLost` listeners. A wrong password (`INVALID_CREDENTIALS`) does not.
  - `AuthContext` listens. A signed-in tab then drops its cache and CSRF token, sets `sessionEnded` and becomes unauthenticated. `ProtectedRoute` then sends the user to `/login` with `state.from`.
  - The login page says "Your session ended. Log in again to pick up where you left off."
  - This is done in the API client rather than in React Query, because most saves call the API directly.
- **Tests:**
  - `client.test.ts` (+3): both codes notify; `INVALID_CREDENTIALS` and 403 don't.
  - `AuthContext.test.tsx` (+2): signs out, clears the cache and token, and remembers why; the start-up 401 of a logged-out visitor is ignored.
- **Browser:** I ended the session from the second tab (`POST /auth/logout`, same cookie) and clicked *Requests* in the first. It went to `/login` with the notice, the stale token was removed, and `from` was `/requests`. Logging in returned to Requests.
- **Status: FIXED AND VERIFIED**

### F-10: server outages looked like being logged out; non-JSON errors crashed parsing

- **Reproduction:** `response.json()` was unguarded, and a failed start-up check of any kind meant "unauthenticated". The new tests failed.
- **Fix:**
  - `client.ts`:
    - A reply that isn't JSON (a proxy's 502/504 page, or the dev proxy with the backend down) becomes `ApiError(status, "SERVER_UNAVAILABLE")`.
    - A failed connection becomes `ApiError(0, "NETWORK_ERROR")`.
    - Both carry "Can't reach FlowDesk right now…" and mark the server unreachable (`onConnectionChange`). The next reply marks it reachable again.
    - JSON 503s from the API itself (e.g. the AI provider) are unchanged.
  - `AuthContext`: an unreachable start-up check sets the new status `unreachable` and checks again every 5 s, instead of logging out.
  - `ProtectedRoute` shows "Can't reach FlowDesk. Retrying…" while unreachable.
  - `ConnectionBanner` (new, in `DashboardLayout`) shows the same message while the app is open. It refetches the page's active data every 10 s until the server answers, then disappears.
- **Tests:**
  - `client.test.ts` (+4): non-JSON 502; network error; unreachable then reachable; a 401 isn't counted as unreachable.
  - `AuthContext.test.tsx` (+1): unreachable, then authenticated on the next check.
  - `ConnectionBanner.test.tsx` (1).
- **Browser:**
  - With the preview backend stopped, clicking *Tasks* kept the user on `/tasks`: the banner said "Can't reach FlowDesk. Retrying…" and the panel said "Can't reach FlowDesk right now…".
  - A full reload with it still down stayed on `/tasks` and showed the retrying screen, not the login page.
  - After I started the backend, the page recovered on its own within about 1 s and the banner went away.
- **Status: FIXED AND VERIFIED**

### F-12: the notification badge and list never refreshed while the app was open

- **Reproduction:** the unread-count query was fetched once and the app-wide `refetchOnWindowFocus` was false. The new tests failed.
- **Fix:** `NOTIFICATION_REFRESH_MS = 60_000` (`api/notifications.ts`). The TopBar badge and the Notifications page list refetch every minute and when the user returns to the tab. Polling pauses while the tab is hidden (React Query's default).
- **Tests:** `TopBar.test.tsx` (+2): every minute (fake timers), and when the user returns to the tab.
- **Browser:** I added one unread notification for the preview owner directly in `patchpreview`. With the page left open on Customers, the badge went from 20000 to **20001** without a reload.
- **Status: FIXED AND VERIFIED**

### F-23: a half-built invoice was lost on Back or a sidebar click

- **Reproduction:** no `beforeunload` or `useBlocker` anywhere. The new tests failed.
- **Fix:**
  - `src/lib/useUnsavedChangesGuard.tsx` (new):
    - While the form has unsaved changes, leaving the page (a link, Back, the sidebar) asks "Leave without saving?" with *Keep it* and *Leave page*.
    - A reload or tab close gets the browser's own warning.
    - After a successful save, `allowLeave()` lets the redirect through.
  - Used on `InvoiceFormPage` (new and edit). Picking a customer now counts as a change.
  - Dialogs (new task, new request) aren't covered. They close only on an explicit Cancel or Escape, not on navigation.
- **Tests:** `InvoiceFormPage.test.tsx` (+3): asks and stays on *Keep it*, then leaves on *Leave page*; an untouched form leaves without asking; `beforeunload` is cancelled while there are changes. The existing create and update tests confirm a save still redirects.
- **Browser:** on *New invoice* I typed a note and clicked *Customers* in the sidebar. The dialog appeared; *Keep it* stayed with the note intact; clicking again and choosing *Leave page* went to `/customers`.
- **Status: FIXED AND VERIFIED**

### The two flaky tests

- **Backend: `test_auth_email_verification.py::test_a_re_sent_link_states_its_real_remaining_validity`.**
  - The app was right and the test was wrong. A brand-new link has exactly 24 hours left when creating it and wording the email land on the same Windows clock tick, so "about 24 hours" is correct.
  - The test now accepts "about 23" or "about 24 hours". Its later checks (4 hours, 10 minutes) are unchanged.
  - Passed **5 of 5** alone, plus the full run below.
- **Frontend: `src/integration/ownerTasksJourney.test.tsx`.**
  - It mounts the whole app, whose pages are code-split. Under load, finding the page's content took longer than Testing Library's 1 s default.
  - `integration/testHelpers.tsx` now sets `asyncUtilTimeout` to 5 s. It applies only to the integration files, because Vitest isolates each file.
  - The flake can't be reproduced on demand. Evidence: the full frontend suite passed **twice in a row while the full backend suite was running**, the condition under which it used to fail.

## Stage 5 result (2026-12-27)

| Check | After Stage 4 | After Stage 5 |
| --- | --- | --- |
| Backend, full suite (`patchtest`) | 1795 passed, 1 failed (flaky), 1 skipped | **1796 passed, 0 failed, 1 skipped** (14 min, while the frontend suite ran twice) |
| Frontend, `vitest run` | 63 files, 317 tests | **65 files, 335 tests, 0 failed**, twice, while the backend suite ran |
| Frontend, `tsc -b --noEmit` | clean | **clean** |

- **Preview data added for the checks (patchpreview only):** one unread "You were assigned a task" notification for the preview owner. The preview session was ended once (F-09) and logged in again.

| Finding | Status |
| --- | --- |
| F-08 developer error screen | FIXED AND VERIFIED |
| F-09 expired session leaves the shell up | FIXED AND VERIFIED |
| F-10 outage looks like a logout; non-JSON crash | FIXED AND VERIFIED |
| F-12 notifications never refresh | FIXED AND VERIFIED |
| F-23 unsaved invoice lost | FIXED AND VERIFIED (invoice form; dialogs not covered) |
| Flaky backend email-link test | FIXED (test assumption) |
| Flaky `ownerTasksJourney` | MITIGATED (not reproducible on demand; passed twice under load) |

All verification is local. Stage 5 was committed to `security/apply-patches` as `b8d9dcb` on 2026-12-27, with the owner's approval.


## Stage 6: operations (F-05, F-18, Celery hardening, F-06, F-19)

Production verification isn't possible from here: there's no staging environment, Sentry project, or GitHub Actions run. Each entry says what was shown locally and what still needs a real environment.

### F-05: no error tracking, request IDs or structured logs

- **Reproduction:** no response carried a request ID, log lines had no correlation field, and no error tracker was wired. The new tests failed before the change.
- **Root cause:** observability was never built. The 500 handler logged with Flask's default format and nothing else.
- **Fix (backend, `app/observability.py`, new):**
  - **Request IDs:** each request takes the caller's `X-Request-ID` if it's a safe token (letters, digits, `._:-`, at most 128 characters), otherwise a new random one. It's echoed in the response (exposed to the frontend through CORS), added to every log record, and passed to Celery in the message headers. The worker binds it for the job's log lines; Beat jobs use `task-<id>`.
  - **Logs:** `LOG_FORMAT=json` writes one JSON object per line with `request_id`. It's the default in production; elsewhere the text format gains `[request_id]`. Empty values copied from `.env.example` fall back to the defaults.
  - **Access log:** the Dockerfile's gunicorn command writes `method path status bytes ms request_id`, with no query string (tokens can travel there) and no client address.
  - **Sentry** (`sentry-sdk==3.1.0`): only when `SENTRY_DSN` is set; the test config forces it off.
    - Collection: no user details, cookies, bodies, query strings or local variables, and request headers limited to user agent, content type and request ID.
    - `before_send` also drops anything personal that gets through, masks email addresses in messages, exceptions and breadcrumbs, and adds the request, user and organization IDs.
  - The invitation-failure log line now names the invitation ID instead of the email address.
- **Two problems the tests caught before they shipped:**
  1. **Errors would never have been reported.** Sentry SDK 3.x turns no log lines into events by default, and the app's 500 handler logs the error and returns the JSON envelope instead of re-raising, so Flask's hook never fires. The SDK is now configured to report error-level log lines.
  2. **Sentry would have leaked session credentials.** Its auto-enabled Redis integration recorded Redis keys in breadcrumbs, and the session key contains the session cookie, which is a login credential. Auto-enabled integrations are now off (only Flask, logging and Celery are listed), and any Redis breadcrumb is dropped as a backstop.
- **A third problem, found by the first full-suite run:** after `tests/test_migrations.py` ran, three observability tests failed, but each passed on its own.
  - Cause: `migrations/env.py` called `logging.config.fileConfig()` with its default `disable_existing_loggers=True`, which switches off every logger that already exists, the app's own included. Any process that runs migrations in-process (the test suite, a `flask shell`) would then have silently dropped the app's error log lines, and with them the Sentry reports.
  - Fix: `disable_existing_loggers=False`.
  - Proof: `test_config.py`, `test_migrations.py` and `test_observability.py` run together gave 3 failed with the old line and 46 passed with the new one.
- **Unrelated test fix in the same run:** `test_sign_up_takes_only_the_email_and_creates_no_account` expected exactly one pending registration, but the e2e run had left rows in the shared test schema. The fixture now clears them before the test as well as after.
- **Fix (frontend, `src/lib/errorTracking.ts`, new):**
  - `@sentry/react@11.29.0`, only when `VITE_SENTRY_DSN` is set. It's loaded as a separate chunk; the main bundle doesn't contain it.
  - SDK v11 `dataCollection`: no user details, cookies, bodies or query strings, and only the user-agent header.
  - `beforeSend` and `beforeBreadcrumb` strip query strings and fragments from every URL (reset, invitation and verification links carry tokens there), drop all headers but the user agent, keep only the user ID, and mask email addresses.
  - The route error page reports caught errors, which the SDK never sees by itself. The auth and organization contexts set the user and organization IDs.
  - The build's Content-Security-Policy adds the DSN's ingest origin to `connect-src`, or the browser would block the reports.
- **Tests:**
  - `tests/test_observability.py` (23).
    - Request IDs: new, kept, unsafe ones replaced, on 404s and 500s, on log records, not leaking between requests.
    - Celery: the sender's ID is used, `task-<id>` without one, and queuing an AI job sends the ID.
    - Logs: JSON format, the production default, empty settings, one handler only.
    - Sentry: off without a DSN, and off in tests even with one in the environment.
    - Error report: a real Sentry client sends a 500 through a capturing transport. The test asserts the report carries the request, user and organization IDs and none of: session cookie, query token, body password, CSRF header, three email addresses, local variables.
  - `src/lib/errorTracking.test.ts` (3): off without a DSN; the init options; a report with tokens in the URL, referrer, navigation, fetch and console breadcrumbs comes out clean.
- **Live (preview backend on :5001):**
  - `/health` returned a new 32-character ID each time; `X-Request-ID: preview-check-42` was echoed on a 401.
  - The dev log now prints `[request_id]`. Werkzeug's own access lines show `-` because they're written after the request ends; in production gunicorn's access line carries the ID instead.
  - The gunicorn format string couldn't be run on Windows (gunicorn needs `fcntl`). Its atoms (`m U s b M {header}o`) were checked against gunicorn 23's `glogging.py`.
- **Celery, live:** a job sent with a `request_id` message header logged `request_id=crash-test-late` in the worker, also on its redelivery (see Celery hardening).
- **Not verifiable here:**
  - Delivery to a real Sentry project: needs an account and DSN.
  - Alert rules: platform configuration, listed in `docs/OPERATIONS.md` section 6.
- **Status: FIXED BUT NOT FULLY VERIFIED** (code and scrubbing verified locally; real delivery and alerting need accounts)

### F-18: health checks ignored Redis

- **Reproduction:** there was no readiness endpoint (`/health/ready` was a 404). `/health` reported only the database and always answered 200. With Redis down, nobody can log in.
- **Fix:**
  - `GET /api/v1/health/ready` returns 200 only when PostgreSQL and Redis both answer; otherwise 503 `NOT_READY`, with each check's status in `details` and the failing one named in the message.
  - Like `/health`, it's served without the Cloudflare origin header, so platform probes can reach it.
  - The session Redis client now has 5-second connect and read timeouts (`REDIS_SOCKET_TIMEOUT_SECONDS`). Before, a Redis that stopped answering would hold request threads with no time limit.
  - Documented in `openapi.yaml` (valid) and `API.md`.
- **Tests:** `tests/test_health_readiness.py` (6): ready; Redis refused; Redis timing out; database down; liveness stays 200 with Redis down; bounded client timeouts. Plus `test_trusted_proxy.py` (+1): readiness without the origin secret.
- **Live:**
  - Preview backend with Redis up: 200 `{"database":"ok","redis":"ok"}`.
  - Restarted against a closed Redis port (6399): `/health/ready` answered **503 in 4.3 s** with `redis: unavailable`, while `/health` answered 200 in 0.2 s.
  - Restored to the normal Redis; 200 again.
- **Status: FIXED AND VERIFIED** (locally)

### Celery hardening (audit Phase 18): a worker crash lost the job

- **Reproduction:** the worker acknowledged a job when it started. Two scratch workers ran on a separate Redis DB 7 (not the owner's DB 0 or the preview's DB 5), one per behaviour. Each got a 30-second job and was killed with `taskkill /F` while the job ran.
  - With **early acknowledgement (before)**, the job was gone: Redis held nothing to redeliver.
- **Fix:**
  - `app.ai_jobs.queues.worker_reliability_settings()`: `task_acks_late`, `task_reject_on_worker_lost`, `worker_prefetch_multiplier=1`, and a `visibility_timeout` from `CELERY_VISIBILITY_TIMEOUT_SECONDS` (default 3600).
  - The worker refuses to start if the timeout isn't longer than the longest task, which would otherwise make running jobs start twice.
  - Task time limits now come from the same module, so the check and the limits can't drift apart.
  - Safe because every task is idempotent: `run_ai_job` runs only a `queued` job and claims it in Redis, and the weekly report holds a lock per organization and week and refuses a second report for the same week.
- **Tests:** `tests/test_celery_reliability.py` (5): settings on; timeout longer than the longest task; a short timeout is refused; longer AI deadlines raise the bar; a redelivered AI job that already started doesn't call the AI again.
- **Live:**
  - With **late acknowledgement (after)**, the killed job stayed in Redis's `unacked` set. After the 160-second test timeout it was redelivered to the restarted worker, which ran it to the end: `start delivery=1 … pid=12796`, then `start delivery=2 … pid=14332`, then `done delivery=2`, with the same request ID both times.
  - One step was done by hand. On Windows, Celery never runs its event loop, and kombu's periodic restore sweep (every ~100 s) runs on that loop. So I made the same `QoS.restore_visible()` call the sweep makes on Linux. On Render's Linux workers that sweep runs by itself; that part is not verified here.
  - The scratch workers were stopped and DB 7 emptied (it held only test keys).
- **Status: FIXED BUT NOT FULLY VERIFIED** (crash, survival and redelivery shown; the automatic sweep runs only on Linux)

### F-06: no verified restore; operations docs removed

- **Fix:**
  - New `docs/OPERATIONS.md`: services and start commands (one Beat), production configuration, deploy steps (pre-deploy migration, readiness health path), migrations policy, rollback for API, worker, scheduler, frontend and migrations, backups, the restore procedure (always into a new database), the restore drill, logs, request IDs and error tracking, background jobs, secret rotation with the effect of each, and an incident checklist.
  - The READMEs stay minimal, as the owner made them; the guide lives in `docs/`.
  - `backup_db.sh` pointed at a README section that no longer exists; it now points at `docs/OPERATIONS.md`. `restore_db.sh` says to restore into a new database.
  - Recovery targets (data loss and recovery time) are left as an open owner decision, not invented.
- **Drill:** schema level, because this database user can't create databases.
  - Dumped `patchpreview` with `backup_db.sh`'s flags (`pg_dump --format=plain --no-owner --no-privileges`, gzipped): **6.1 MB in 2.1 s**.
  - Restored into a new scratch schema `patchrestore` in one transaction with stop-on-error: **5.3 s**. Schema names were rewritten outside the COPY data only, after checking the dump named no other schema.
  - Compared: **23 tables, 125,826 rows, 0 mismatches**; migration revision `b8d4f2a6c913` on both. Spot counts: organizations 2, users 122, invoices 5,008, payments 2,476, tasks 20,009, customers 3,005.
  - Then dropped `patchrestore`. No other schema was written to.
- **Not verified:** a full restore into a fresh database, and a Render managed-backup restore. Both need staging.
- **Status: PARTIALLY FIXED** (procedure documented and a schema-level restore proven; a full-database restore is BLOCKED on a staging environment)

### F-19: CI scope; the e2e tests wrote into the developer's database

- **Reproduction:** `playwright.config.ts` used `reuseExistingServer: true` on :5173 and :5000, which are the ports the owner's own dev servers use. A local e2e run therefore created its test users and organizations in the owner's development database. The backend command (`FLASK_ENV=testing ./.venv/Scripts/python.exe …`) only worked in a Unix shell with a Windows path. CI ran no e2e, no dependency audit, and had no Dependabot.
- **Fix:**
  - **E2E isolation:** the tests start their own servers on :5175 and :5002 and never reuse a running one.
    - The database must be named in `E2E_DATABASE_URL`; the run refuses to start otherwise. It's passed as both `TEST_DATABASE_URL` and `DATABASE_URL`, so a local `.env` can't be picked up.
    - Environment goes through Playwright's `env` (works on Windows too), and Vite's `/api` proxy target can be set with `FLOWDESK_API_PROXY`.
  - **CI** (`.github/workflows/ci.yml`):
    - Read-only `permissions`.
    - An e2e job with its own Postgres service, migrations and the installed Chrome.
    - `pip-audit` on the backend requirements and `npm audit --omit=dev --audit-level=high` on the frontend.
  - **Dependabot:** weekly for pip, npm (minor and patch grouped) and Actions.
  - **ESLint and Ruff steps: NOT APPLICABLE.** The repository has no ESLint or Ruff configuration, and adding lint rules is a separate decision.
- **New finding while adding the audit:** `pip-audit` reported three known vulnerabilities in the pinned backend packages.
  - **Flask 3.0.3** (CVE-2026-27205, a missing `Vary: Cookie` on some session accesses). Already mitigated by `Cache-Control: no-store` on every API response. **Upgraded to 3.1.3.**
  - **python-dotenv 1.0.1** (CVE-2026-28684, symlink following in `set_key`/`unset_key`). Not used by the app. **Upgraded to 1.2.2.**
  - **Pillow 13.0.0** (CVE-2026-137940, an `ImageMath` division crash). No fixed release exists, and neither the app nor any installed dependency calls `ImageMath` (checked). CI ignores this one advisory, with the reason in the workflow, until Pillow ships a fix.
  - After the upgrade: `pip-audit` reports no known vulnerabilities (1 ignored), and `npm audit` reports 0.
  - The suite ran against the upgraded Flask in a separate venv, because the owner's main checkout shares the backend venv and still pins 3.0.3.
- **Verify:**
  - Locally, with servers on :5175 and :5002 and the throwaway `patchtest` schema: **3 of 3 e2e tests passed**.
  - Without `E2E_DATABASE_URL` the run stops with the message.
  - Both YAML files parse, and every step has `uses` or `run`.
- **Not verified:** the workflow itself runs only on GitHub; that needs a push, which is the owner's call.
- **Status: FIXED BUT NOT FULLY VERIFIED** (e2e isolation verified locally; the CI run needs a push)

## Stage 6 result (2026-12-27)

| Check | Result |
| --- | --- |
| Backend suite (Flask 3.1.3, python-dotenv 1.2.2, separate venv, `patchtest` schema) | 1831 passed, 0 failed, 1 skipped (12 min 21 s) |
| Frontend suite (vitest) | 66 files, 338 tests passed |
| TypeScript (`tsc -b --noEmit`) | clean |
| E2E (Playwright, own ports :5175/:5002, `patchtest`) | 3 of 3 passed |
| `pip-audit` / `npm audit --omit=dev` | 0 known vulnerabilities (1 Pillow advisory ignored, no fix released) / 0 |
| OpenAPI spec | valid |

| Finding | Status |
| --- | --- |
| F-05 error tracking, request IDs, structured logs | FIXED BUT NOT FULLY VERIFIED (real Sentry delivery and alert rules need accounts) |
| F-18 readiness check | FIXED AND VERIFIED (locally) |
| Celery hardening | FIXED BUT NOT FULLY VERIFIED (automatic redelivery sweep runs only on Linux) |
| F-06 restore and operations guide | PARTIALLY FIXED (full-database restore BLOCKED on staging) |
| F-19 CI scope and e2e isolation | FIXED BUT NOT FULLY VERIFIED (workflow runs only after a push) |
| New: vulnerable Flask and python-dotenv pins | FIXED AND VERIFIED (upgraded; full suite passed) |

The main checkout's shared `backend/.venv` still has Flask 3.0.3. Run `pip install -r requirements.txt` there after merging. All verification is local. Stage 6 was committed to `security/apply-patches` as `b5cbe5a` on 2026-12-27, with the owner's approval.

## Stage 7: specification gaps (F-14, member deactivation, F-07, F-20)

F-15 isn't in this stage. The plan puts only its policy-wording fix in Stage 8, because the retention and deletion decision (D5) is deferred.

### F-14: Analytics CSV/PDF exports had no button

- **Reproduction:** the four `…/analytics/*/export` routes worked, but nothing in `frontend/src` linked to them, so FR-035 wasn't met in the product.
- **The audit's 422 on the overview export:** not reproduced. The route answers 422 only when the required `format` parameter is missing, which is the documented behaviour. The new links always send it.
- **Fix:**
  - `analyticsExportUrl()` in `src/api/analytics.ts` builds the same period parameters as the JSON calls, plus `format`.
  - `ExportLinks` renders "Export CSV" and "Export PDF" beside each section's title, as plain `download` links. They're ordinary GETs that send the session cookie, like the existing invoice PDF link.
  - The links appear only where their section does, so they follow the same role gates, and not while a custom range is half-entered.
- **Related bug found and fixed:** the page showed "Employee performance" to every role, but the backend serves it only to Owner and Manager (everyone) and Employee (themselves). Accountant and Customer Support got a permission error in that section, and would have got a refused download from the new links.
  - New `canViewEmployeeAnalytics()` gates the section, its request and its links.
  - The old comment claiming "every active role can reach" that endpoint was wrong and is corrected.
- **Tests:** `AnalyticsPage.test.tsx` (+6):
  - Owner: 8 links with exact URLs.
  - Manager: 6 links, none for finance.
  - Employee: only the employee performance pair.
  - Accountant and Customer Support: no employee performance section, request or link.
  - A custom range hides the links until both dates are set, then exports that range.
  - Both role cases were confirmed to fail on the old "every role" rule; 10 of 10 pass on the new one.
- **Live (preview, Owner, 122 employees and 5,008 invoices):**
  - All 8 links answered **200** with `text/csv` or `application/pdf` and `attachment; filename="<section>-2026-12-01-to-2026-12-31.<ext>"`. CSVs of 238 B to 5.2 KB; PDFs of 9 to 21 KB in 0.2 to 2.1 s, starting `%PDF-1.7`.
  - A custom range of 1 to 30 November produced `financial-report-2026-11-01-to-2026-11-30.csv` with one row per currency (USD and EUR, the Stage 1 currency split).
  - Clicking a link left the page in place. The browser pane doesn't show its downloads, so the file was verified through the same request instead.
  - **Side note:** the preview's dev server, running since 26 December, first crashed this page with "Invalid hook call" from a second copy of React. Vite's pre-bundled dependencies were stale after `@sentry/react` was installed mid-run. A restart fixed it. This affects only a long-running dev server, not the built app (`vite build` passed).
- **Status: FIXED AND VERIFIED** (locally)

### Member deactivation left open work assigned with no prompt (audit section 9)

- **Reproduction:**
  - `update_member` (Settings, "Remove access") and `update_employee_profile` (profile set to inactive or suspended) changed only the status.
  - Nothing told the person doing it that open tasks or requests were still assigned.
  - Afterwards the task and request lists showed that person's items with "—" as assignee, which reads as "unassigned", because the employee directory lists active members only. The assignee filter couldn't select them either.
- **Specification:** FD-023 says inactive employees "keep historical task ownership", so nothing is unassigned automatically. Choosing a new owner stays a person's decision (plan: "No automatic reassignment").
- **Fix (backend):**
  - `open_assignment_counts()` counts tasks not completed or cancelled and requests not resolved or closed, the same definitions as the analytics figures.
  - Both PATCH routes return `open_assignments: {open_tasks, open_requests}` when the member's resulting status isn't active. Documented in `openapi.yaml` (valid) and `API.md`.
  - Only Owner and Manager can deactivate anyone, and both can see and reassign all tasks and requests, so the counts reveal nothing new.
- **Fix (frontend):**
  - `OpenAssignmentsNotice` appears after removing access (Settings) or saving an inactive or suspended profile. For example: "Bea still has 3 open tasks and 1 open request. They stay assigned to Bea until you reassign them." It has "Review their tasks" and "Review their requests" links, shown only when there is something to review.
  - The task and request lists accept `?assignee=<id>` (anything that isn't an id is ignored). They label an assignee missing from the directory "Removed member" in rows and in the filter, instead of "—".
- **Tests:**
  - `tests/test_deactivation_assignments.py` (6):
    - Counts exclude closed work, other members' work, unassigned work and other organizations' work.
    - Nothing is reassigned (5 tasks and 4 requests stay).
    - No counts on restore or a role change.
    - Inactive and suspended profiles report.
    - An active profile save doesn't.
  - Frontend (+7):
    - Notice text, links and Dismiss.
    - No notice for zero.
    - Profile notice without a requests link.
    - Both lists honour `?assignee=`, show "Removed member", and ignore a malformed id.
- **Live (preview):**
  - Removed "Ivan Invitee"'s access in Settings. The notice said he "still has 5925 open tasks", which matches the list by status exactly (2,055 to do + 1,968 in progress + 1,902 under review; 2,001 finished ones excluded). There was no requests link (0 requests).
  - "Review their tasks" opened `/tasks?assignee=…` with the filter set to "Removed member" and every row labelled "Removed member".
  - Restored his access afterwards: active again, all 9,926 tasks still assigned to him.
  - The count then displayed without a separator, so counts now use thousands separators ("5,925").
- **Limitations:**
  - Reassignment is one item at a time, with the existing assignee control; there is no bulk reassign.
  - The linked list shows all of the person's tasks, finished ones included. The list API takes one status at a time, and widening it was left out of this stage.
- **Status: FIXED AND VERIFIED** (locally)

### F-07: No reminders or overdue notifications (FR-038, spec §14)

- **Reproduction:** the only Beat entry was the weekly AI sweep. `notifications/service.py` called "deadline approaching/overdue" a documented gap, and no code ever created a time-based notification.
- **Fix:**
  - `app/reminders/service.py`: an hourly sweep, Beat entry `send-daily-reminders` at minute 5, task `send_daily_reminders`. It goes on the existing `ai_scheduled` queue, which the documented worker already reads, so no deploy change is needed.
  - Each organization is handled at or after 08:00 in its own timezone; a missed hour is caught up by the next one.
  - Reminders:
    - `task_due_soon`: due today or tomorrow.
    - `task_overdue`: past due, within a 7-day look-back so the first run doesn't flood everyone with months-old items.
    - Both go to the assignee, or the creator while unassigned.
    - `invoice_overdue`: stored overdue status and a passed due date, after the same refresh invoice reads apply. Goes to active Owners and Accountants.
  - Only active members are notified.
  - Sent once: **additive migration `d7e3a9c41f58`** adds a nullable `notifications.dedupe_key` plus a partial unique index on (recipient, dedupe_key). Inserts use `ON CONFLICT DO NOTHING`, with a key like `task_overdue:<id>:<due date>`, so retries, hourly runs and overlapping sweeps never duplicate a reminder, while a moved deadline gets a fresh one.
  - One organization's failure is rolled back and logged; the rest carry on.
  - The migration was applied to `patchtest` and `patchpreview` only, never `public`.
- **Invitations (no new code):**
  - "Invitation received" can't be a notification row: its recipient must be a member of the organization, and an invitee isn't one yet. An existing user already sees the invitation in the app, in the home page's pending-invitations panel (`GET /invitations/mine`, covered by `test_invitations_mine.py`), next to the email.
  - Invitation expiry needs no sweep, because `status` is derived from `expires_at` on every read.
  - Both are documented in `DATABASE.md` and the notification service's docstring, replacing the old "gap" wording.
- **Tests:** `tests/test_reminders.py` (10):
  - Due today and tomorrow (exact titles and bodies).
  - Overdue within the look-back; closed and undated tasks skipped.
  - Three sweeps give one reminder each; due-soon then overdue gives exactly one of each.
  - A moved deadline gives a fresh reminder.
  - Unassigned work goes to the creator; inactive members get nothing.
  - Overdue invoices go to Owner and Accountant only (not the Manager), the status is refreshed, and inconsistent overdue-with-future-due-date rows are skipped.
  - Timezone boundary: Tokyo's tomorrow at 23:30 UTC; Los Angeles skipped before 08:00 local.
  - Tenant scoping and one failing organization not stopping the others.
  - Event notifications are unaffected by the index.
  - Also passed: the notification, Celery and AI-job suites (37).
- **Live (preview, real Celery worker and Beat, broker on scratch Redis DB 7):**
  - First run through the broker: 793 reminders in 0.56 s; later runs created 0.
  - The run exposed a real gap: 151 reminders for invoices stored as `overdue` with future due dates (left by my earlier bulk preview seeding; the app itself can't produce them). I added the passed-due-date guard and its test, and removed those 151 preview rows.
  - Result: 117 due soon, 468 overdue tasks and 57 overdue invoices. That matches the predicted counts exactly, with no duplicates, no inactive or cross-organization recipients, and invoice reminders only to the Owner (the org has no Accountant).
  - **Beat fired `send-daily-reminders` on schedule at 15:05:00 UTC**; the worker ran it in 0.34 s and created nothing new.
  - The Notifications page lists the reminders (badge 20,001 → 20,368), and the first one opens its task (To Do, due 2026-12-24, as the reminder says).
- **Side finding (probe only):** a hand-built Celery client in my check didn't deliver its messages. The two real senders both delivered: Beat through the app's config, and the web process's `_celery_client`.
- **Status: FIXED AND VERIFIED** (locally)

### F-20: No seed or demo data (spec §16)

- **Reproduction:** `backend/scripts` held only backup and restore, the app had no CLI commands, and nothing created the §16 dataset.
- **Fix:** `flask seed-demo` (`app/demo/seed.py`, `app/demo/cli.py`, registered in `create_app`).
  - It creates the fictional organization "Juniper Street Bakery" with exactly the §16 counts.
  - Everything goes through the API's own services (task and request transitions, invoice totals, payment caps, D4 payment dates), so balances, histories, activity entries and notifications are consistent.
  - Randomness comes from a fixed seed, so every run gives the same data.
  - Refusals happen before anything is written: under the production configuration, and when any demo account already exists (no duplicating, no mixing into a used database).
  - No password is in the code: `--password` / `DEMO_PASSWORD`, or a random one printed once.
  - Demo accounts are documented in `docs/DEMO_DATA.md` (the READMEs stay minimal).
- **Tests:** `tests/test_seed_demo.py` (4):
  - Exact counts per role and entity, and every task and request status.
  - Invoice states 3/3/3/4/1/1, with payments that add up (paid = total; partial strictly between).
  - All emails on the fictional domain and verified.
  - The documented accountant account signs in.
  - The production refusal writes nothing; a second run is refused with 1 org and 30 tasks still present; the generated password is shown.
- **Live (scratch schema `demoseed`):** `flask seed-demo` finished in 4.6 s and listed the 13 accounts; a second run was refused with the "already exist" message.
  - The production-config attempt stopped at app start-up because production settings (SMTP) are required. The command's own refusal is therefore proven by pytest, not by a live production run.
- **Deliberate deviation:** §16 says "~50 activity-log records and notifications". The real services record 115 activity entries and 78 notifications for exactly the §16 entities (31 days, 4 actors, 10 recipients). Cutting them down would leave a history that disagrees with the data, so they are kept.
- **Status: FIXED AND VERIFIED** (locally; never run against production)

### Stage 7 results (2026-12-27, local only)

| Finding | Status |
| --- | --- |
| F-14 Export buttons | FIXED AND VERIFIED (locally) |
| Member deactivation leaves assignments | FIXED AND VERIFIED (locally); no bulk reassign |
| F-07 Reminders and overdue notifications | FIXED AND VERIFIED (locally); additive migration `d7e3a9c41f58` |
| F-20 Seed and demo data | FIXED AND VERIFIED (locally); activity and notification counts exceed §16's "~50" on purpose |

| Check | Result |
| --- | --- |
| Backend, full suite (`patchtest`) | 1851 passed, 1 skipped (Stage 6: 1831 + 20 new) |
| Frontend, vitest | 351 passed (Stage 6: 338) |
| `tsc -b --noEmit` / `vite build` | clean / built |
| OpenAPI validation | valid |
| Migration | applied to `patchtest` and `patchpreview` only; production needs `flask db upgrade` before the new code runs |

Not done in this stage: no production or staging run, and no commit (awaiting approval).

## Stage 8: integrity, UX, accessibility, performance (F-16, F-22, F-24, F-25, F-15 wording)

### F-16: Duplicate department names allowed

- **Reproduction:** the preview already held two active departments named "Kitchen" in Northwind Bakery. Creating "kitchen" again through the API succeeded before the fix.
- **Root cause:** `departments/service.py` trimmed the name but never compared it with the organization's other departments, and there's no database constraint.
- **Fix:**
  - `_ensure_name_available()` refuses a name already used by another **active** department in the same organization, compared case-insensitively after trimming. The answer is `409 DEPARTMENT_NAME_TAKEN` with the message `A department named "<name>" already exists.`
  - `create_department` checks after trimming. `update_department` checks when the name changes or a department is reactivated, and checks **before** changing anything, so a refused request leaves the row as it was.
  - Inactive departments don't count, so a retired name can be reused. The old department then can't be reactivated under that name until it's renamed.
  - The frontend already shows `ApiError.message` in the create and edit dialogs, so no frontend change was needed.
- **No unique index, on purpose:** existing duplicates (like the preview's two "Kitchen" rows) would make such a migration fail, and merging them is a data decision for the owner. The service check covers every write path, since departments are only written through this service. Two simultaneous creates of the same name could still both succeed; that's an accepted gap at this severity.
- **Test-harness finding:** the first version checked after setting the new name. In pytest-flask, all of a test's requests share one request context and one database session, so the flushed UPDATE kept a row lock, and the test's cleanup `DELETE` waited forever (`pg_stat_activity` showed the connection "idle in transaction"). Reproduced by restoring that version (timeout, exit 124). Real requests are unaffected: two plain-script probes showed every request, including a flush-then-409, ending "idle" after `ROLLBACK` with the row untouched. Checking before mutating removed the hang and is the cleaner order anyway.
- **Tests:** `test_departments_unique_name.py` (7):
  - "Kitchen", "kitchen" and "  KITCHEN  " refused with the exact message.
  - A refused rename changes nothing, not even other fields in the same request.
  - Renaming a department to its own name in another case is allowed.
  - A retired name can be reused; reactivating the old one is refused while the name is taken, and allowed with a new name.
  - The same name in two organizations is allowed.
  - All 65 department tests pass.
- **Live (preview, Owner):** "+ New department" → "  KITCHEN " → Enter. The dialog stayed open with the alert `A department named "KITCHEN" already exists.` The network log shows the 409; the list still shows two "Kitchen" departments.
- **Docs:** `API.md` and `openapi.yaml` (a 409 on create and update).
- **Status: FIXED AND VERIFIED** (locally). The two existing "Kitchen" duplicates in the preview are left for the owner to rename or merge.

### F-22: Mobile list screens put the filters before the results

- **Reproduction (390 × 844, preview, Owner):** the first result row started at Tasks 864 px, Invoices 1,085 px, Requests 801 px and Customers 545 px. On Tasks and Invoices it was below the first screen.
- **Fix:** a shared `FilterPanel` (`src/components/FilterPanel.tsx`) replaces the filter `<form>` on Tasks (list and My Tasks), Invoices, Customers, Requests and Employees.
  - Below `md` (768 px) the form is hidden behind a "Filters" button, which shows how many filters are in use ("Filters (1)") and has `aria-expanded`/`aria-controls`. Searching closes it so the results show.
  - From `md` up the form is always visible and the button is hidden, so desktop layout is unchanged.
  - The fields, their state and the search logic are unchanged in each page.
- **Tests:** `FilterPanel.test.tsx` (4): starts collapsed with the right classes and ARIA, opens on click and closes after searching, shows the count, counts only filled values. The six affected page test files (42 tests) pass unchanged.
- **Live (390 × 844):**
  - First row now at Tasks 310 px, Invoices 687 px (the totals summary sits above the table), Customers 303 px, Requests 247 px. On Employees the form is hidden too (`display: none`).
  - Tasks: opened Filters, set Status to To Do, Search. The panel closed, every row showed "To Do", and the button read "Filters (1)".
  - At 1280 × 800 the same page showed the form (`display: flex`, still set to To Do) and hid the button.
- **Status: FIXED AND VERIFIED** (locally, Chromium). WebKit not rechecked.

### F-24: Small touch targets on the calendar and board

- **Reproduction (1280 × 800, mouse):** 210 controls under 24 × 24 px on the calendar (the 20 × 20 "+" buttons, 16 px task chips and "+N more" buttons) and 100 on the board (20 px task title links).
- **Fix:**
  - Calendar "+" is 24 × 24, and 44 × 44 on touch screens (Tailwind's `pointer-coarse:` variant, which emits `@media (pointer: coarse)`; confirmed in the built CSS).
  - Task chips and "+N more" are at least 24 px tall; the phone list's "+N more" is 44 px on touch.
  - Board title links are at least 24 px tall; the board's status buttons are 44 px on touch (36 px with a mouse, already above 24).
- **Re-scan (every button, link, select and input in `main`):**
  - 1280 × 800, mouse: calendar 210 → **0**, board 100 → **0** under 24 px. The "+" measures 24 × 24.
  - 375 × 812 with touch emulation (`pointer: coarse` true): **0** under 24 px on both. "+" 44 × 44, "+N more" 88 × 44, board status buttons 44 tall, no horizontal scroll.
- **Tests:** `TaskCalendarPage` and `TaskBoardPage` tests (13) pass. jsdom has no layout, so the sizes are verified by the browser re-scan, not by unit tests.
- **Status: FIXED AND VERIFIED** (locally, Chromium). Inline links inside table rows are still under 24 px; WCAG 2.5.8 exempts inline links, as the audit noted.

### F-25: Activity and notification lists scan and sort the whole table

- **Reproduction (`patchpreview`: 60,042 activity rows in one organization; 20,368 notifications for one member):** every page read all matching rows and ran a top-N sort.

  | Query | Before | After |
  | --- | --- | --- |
  | Activity, page 1 | 60.3 ms (seq scan + sort; first query after start, so partly a cold cache) | 0.06 ms (index scan) |
  | Activity, page 40 (offset 975) | 14.7 ms (sort) | 2.4 ms (index scan) |
  | Notifications, page 1 | 5.3 ms (sort) | 0.04 ms (index scan) |
  | Notifications, unread only | 5.3 ms (sort) | 0.04 ms (index scan) |

- **Fix:** migration `e5b1c7d2a904`, additive only:
  - `ix_activity_logs_org_created_at` on (`organization_id`, `created_at DESC`).
  - `ix_notifications_recipient_created_at` on (`recipient_membership_id`, `created_at DESC`). The recipient determines the organization, so it doesn't need the org column.
  - Built `CONCURRENTLY` (in Alembic's autocommit block) so a live database keeps accepting writes while they build. Downgrade drops just these two. No existing index is dropped, including the now-redundant single-column ones; that cleanup can come later.
  - The same indexes are declared on the models.
- **Applied to:** `patchtest` (by the test suite) and `patchpreview` only. Not the user's `public` schema.
- **Tests:** `test_migrations.py` (3, upgrade and downgrade) passes. The Activity and Notifications pages in the preview load as before.
- **Not done:** the `count(*)` each page runs for its total still counts every matching row; with these indexes it no longer sorts. The retention part of F-25 belongs to D5 (deferred).
- **Status: FIXED AND VERIFIED** (locally, preview data). Production needs `flask db upgrade`; building concurrently on a large table takes longer but doesn't block writes.

### F-15: Privacy policy wording about deletion

- **Reproduction:** the policy said "Deleting a task or customer request in FlowDesk removes it permanently". The activity record keeps the title: `task_deleted` (`tasks/service.py:554`) and `request_deleted` (`customer_requests/service.py:590`) both store `{"title": …}`.
- **Fix:** the sentence now reads "…removes it permanently, but the activity record keeps an entry saying who deleted it and when, including its title." No rule changed; the text now matches what the code does.
- **Test:** `LegalPages.test.tsx` (+1) checks the new sentence in the retention section.
- **Open for the owner:** the policy's "last updated" date (`LEGAL_UPDATED`, 28 November 2026) is shared with the Terms page, which didn't change, so I left it. Update it if this counts as a policy change.
- **Status:** wording **FIXED AND VERIFIED** (locally). The rest of F-15 (account and organization deletion, data export) stays **BLOCKED** on D5.

### Stage 8 results (2026-12-27, local only)

| Finding | Status |
| --- | --- |
| F-16 Duplicate department names | FIXED AND VERIFIED (locally); service check, no unique index |
| F-22 Mobile filters before results | FIXED AND VERIFIED (locally, Chromium) |
| F-24 Small touch targets | FIXED AND VERIFIED (locally, Chromium) |
| F-25 Activity and notification list indexes | FIXED AND VERIFIED (locally); additive migration `e5b1c7d2a904` |
| F-15 Policy wording | Wording FIXED AND VERIFIED; deletion and export BLOCKED on D5 |

| Check | Result |
| --- | --- |
| Backend, full suite (`patchtest`) | 1858 passed, 1 skipped (Stage 7: 1851 + 7 new) |
| Frontend, vitest | 356 passed (Stage 7: 351 + 5 new) |
| `tsc -b --noEmit` / `vite build` | clean / built |
| OpenAPI validation | valid (after adding the department 409s) |
| Migration | applied to `patchtest` and `patchpreview` only; production needs `flask db upgrade` |

Not done in this stage: no production or staging run, no WebKit recheck of F-22/F-24, and no commit (awaiting approval). The plan's status lines for Stages 1–6 are stale; the log is the record, and the plan will be synced in Stage 9.

## Stage 9: verification and release gate (2026-12-27, local only)

Full write-up: [FINAL-REPORT.md](FINAL-REPORT.md). Evidence in brief:

- **Plan sync:** every status line in REMEDIATION-PLAN.md now matches this log; no NOT FIXED remains apart from the new F-26.
- **Per-role workflows: 35 of 35.** Scratch server on port 5003 against the `demoseed` schema (Redis DB 7), brought to migration head first. Owner, Manager, Employee, Accountant and Customer Support each ran their real jobs end to end (task lifecycle with approval; invoice, part payment, void with reason, cancel; every D3 request path), plus the refusals in `app/authz/permissions.py`. Two script mistakes on the first run (a missing required `period` parameter; the payment response nests `payment`) were mine and were fixed before the counted run.
- **Tenant and security probe: 62 of 62.** The audit's `probe.py` on the preview, with expectations updated where the product changed, plus TN-7..9 and AZ-8 for the void and request routes. FN-17 (second void returns 200) and FN-12 (empty draft saved) first failed as written; both were confirmed as correct behaviour live: a second void changes nothing and logs nothing, and issuing an empty draft is refused with 422.
- **Dependencies:** `npm audit` 0; `pip-audit==2.9.0` (the CI command) no known vulnerabilities, 1 documented ignore.
- **Load test** (audit script, dev server): no errors at 1–50 parallel clients; throughput 10–20% below the audit's. Analytics employees went from 32 to 472 ms p50 because the preview org grew from 2 to 122 members in Stage 3; the per-member query loop is recorded as **F-26 (NOT FIXED)**.
- **Rollback finding:** migration `3c9e5b7a1d42` renames `organizations.logo`, so pre-release code can't run on the upgraded schema. The rollback plan therefore rolls back within the branch (not below `50c3bcc`, and not below `4757076` once any payment is voided).
- **Readiness score:** 95/100 on local evidence (audit 63). **Verdict: READY FOR STAGING**; production waits on the staging checks in FINAL-REPORT.md §1 and on D5.
- **Cleanup:** the scratch server on port 5003 was stopped. Preview and `demoseed` contain the probe's test objects (scratch schemas only).

## F-26: Employee performance analytics ran five queries per member (fixed after Stage 9)

- **Reproduction:** found by the Stage 9 load test. The endpoint's p50 was 472 ms at 122 members (32 ms in the audit, when the preview org had 2 members). `get_employee_performance` looped over every member and ran five queries each. A new query-count test showed 24 queries for 4 members and 84 for 16.
- **Fix:** `backend/app/analytics/service.py`. Five queries in total, whatever the member count: the member ids (unchanged), names in one join, and assigned counts, completion rows and overdue counts, each filtered by `assignee_membership_id IN (...)` and grouped by assignee. Same filters as before; the per-member arithmetic, the order of members and the skipping of a target membership from another organization are unchanged. No schema change.
- **Tests:** `test_analytics_employee_queries.py` (2):
  - Parity with a frozen copy of the old implementation, for all members, one target, an inactive target, a foreign target and `OWN` scope, on data covering in-period and earlier tasks, completions inside and after the period, overdue open and cancelled tasks, an idle member, an inactive member, unassigned work and another organization's tasks.
  - Query count: 5 for 4 members and 5 for 16 (the old code failed this test). A first ceiling of 6 counted 3 reloads caused by the test's own `expire_all()`; the test now reads the ids first, and the 5 statements were listed and checked.
  - The 177 analytics, export, AI snapshot and AI assistant tests that call this function pass.
- **Live (preview, 122 members, 20,002 tasks, read-only):** the old and new implementations give identical results; 601 ms → 28 ms for the function. Endpoint p50 472 → 36 ms, p95 529 → 56 ms. The preview has no completions in the period, so the completion fields rely on the unit parity test.
- **Full backend suite:** 1860 passed, 1 skipped.
- **Status: FIXED AND VERIFIED** (locally). Readiness score updated to 96/100 in FINAL-REPORT.md (performance 5.5 of 6).
