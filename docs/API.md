# FlowDesk API Conventions

This is the human-readable companion to the contract in
[`backend/openapi.yaml`](../backend/openapi.yaml), served live at
`GET /api/v1/openapi.json` (interactive docs at `GET /api/v1/docs`).
Both are served outside production only, unless `ENABLE_API_DOCS=true`.
Update **both** whenever an endpoint is added or changed — mandatory rule
#6 in the specification (Section 32).

## Versioning

All endpoints are path-versioned under `/api/v1`. Non-breaking additions
(new optional fields, new endpoints) stay on `v1`. A breaking change
(removing/renaming a field, changing a status code's meaning) gets a new
`/api/v2` prefix rather than silently changing `v1`'s behavior — see
Section 32 mandatory rule #9 ("preserve backward compatibility when
modifying existing endpoints").

## Response envelope

Every response uses one of two shapes, established in FD-002.

**Success:**

```json
{
  "success": true,
  "message": "Task created successfully",
  "data": { "id": "uuid", "title": "Prepare monthly report" }
}
```

**Error** (hybrid shape, chosen in FD-002 to reconcile the spec's two
conflicting examples — see `app/errors.py`):

```json
{
  "success": false,
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "Validation failed",
    "details": { "due_date": "Due date cannot be earlier than start date" }
  }
}
```

Route/service code raises `app.errors.APIError(message, status_code, code, details)`
for expected, user-facing failures. Unhandled exceptions and standard
HTTP errors (404, 405, etc.) are converted to this same shape
automatically by the central error handlers — never build an error
response by hand.

**Size limits** (`app/limits.py`):
- A request body over **1 MB** gets `413 PAYLOAD_TOO_LARGE`, in this
  same shape, before any validation runs. The logo upload has its own,
  larger limit; see its section.
- Every free-text field (task and request descriptions, comments,
  resolution notes, customer address and notes, department
  descriptions, invoice and payment notes, organization address) takes
  at most **10,000 characters**; longer is `422 VALIDATION_ERROR` naming
  the field. Rows stored before this limit aren't changed, but must be
  shortened before they can be saved again.

## Pagination

Established in FD-007, ahead of any list endpoint that would need it,
so every one is consistent from the start. `GET /organizations` and
`GET /organizations/{organization_id}/invitations` (FD-013/FD-014/FD-016)
predate it being applied retroactively - small, inherently bounded
lists (the caller's own orgs; one org's invitations) where
NFR-010 ("large collections are paginated") doesn't really bite -
and `GET .../departments` (FD-021) is the same way. **First actually
implemented by `GET /organizations/{organization_id}/employees`
(FD-022, below)**, the first list that can realistically grow past a
page.

List endpoints that implement it accept `page` (default `1`) and
`per_page` (default `20`, max `100`) query params, plus endpoint-specific
`search` and filter params. The response adds a `meta` object alongside
`data`:

```json
{
  "success": true,
  "message": "Employees retrieved",
  "data": [ { "membership_id": "uuid", "name": "..." } ],
  "meta": { "page": 1, "per_page": 20, "total": 134, "total_pages": 7 }
}
```

## Status codes

| Code | Meaning |
|---|---|
| 200 | Read/update success |
| 201 | Created |
| 204 | Success, no body |
| 400 | Malformed input |
| 401 | Unauthenticated |
| 403 | Authenticated but unauthorized |
| 404 | Missing or inaccessible (including cross-tenant records — never 403, to avoid confirming existence) |
| 405 | Method not allowed |
| 409 | Conflict |
| 422 | Semantic validation failure |
| 500 | Unexpected server error (never leaks internals — NFR-007) |

## Authentication

Server-side (Redis-backed) sessions, decided in FD-010 per Section 35
open decision #3 — see `docs/DATABASE.md`-adjacent reasoning in
`backend/app/auth/service.py`'s docstrings for the full rationale. Short
version:

- `POST /auth/login` verifies credentials and returns a session cookie
  (`HttpOnly`; `Secure`/`SameSite` configurable via env, see
  `backend/README.md`) plus a `csrf_token` in the response body.
- Authenticated, state-changing requests must send that token back as
  an `X-CSRF-Token` header. `GET` requests don't need it (nothing to
  protect — CSRF only matters for requests that change state).
- `POST /auth/logout` requires both the session cookie and a valid
  `X-CSRF-Token`, and destroys the session server-side immediately (not
  just a client-side cookie deletion — a copied/stolen session cookie
  stops working the instant logout is called, which is the whole point
  of choosing server-side over client-side sessions).
- `GET /auth/csrf-token` returns the session's CSRF token again, so a
  browser tab without the login response's copy (opened after login, or
  after a browser restart) can still log out. Only the frontend origin
  may read it (CORS).
- Login/register themselves are **not** CSRF-protected — no session
  exists yet at that point to protect.
- On login, the session ID is rotated (not just its contents) to prevent
  session fixation; found and fixed during FD-010's own review, see the
  docstring on `create_session()`.
- On every authenticated request, the account's `status` is re-checked,
  not just at login — a session created while active stops working
  immediately once the account is suspended, not only on the next login
  attempt.
- `POST /auth/login` and `POST /auth/register` are rate-limited per IP
  (FD-064, Section 13's security checklist) — 10/minute and 5/hour
  respectively — returning `429 TOO_MANY_REQUESTS` once exceeded
  (`POST /auth/verify-email` and `POST /auth/reset-password`: 10/minute
  and 50/hour; the two `…/lookup` routes: 30/minute and 200/hour;
  `POST /auth/resend-verification`: 3/hour;
  `POST /auth/request-password-reset`: 5/hour). IPv6 clients are counted
  per /64 network. Behind a reverse proxy, set `TRUSTED_PROXY_HOPS` to
  the number of proxies in front of the app (1 on Render, 2 with
  Cloudflare in front) so "per IP" means the visitor's address, not the
  proxy's. With Cloudflare in front, `TRUSTED_PROXY_SECRET` is required
  in production: Cloudflare adds it as a header to every request, and
  the backend refuses any request without it (`403
  ORIGIN_NOT_ALLOWED`, health check excepted), so nobody can call the
  origin directly and choose their own client IP (`backend/app/proxy.py`).
  `TRUSTED_PROXY_HOPS` must equal the number of proxies that each append
  to `X-Forwarded-For`: 2 for Cloudflare → Render; 1 is valid only when
  Cloudflare connects straight to the app. Too high would trust an entry
  the client wrote; too low only makes visitors look like the proxy.
- **Bot check (Section 35 open decision #3/#13).** Cloudflare Turnstile
  is required in production (the app refuses to start without
  `TURNSTILE_SECRET`/`TURNSTILE_HOSTNAMES`); optional in development and
  tests. Sign-up, login, resend-verification and request-password-reset
  carry a `turnstile_token` solved for the `signup`, `login`,
  `resend-verification` and `password-reset` actions; a failed check is
  `403 BOT_CHECK_FAILED`. Create this base widget as Invisible /
  Non-interactive in Cloudflare.
- **Login challenge.** After `LOGIN_CHALLENGE_THRESHOLD` (5) failed
  logins for one email within `LOGIN_CHALLENGE_WINDOW_SECONDS` (15
  minutes) — counted per normalised email across all IPs, for known and
  unknown emails alike — every login for that email needs a token from a
  separate challenge widget (below). In addition, a **backoff per (email,
  client network)** (IPv4 address or IPv6 /64): once one network has 5
  failures for the email, its next attempts must wait
  `LOGIN_BACKOFF_BASE_SECONDS` (1) × 2^(its failures − threshold) after
  its own previous failure, never more than `LOGIN_BACKOFF_MAX_SECONDS`
  (30), or get `429 LOGIN_TOO_SOON` with a `Retry-After` header (and
  `details.retry_after`); a too-early attempt isn't counted and its
  password isn't checked. Failures from other networks never delay a
  network, so nobody on another network can keep the owner waiting;
  guessing spread over many networks is slowed by the per-email challenge
  instead. Residual: people behind one shared address (NAT, carrier-grade
  NAT, office or café Wi-Fi) are one network, so someone there can delay
  the owner by up to 30 seconds per attempt; the owner can switch network
  (e.g. mobile data) to avoid it.

  The challenge widget (action `login-challenge`) is created as
  **Managed** in Cloudflare so it can make the visitor interact — it
  costs more than the invisible base check. Its tokens are redeemed only
  with `TURNSTILE_CHALLENGE_SECRET` (required in production, and
  different from `TURNSTILE_SECRET`; frontend
  `VITE_TURNSTILE_CHALLENGE_SITE_KEY`). Without one the login gets `403
  LOGIN_CHALLENGE_REQUIRED` before the password is checked, and the
  frontend shows the challenge widget.

  The window restarts with each failure and a successful login doesn't
  reset it. Never a lockout: the right password plus a solved challenge
  always signs in (a network that itself failed repeatedly waits at most
  30 seconds). Active whenever Turnstile is configured.
- **Deploying the password-fingerprint check signs everyone out once.**
  Every session stores a fingerprint of the account's password hash
  (`pw_fp`), checked on every authenticated request. Sessions created by a
  build without that check carry none, so the first deployment that adds
  it answers their next request with `401 UNAUTHENTICATED` and every user
  logs in again. (Later releases that keep the same fingerprint don't sign
  anyone out; a release that changes how the fingerprint is computed
  would, again.)
- Changing the password (`POST /auth/change-password`) signs out every
  other session for that account; the session that made the change
  stays signed in. Any other session's next request gets
  `401 UNAUTHENTICATED`. Each session may submit at most
  `CHANGE_PASSWORD_MAX_WRONG_PER_SESSION` (5) wrong current passwords:
  the last one allowed ends that session for good (`401
  SESSION_ENDED`; the account's email is told). The count and the
  "ended" marker live in Redis, outside the session data. The marker is
  checked before every request (health check included), which empties a
  copy that a slower concurrent request wrote back, and it outlives both
  the session data and the count. It is per session, never per account —
  the owner can always log in fresh and change the password.
- **Password reset.** `POST /auth/request-password-reset {"email"}`
  always answers `202`; the address gets a reset link
  (`<FRONTEND_ORIGIN>/reset-password#token=…`, single use, valid
  `PASSWORD_RESET_TOKEN_MINUTES`, 60) if it has an account, or a fixed
  "no account with this address" note otherwise. While a link is valid,
  asking again re-sends the same link. `POST /auth/reset-password
  {"token", "new_password"}` sets the password (`200 {"data":
  {"email"}}`; `400 INVALID_RESET_LINK`), marks the address verified,
  emails a notice, and ends **every** session of the account (each
  session's password fingerprint stops matching, checked on every
  authenticated request).
- The metered AI endpoints (`POST .../ai-assistant/ask` and
  `POST .../ai-reports/generate`) are rate-limited per account —
  20/hour and 100/day, and 10/hour and 30/day by default
  (`AI_ASK_RATE_LIMIT`, `AI_REPORT_RATE_LIMIT`) — returning
  `429 TOO_MANY_REQUESTS` once exceeded. Only callers who pass the
  permission check are counted. Both answer `202` with an AI job that
  runs on the Celery worker (poll `GET .../ai-jobs/{job_id}`), and are
  also subject to the AI budgets, in-flight limits and deadline
  described under "AI limits" in the AI Reporting Service section
  (`429 AI_REQUEST_IN_PROGRESS`, `429 AI_BUDGET_EXHAUSTED`,
  `503 AI_LIMITS_UNAVAILABLE`).
- `POST /organizations/{organization_id}/invitations` is rate-limited
  per inviter, per organization and per organization+recipient (see
  Invitations below); `POST /organizations` is capped at 5
  organizations created per user (`403 ORGANIZATION_LIMIT_REACHED`).
- Every API response carries `X-Content-Type-Options: nosniff`,
  `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`,
  `Content-Security-Policy: default-src 'none'; frame-ancestors 'none'`
  and `Cache-Control: no-store` (plus HSTS over HTTPS).

**Email verification (Section 35 open decision #2: required before
use) — email-first.** `POST /auth/register {"email"}` takes only the
address (sending `name` or `password` is `422`; they are accepted only by
the test suite, which runs with verification off) and always answers
`202 {"message": "Check your email to finish creating your account.",
"data": null}` — the same for new and already-registered addresses, so it
never reveals which emails have accounts. A new address is emailed a
single-use link (`<FRONTEND_ORIGIN>/verify-email#token=…`, valid
`EMAIL_VERIFICATION_TOKEN_HOURS`, 24); an address that already has an
account gets a fixed "you already have an account" notice instead.
`POST /auth/verify-email {"token", "name", "password"}` — the name and
password are chosen now, by whoever opened the link — creates the
account (`200 {"data": {"email"}}`); an unknown, used or expired link,
or an address that already has an account, is `400
INVALID_VERIFICATION_LINK`. `POST /auth/resend-verification {"email"}`
is the same as signing up again and always answers `202`.

**The link pages show which address the link is for.** Before showing
any form, `/verify-email` calls `POST /auth/verify-email/lookup
{"token"}` and `/reset-password` calls `POST /auth/reset-password/lookup
{"token"}`. Each answers `200 {"data": {"email"}}` with the full address
for a link that would still work, and otherwise exactly the error the
confirm/reset call would give (`400 INVALID_VERIFICATION_LINK` /
`400 INVALID_RESET_LINK`, the same body for unknown, used and expired
tokens). Both are read-only. The page shows "You're creating a FlowDesk
account for <address>" (or "…a new password for the FlowDesk account
<address>") and "Not your address? Don't continue." This stops a link to
the sender's own address being forwarded as an "invitation": the
recipient would otherwise set a password on an account its real inbox
owner can take back with a password reset. The address is looked up on
the server by the token rather than carried in the link, because whoever
forwards a link could edit a display value inside it. The full address is
shown because whoever holds a valid link already holds that inbox's mail.

There is one pending sign-up per address. While its link is valid, every
further sign-up or resend for that address — by anyone — re-sends the
**same** link rather than minting a new one (the token is derived from a
stored random seed with `SECRET_KEY`; only its SHA-256 is stored for
lookup). Emails contain fixed wording only, never text a requester typed.
Sign-up and resend together send at most
`VERIFICATION_EMAILS_PER_ADDRESS_PER_IP_PER_HOUR` (3) emails to one
address per hour from one client network (IPv4 address or IPv6 /64), and
`VERIFICATION_EMAILS_PER_ADDRESS_PER_HOUR` (10) from everyone together;
over a cap nothing is sent and the response is unchanged. Password-reset
emails are counted separately.

Reclaim policy: nothing is reserved until the link is confirmed, and
every link that reaches an inbox is one the inbox's owner can use — the
password is chosen when confirming. So someone who asks for a sign-up
with another person's address can neither take it over nor block its
owner: however often they ask, the owner's inbox holds the same valid
link, and confirming is not capped per address. Unconfirmed sign-ups
(`pending_registrations`, see `docs/DATABASE.md`) expire 24 hours after
the link was first issued; re-sending repeats the same link with its
original expiry, and every email states the link's actual remaining
validity (the same goes for password-reset links, 60 minutes).
Accounts that existed before verification was introduced are treated as
verified; if someone created one of those with another person's address,
the address's owner reclaims it with **password reset**: the link goes
only to the inbox, and resetting signs out every session of the account.
Inviting an existing account still requires that account to log in with
the invited email, so only confirmed addresses can accept invitations.

**Registration (FD-009) does not start a session.** Neither sign-up nor
confirmation logs the user in; the caller must then call login
separately. This is a deliberate reading of the backlog's
dependency map over FR-001's prose — FR-001 describes registration as
atomically creating a business workspace too, but FD-013 (organization
creation) depends on FD-010 (login), meaning organization creation is
intentionally a separate, authenticated step, not part of registration
itself. Revisit if that scoping turns out to be wrong.

## Authorization (RBAC)

Centralized in `backend/app/authz/` (FD-015) - never a scattered
role-name check in a route handler (spec Section 7.3). Three pieces:

- **`app/authz/permissions.py`** - `Permission` (one entry per
  capability in spec Section 7.2) and `PermissionScope`
  (`full` / `limited` / `own` / `assigned` / `none`), joined by
  `ROLE_PERMISSIONS: dict[MembershipRole, dict[Permission, PermissionScope]]`
  - a fully resolved matrix with **every** cell explicit, no implicit
  defaults.
- **`app/authz/service.py`** - object-level checks: `get_active_membership_or_404(user, organization_id)`
  (the one place that answers "is this user currently an active member
  of this org?"), `check_scope_allows(scope, ...)` (does a granted
  scope cover one specific record), `can_assign_role(...)` (the
  role-change guard below).
- **`app/authz/decorators.py`** - `require_permission(permission)`,
  applied to a view *inside* (i.e. below) `@login_required`. It reads
  `organization_id` from the view's own URL path parameter only -
  never from the request body or query string, so an org can't be
  switched by forging a field - resolves it to an active membership via
  `get_active_membership_or_404`, and rejects with `403 FORBIDDEN` if
  the role's scope for that permission is `none`. On success it sets
  `g.current_membership` and `g.permission_scope` for the view/service
  to use (e.g. filtering a list query by `assignee_id` when the scope
  is `assigned`).

**A missing membership, a membership in a different organization, and
an inactive/suspended membership are all indistinguishable `404`s** -
never `403` - consistent with the "never confirm existence" rule in the
status-code table above. Only once an *active* membership is confirmed
does a role's lack of permission become a `403`.

**Permission baseline matrix** (spec Section 7.2, with every "Limited" /
"As granted" / "If assigned" / "Own-limited" / "Relevant subset" cell
resolved per Section 35 open decision #9 - resolved now, ahead of the
features that will consume most of them, at the user's explicit
direction):

| Capability | Owner | Manager | Employee | Accountant | Customer Support |
|---|---|---|---|---|---|
| Organization settings | Full | Limited¹ | None | None | None |
| Invite/manage memberships | Full | Limited² | None | None | None |
| View employee directory | Full | Full | Limited³ | Limited³ | Limited³ |
| Manage employee profile/status¹¹ | Full | Limited¹¹ | None | None | None |
| Manage departments | Full | Full | None | None | None |
| Create/assign tasks | Full | Full | None⁴ | None | None |
| View/update own assigned task | Full | Full | Assigned | Assigned | Assigned |
| Manage customers | Full | Full | None⁵ | Full | Full |
| Manage customer requests | Full | Full | Assigned | None | Full |
| Manage invoices/payments | Full | None | None | Full | None |
| View financial reports | Full | None | None | Full | None |
| View operational analytics | Full | Full | Own⁶ | Limited⁷ | Limited⁸ |
| View activity history | Full | Full | Own⁹ | Limited¹⁰ | Limited¹⁰ |

1. Manager may edit (upload/remove) the logo and `email`/`phone`/`address`/`date_format` but
   never `name`/`slug`/`currency`/`timezone`, and can never delete the
   org or transfer ownership - those are identity/financial-impacting
   fields reserved for the Owner.
2. Manager may invite members and assign/change roles only among
   Employee/CustomerSupport, and only for a target whose *current* role
   is also one of those two - can never touch an Owner, another Manager
   or an Accountant, and can never promote anyone to Owner, Manager or
   Accountant. See `can_assign_role()`. Accountant is Owner-only since
   2026-12-25 (spec Section 35 #9): it carries full financial access.
   The current-role check also makes removing/restoring an Accountant's
   access Owner-only.
3. Name, role, and status of other active members only - never another
   member's email/phone/other contact details (reserved for
   Owner/Manager).
4. Resolves Section 35 open decision #8: employees may not create or
   assign tasks in V1, only act on tasks already assigned to them.
5. Resolved toward the stricter reading of the matrix's "Limited/No" -
   least privilege, no stated business need; Accountant/CustomerSupport
   already cover the customer-facing and financial roles.
6. Personal productivity analytics only (e.g. "my tasks this week"),
   never an org-wide dashboard.
7. The financial analytics subset (revenue, invoices, payments trends).
   Finance analytics (`/analytics/finance` and its export, and the
   money fields of `/analytics/overview`) additionally require
   **View financial reports**, so only Owner and Accountant see them
   (spec Section 35 #9). A Manager keeps every other analytics
   category and AI Reports.
8. The customer/request analytics subset (volume, resolution time).
9. Activity entries about the employee's own actions/records only.
10. Accountant: activity tied to invoices/payments/financial records.
    CustomerSupport: activity tied to customers/requests.
11. FD-023 addition, not one of the original 12 Section 7.2 rows -
    resolved with the user at FD-023 time (`Permission.EMPLOYEE_MANAGE`).
    Editing job_title/department_id/manager_membership_id/status is an
    action over a *person*, not operational data like a department
    record, so it reuses `MEMBERSHIP_MANAGE`'s existing Manager reach
    restriction rather than `DEPARTMENT_MANAGE`'s unrestricted
    full/full/none/none/none shape: a Manager may only edit a target
    whose role is Employee/Accountant/CustomerSupport, never an Owner's
    or another Manager's profile - including their own, since Manager
    is never in that target set. See `can_manage_employee_profile()`.
    Changing an Accountant's employment `status` is Owner-only (see
    `can_change_employee_status()`).
    Owner's `full` scope has no such restriction, including self-edit -
    unlike a role change, editing these fields grants no extra system
    access, so there's no self-escalation risk to guard against.

**No one may ever change their own role**, regardless of scope -
resolves spec Section 13's mandatory scenario ("Employee tries to
change their own role -> `403`"), generalized to every role (an Owner
can't self-demote out of their own org either). Enforced by
`can_assign_role()`, not yet wired to an endpoint (no membership-role-change
endpoint is assigned to any task yet).

**First consumed by a real endpoint in FD-016** (invitations, below),
then FD-021 (departments, below) - organization creation/listing
(FD-013/FD-014) predate RBAC and aren't org-scoped by nature (creating
a brand-new org, or listing the caller's own memberships).
`DEPARTMENT_MANAGE` only ever grants `full` or `none` (no
`limited`/`own`/`assigned` cell to implement), so FD-021 needed no
scope-based field/query filtering of its own. **`EMPLOYEE_DIRECTORY_VIEW`
(FD-022, below) is the first permission to actually implement a
`limited` cell** - footnote 3's "name, role, and status... only" is
taken literally: the `limited` response has exactly those four keys
(`membership_id`/`name`/`role`/`status`), nothing else, not even a
`null`-valued placeholder for the fields a `full`-scope caller gets.
**`EMPLOYEE_MANAGE` (FD-023, below) is the first permission whose
`limited` cell needs an object-level reach check beyond the scope
itself** - `can_manage_employee_profile()` (`app/authz/service.py`),
mirroring the reach check `can_assign_role()` already established for
`MEMBERSHIP_MANAGE`. **`TASK_VIEW_UPDATE` (FD-026, below) is the first
permission whose `assigned` scope is translated into a list-query row
filter**, not a field-visibility filter like `EMPLOYEE_DIRECTORY_VIEW`'s
`limited` cell - every caller who can see a task sees every one of its
fields, the scope only decides *which* tasks are visible at all
(`app/tasks/service.py`'s `list_tasks`/`get_task`). Later tasks nesting
routes under `/organizations/<organization_id>/...` - FD-035
(customers), FD-042 (invoices), FD-047/FD-048 (activity logs/
notifications) - still need their own scope-based filtering; the
matrix above is the contract, not the implementation, for the
resources that don't exist yet.

## Invitations (FD-016)

Centralized in `backend/app/invitations/`, gated by
`require_permission(Permission.MEMBERSHIP_MANAGE)` from the
Authorization section above. Resolves Section 35 open decision #4
(delivery provider/templates): real SMTP email delivery, chosen over a
vendor-specific SDK so development and production share the exact same
code path (`backend/app/email/client.py`) - only `SMTP_*` env vars
differ. **Not reachable from a real mail server in this dev
environment** (same documented gap as Docker/Redis) - `SMTP_HOST` is
unset here, so sends are logged instead; `ProductionConfig` refuses to
start without it.

**The raw invitation token is never returned in an API response** -
only emailed. Once real delivery exists, the inviter (who is already
authorized to send the invite) gaining the raw token too would widen
the token's exposure (logs, browser history, XSS) beyond the one
channel - the invitee's inbox - that's supposed to be the only way to
obtain it. If delivery fails, the admin's recourse is to cancel and
re-invite (no separate "resend" endpoint exists - out of this task's
scope).

- `POST /organizations/{organization_id}/invitations` - create and
  email an invitation. Requires `MEMBERSHIP_MANAGE` (Owner: any role;
  Manager: only Employee/CustomerSupport). `422` on an
  unknown role or extra fields; `409 ALREADY_A_MEMBER` if the email
  already has an active membership in this org; `409
  INVITATION_ALREADY_PENDING` if an unexpired, unaccepted,
  uncancelled invitation already exists for that email (a narrow,
  documented check-then-insert race - see `docs/DATABASE.md`). Response
  includes `"email_delivery": "sent" | "failed"` - a failed send never
  rolls back the invitation row (Section 14's "a failed [external] call
  must never corrupt business data," applied to email instead of the AI
  provider it was written for).
  **Rate limits** (security finding F3), `429 TOO_MANY_REQUESTS` once
  reached; only invitations actually created (`201`) are counted, and
  only for callers who passed the permission check:
  - per inviting account, across all its organizations: 20/hour and
    50/day (`INVITATION_RATE_LIMIT_PER_INVITER`);
  - per organization, all its members together: 30/hour and 100/day
    (`INVITATION_RATE_LIMIT_PER_ORGANIZATION`);
  - per organization and recipient address: 3/day
    (`INVITATION_RATE_LIMIT_PER_RECIPIENT`), which stops a
    cancel-and-re-invite loop against one inbox. Spellings that reach
    the same mailbox share one bucket: case, a `+tag` suffix (any
    domain), and for `gmail.com`/`googlemail.com` the dots in the local
    part and the alias domain.
  Every limit is keyed on the inviting side, so nobody outside an
  organization can use up its quota or stop a recipient from receiving
  another organization's invitations.
  **Email content**: the organization name, chosen by whoever created
  the organization, never appears in the Subject ("You're invited to
  join an organization on FlowDesk"). The body shows it quoted, labelled
  as chosen by the organization, and shortened and defanged: URLs and
  `www.` text removed, dots between words removed (no domain-like
  text), control/format characters and most punctuation replaced,
  no phone numbers, at most 60 characters. Phone numbers: any Unicode
  number (Arabic-Indic, circled, ... digits) counts as a digit, and so
  does every letter of a word made only of digits and digit lookalikes
  (O/О/Ο, l/I/І/ӏ, З/Ʒ, Ƽ, Б, ...); a name with more than 3 such
  characters loses all its numbers and those words ("Call 5O5-l2З4"
  becomes "Call"), while ordinary words that just contain an o or an l
  are kept. The name is kept, rather than left out, because FlowDesk has
  no invitation preview page and no list of a logged-in user's pending
  invitations: accepting creates the membership at once, so the name is
  the only way a recipient can tell who is inviting them first.
- `GET /organizations/{organization_id}/invitations` - list every
  invitation for the org (any status - history isn't hidden, same
  convention as membership listing). Requires `MEMBERSHIP_MANAGE`.
- `DELETE /organizations/{organization_id}/invitations/{invitation_id}`
  - cancel a pending invitation. `404` if it doesn't exist or belongs to
  a different organization (object-level check, never distinguishable
  from "doesn't exist"); `403` if the caller's `MEMBERSHIP_MANAGE` scope
  doesn't reach the invitation's role (a Manager can't cancel an
  Owner/Manager/Accountant-role invite, same restriction as creating one); `409
  INVITATION_NOT_PENDING` if it's already accepted/cancelled/expired.
- `POST /invitations/accept` - accept an invitation by its raw token.
  **Not** nested under `/organizations/{organization_id}/...` and
  **not** gated by `require_permission` - the invitee isn't an org
  member yet, so there's nothing for that gate to check; only
  `login_required` + `csrf_protect` apply. The invitee must already
  have an account (register, then log in, same as any other authenticated
  action) with the exact email the invitation targeted:
  - `404 INVITATION_NOT_FOUND` - token doesn't match any invitation.
  - `409 INVITATION_CANCELLED` / `409 INVITATION_ALREADY_ACCEPTED` / `409
    INVITATION_EXPIRED` - token is real but no longer usable. Unlike
    membership lookups, these are intentionally specific (not a generic
    404) - correctly presenting the one true random 256-bit token
    already proves legitimate possession of it, so there's no
    enumeration risk in saying *why* it didn't work.
  - `403 INVITATION_EMAIL_MISMATCH` - authenticated as the wrong person.
  - `409 ALREADY_A_MEMBER` - caller is already an active member of that
    org.
  - `409 INVITATION_NO_LONGER_VALID` - the invitation is for a role only
    an Owner may grant (Owner, Manager, Accountant) and whoever sent it
    no longer holds an active membership that may grant it. This catches
    Accountant invitations a Manager sent before Accountant became
    Owner-only, and invitations from an Owner since demoted or removed.
    Employee/Customer Support invitations aren't re-checked.
- `GET /invitations/mine` - the signed-in person's own pending,
  unexpired invitations (matched on their account's email), leaving out
  organizations they're already an active member of. Each entry has the
  invitation `id`, `organization` (`id`, `name` only), `role`,
  `expires_at` and `created_at` - no token, inviter or other organization
  details. The home screen lists these so an invited person can join
  without the emailed link (the frontend's `/invitations/accept?token=`
  page handles the link itself). Matching on the email is safe because
  every account's address is verified: email verification is required
  and production refuses to start without it.
- `POST /invitations/{invitation_id}/accept` - accept one of those by id
  (`login_required` + `csrf_protect`). An invitation sent to any other
  address is `404 INVITATION_NOT_FOUND`, the same as one that doesn't
  exist, so ids reveal nothing about other people's invitations. Every
  other check and error is the same as `POST /invitations/accept`.
  - On success: creates the `Membership` (role = the invited role,
    status = active) and marks the invitation accepted, atomically.

## Departments (FD-021)

Centralized in `backend/app/departments/`, all four endpoints gated by
`require_permission(Permission.DEPARTMENT_MANAGE)` from the
Authorization section above (`full` for Owner/Manager, `none` for
everyone else - already finalized by FD-015, nothing added to the
matrix here). No list-specific permission exists: an Employee/
Accountant/CustomerSupport gets `403` on `GET` too, not just the
write endpoints - departments only has one capability row in spec
Section 7.2 ("Manage departments"), not a separate "view" one.

**`DELETE` is a soft deactivate, never a real row delete** - this
task's own wording ("safe-deletion policy") and spec Section 10.3 rule
#5 (never destroy history without a retention policy). It sets
`status` to `inactive`; the row, and every historical
`EmployeeProfile.department_id` reference to it, survive untouched.
`PATCH` can set `status` back to `active` (reactivation) - there's no
separate "reactivate" endpoint, since the four HTTP verbs the spec's
endpoint table lists already cover it as an ordinary field update.

**`manager_membership_id` is validated against the caller's own
organization in the service layer** - `Department.manager_membership_id`
(FD-019, `docs/DATABASE.md`) explicitly deferred this check here, since
the model alone can't DB-enforce it without a `SET NULL` FK conflicting
with `organization_id` staying required. Must resolve to a real,
*active* `Membership` with that exact `organization_id` - a missing,
cross-organization, or inactive one is rejected the same way
(`422 INVALID_MANAGER_MEMBERSHIP`), so a caller can't distinguish "no
such membership" from "that membership belongs to someone else's org."

- `POST /organizations/{organization_id}/departments` - create. Body:
  `{"name": "...", "description"?: "...", "manager_membership_id"?: "uuid"}`.
  `name` is required and trimmed (a whitespace-only name is a `422`,
  not silently accepted); `status` isn't accepted here - a new
  department always starts `active`. `409 DEPARTMENT_NAME_TAKEN` if
  an active department in the org already has the same name, compared
  case-insensitively after trimming (F-16). Inactive departments don't
  count, so a retired name can be reused.
- `GET /organizations/{organization_id}/departments` - list every
  department for the org, any status (deactivation never hides
  history, same convention as membership/invitation listing), sorted
  by name.
- `PATCH /organizations/{organization_id}/departments/{department_id}`
  - partial update. Only fields actually present in the request body
  are changed (`model_dump(exclude_unset=True)`, never a plain
  `model_dump()`) - `description` and `manager_membership_id` accept an
  explicit `null` to clear them, but `name` and `status` don't (neither
  is a "clearable" concept) and return `422` if sent as `null`. `404`
  if the department doesn't exist or belongs to a different
  organization - indistinguishable from "doesn't exist", same
  object-level-check convention as invitations. `409
  DEPARTMENT_NAME_TAKEN` when a rename, or reactivating with
  `status: "active"`, would give two active departments the same name;
  the check runs before anything changes, so a refused request leaves
  the department as it was.
- `DELETE /organizations/{organization_id}/departments/{department_id}`
  - deactivate (see above). Idempotent - deactivating an
  already-inactive department is a `200` no-op, not an error. Same
  `404` behavior as `PATCH` for a missing/cross-tenant department.

## Employee directory (FD-022)

`GET /organizations/{organization_id}/employees` - gated by
`EMPLOYEE_DIRECTORY_VIEW` (Authorization section above), which never
grants `none` - every active member can see *some* version of the
directory, never a flat `403`. Read-only; the single-record view and
edit endpoints are documented below (FD-023).

**Membership-centric, not profile-centric.** Lists every row with an
*active* `Membership` in the org (deactivated/suspended memberships are
excluded entirely, not just hidden - they aren't "on the team" the way
a deactivated-but-still-a-member `EmployeeProfile` is), left-joining
`EmployeeProfile` for `job_title`/`department`/`manager`/employment
`status` - which may not exist yet for a given membership (nothing in
the codebase auto-creates one; that's a future task). Those fields are
`null` rather than a fabricated default, including `status`, which
means `status` is *not* the same thing as `Membership.status` here -
see `docs/DATABASE.md`'s `employee_profiles` section for why those are
two intentionally independent concepts.

**Field set depends on the caller's `EMPLOYEE_DIRECTORY_VIEW` scope**
(see the Authorization section's footnote 3 - taken literally):

| Field | `full` (Owner/Manager) | `limited` (Employee/Accountant/CustomerSupport) |
|---|---|---|
| `membership_id`, `name`, `role`, `status` | yes | yes - **and nothing else** |
| `email`, `job_title`, `joined_at` | yes | not present in the response at all |
| `department` (`{id, name}` or `null`) | yes | not present |
| `manager` (`{membership_id, name}` or `null`) | yes | not present |

**`search` matches the member's name only - never email, for any
scope.** Even for a `full`-scope caller, matching email would let
`?search=someone@example.com` returning a result confirm that address
exists in the org - an oracle the `limited` response body itself was
specifically built to prevent, so the search behavior stays uniform
regardless of who's asking rather than depending on it.

**A cross-organization `manager_membership_id` or `department_id` can
never leak a name**, even though nothing write-side validates either
field yet (no employee-profile write endpoint exists - a future task's
job): before resolving a manager's name or a department's name for
display, each lookup is re-filtered by `organization_id` rather than
trusting the ORM relationship traversal directly, so a reference that
somehow pointed outside this org just renders as `manager: null` /
`department: null` instead of showing someone else's employee or
department.

**Filters** (`department_id`, `role`, `status` - all optional, exact
match) apply regardless of scope - filtering by e.g. department doesn't
expose anything a `limited`-scope caller couldn't already reasonably
know, even though `department` isn't a field in their response.
**Pagination** uses the contract from the Pagination section above -
this is the endpoint that actually implements it. `422` on an unknown
query param, an out-of-range `page`/`per_page`, or a malformed
`department_id`.

## Employee profile & status management (FD-023)

`GET` and `PATCH /organizations/{organization_id}/employees/{membership_id}`
- `membership_id` names the *target employee's* `Membership`, not the
caller's own. Both verbs resolve the target the same way
(`get_target_membership_or_404`): a missing, cross-organization, or
inactive (status != `active`) membership is a `404`, indistinguishable
from any other reason the row can't be reached.

**`GET` - gated by `EMPLOYEE_DIRECTORY_VIEW`, same as the list
endpoint** (never `none`). Returns the directory's `full` field shape
if the caller has `full` scope **or is viewing their own profile**,
otherwise the `limited` shape - a self-view exception, since it's the
caller's own data and grants no new access to anyone else's. Reuses
the list endpoint's own cross-org-safe manager/department name
resolution (`_resolve_manager_names`/`_resolve_departments`) rather
than a separate serialization path, so this can't independently regress
the leak FD-022's review caught.

**`PATCH` - gated by a new `EMPLOYEE_MANAGE` permission** (see the
Authorization section's footnote 11): `full` for Owner, `limited` for
Manager (restricted to Employee/Accountant/CustomerSupport targets, and
never changing an Accountant's `status`,
checked by the object-level `can_manage_employee_profile()` *after*
the target membership is fetched - the permission decorator alone only
confirms the caller's role has *some* reach, never that it reaches
this specific target), `none` for everyone else - an Employee can't
edit their own profile through this endpoint, only view it.

Body (all optional - partial update): `{"job_title"?: "...", "department_id"?:
"uuid", "manager_membership_id"?: "uuid", "status"?: "active"|"inactive"|"suspended"}`.
`job_title`/`department_id`/`manager_membership_id` accept an explicit
`null` to clear them; `status` doesn't (`422` if sent as `null`).
**Upserts** - nothing else in the codebase creates an `EmployeeProfile`
row yet (FD-022's own note), so the first `PATCH` for a membership
creates one; a later `PATCH` on the same membership updates it.
`department_id` must reference an *active* department in this
organization (`422 INVALID_DEPARTMENT` otherwise - missing, cross-org,
and inactive are all rejected the same way, never distinguishable from
each other); `manager_membership_id` must reference an *active*
membership in this organization and can't equal the target's own
`membership_id` (`422 INVALID_MANAGER_MEMBERSHIP` otherwise, covering
missing/cross-org/inactive/self-as-own-manager identically).

## Tasks (FD-026 through FD-031, FD-033)

Centralized in `backend/app/tasks/`. Creation, retrieval, assignment/
reassignment, the status workflow, general editing, comments, and
history retrieval - the full Task & Workflow Management module (spec
Section 8 Module 3) is now built. Assignment (FD-027) was the first
action to actually record a `TaskHistory` row - creation (FD-026)
deliberately doesn't; status changes (FD-028) were the second, editing
(FD-029) the third. Comments (FD-030) don't write to `TaskHistory` at
all - a comment *is* its own record (`TaskComment`), not a change to
the task's own fields. **There is no endpoint that creates a
`TaskHistory` row directly** - FD-031 (below) is read-only by design;
every row it returns was written as a side effect of FD-027/FD-028/
FD-029's own actions.

**`is_overdue` (FD-033, FR-016)** - a computed, read-only field present
on every `Task` response (creation, list, single-task, edit, assign,
status-change), not a stored column: `true` when `due_date` has passed
**in the organization's own timezone** (`Organization.timezone`, an
IANA zone name defaulting to `"UTC"` - FD-013) and `status` is neither
`completed` nor `cancelled`; `false` in every other case, including no
`due_date` at all. "Passed" is inclusive of the due date itself - a
task due *today* isn't overdue until tomorrow, in the organization's
own local calendar. An unrecognized `timezone` value falls back to UTC
rather than erroring the request. Computed fresh on every response from
the task's current `due_date`/`status` and the organization's current
`timezone` - never cached, so completing or cancelling a task clears
`is_overdue` in that same response, and nothing about it is written to
`TaskHistory` (it isn't a field that changes by itself; it's a
real-time judgment about two fields that already do).

**`POST /organizations/{organization_id}/tasks` - gated by
`TASK_CREATE_ASSIGN`** (`full` for Owner/Manager, `none` for everyone
else - resolves Section 35 open decision #8, already finalized by
FD-015). Body: `{"title": "...", "description"?: "...", "priority"?:
"low"|"medium"|"high"|"urgent", "department_id"?: "uuid", "start_date"?:
"YYYY-MM-DD", "due_date"?: "YYYY-MM-DD", "estimated_hours"?: "0.00"-"9999.99"}`.
**Deliberately does not accept `assignee_membership_id`** - FR-011
treats assignment as its own action, separate from creation (FD-027's
job); every new task starts unassigned. Nor `status` (always starts
`to_do`, the model's own default) or `actual_hours` (accrues as work
happens). `creator_membership_id` is always the caller's own
membership (`g.current_membership.id`) - never accepted from the
request body, so it can't be spoofed. `department_id`, if given, must
reference an *active* department in this organization (`422
INVALID_DEPARTMENT` otherwise - missing, cross-org, and inactive all
rejected identically, mirroring FD-023's `_validate_department`). A
basic `due_date >= start_date` sanity check applies at creation
(`422` if violated) - distinct from FD-029's later "date validation on
change," which governs *editing* an existing task's dates.

**`GET /organizations/{organization_id}/tasks` and `GET
.../tasks/{task_id}` - both gated by `TASK_VIEW_UPDATE`**, which never
grants `none` (`full` for Owner/Manager, `assigned` for Employee/
Accountant/CustomerSupport). Unlike `EMPLOYEE_DIRECTORY_VIEW`'s
`limited` cell, `TASK_VIEW_UPDATE` never restricts *fields* - every
caller who can see a task sees every one of its fields. `assigned`
scope restricts *which* tasks are visible: the list endpoint forces
the query to `assignee_membership_id == caller's own membership id`
**regardless of any `assignee_membership_id` the caller supplies** -
silently overridden, not rejected, so a non-matching filter value
never confirms or denies whether some other assignee has tasks in this
org. The single-task endpoint applies the same restriction as an
object-level check (`check_scope_allows`): a task that exists in the
caller's own organization but isn't assigned to them is `403`, not
`404` - same `can_assign_role`-style distinction already established
for membership management (exists-but-you-can't-reach-it is `403`;
missing-or-cross-organization is `404`, indistinguishable from each
other).

**Filters** (`assignee_membership_id`, `department_id`, `priority`,
`status`, `due_date_from`/`due_date_to`, `created_from`/`created_to` -
all optional; FR-014) apply regardless of scope, same reasoning as the
employee directory's own filters - a non-matching filter value simply
returns zero rows, never an error that would confirm something exists
in a different organization. `due_date_from`/`due_date_to` and
`created_from`/`created_to` are inclusive day-level ranges (`422` if
either pair is inverted). **Pagination** uses the contract from the
Pagination section above, sorted by `created_at` descending (a
judgment call - newest tasks first, the conventional default for an
issue tracker).

**`PATCH /organizations/{organization_id}/tasks/{task_id}/assign` -
gated by `TASK_CREATE_ASSIGN`** (same permission as creation - the
baseline matrix's "Create/assign tasks" row covers both, with no
object-level reach restriction the way `EMPLOYEE_MANAGE` has for
Manager-vs-Owner: any Owner/Manager may assign/reassign any task in
their organization). Body: `{"assignee_membership_id": "uuid" |
null}` - **required**, not optional-to-omit like the partial-update
schemas elsewhere, since this endpoint does exactly one thing and the
caller always states the intended result; `null` unassigns. Must
reference an *active* membership in this organization if non-null
(`422 INVALID_ASSIGNEE` otherwise - missing, cross-org, and inactive
all rejected identically, same pattern as `department_id` above).
`404` for a missing or cross-organization `task_id` (`get_task_or_404`,
same as the retrieval endpoints above).

**Writes a `TaskHistory` row** (`event_type: "assignee_changed"`,
`previous_value`/`new_value` as the raw assignee `membership_id`
strings or `null`, `actor_membership_id` always the caller's own
membership) - this task's own acceptance criterion ("reassignment
keeps prior assignments in history"). **Idempotent**: reassigning to
the assignee a task already has (including re-unassigning an
already-unassigned one) is a `200` no-op that writes **no** history
row, same convention `DELETE /departments/{id}`'s soft-deactivate
already established - validation still runs first, so a no-op can't
be used to skip `INVALID_ASSIGNEE` checking.

**`PATCH /organizations/{organization_id}/tasks/{task_id}/status` -
gated by `TASK_VIEW_UPDATE`**, which never grants `none`, so the real
authorization lives entirely in the service layer
(`app/tasks/service.py`'s `update_task_status`), checked in order:

1. **Object-level reach** (`check_scope_allows`, same as the
   single-task `GET`) - an `assigned`-scope caller acting on a task
   that isn't theirs is `403`, before anything else - including before
   the idempotency check below, so a non-assignee can't use a
   same-status request as a free oracle for a task's current status.
2. **Idempotent no-op** - requesting the status a task already has is
   a `200` that writes no `TaskHistory` row.
3. **Transition-graph validity** (`422 INVALID_STATUS_TRANSITION`) -
   checked for *every* caller, Owner/Manager included: FR-012's `to_do
   → in_progress → under_review → completed` happy path, plus
   `under_review → in_progress` ("managers can return tasks for
   revision" - FR-012's own words) and `* → cancelled` from any
   non-terminal status. `completed` and `cancelled` are both terminal
   - the spec states this explicitly only for `cancelled`; treating
   `completed` the same way is a judgment call (the conservative
   default for an unspecified "reopen" concept, reversible later since
   nothing about it is migration-dependent). No stage-skipping (e.g.
   `to_do → completed` directly) is legal for anyone.
4. **Role reach for *this* transition** (`403`) - only `assigned`-scope
   callers are restricted further, to the two "forward progress" moves
   an assignee drives themselves (`to_do → in_progress`, `in_progress
   → under_review`); approving (`→ completed`), returning for revision,
   and cancelling are Owner/Manager-only, grounded in spec Section
   7.2's own "View/update own assigned task" baseline-matrix row and
   `app/authz/permissions.py`'s existing comment that `TASK_VIEW_UPDATE`
   is how an employee "act[s] on tasks already assigned to them."

Body: `{"status": "to_do"|"in_progress"|"under_review"|"completed"|"cancelled"}`
- required (every task always has exactly one status; there's no
"clear it" concept the way assignment has `null`). `404` for a
missing or cross-organization `task_id`. A real transition writes a
`TaskHistory` row (`event_type: "status_changed"`, raw `previous_value`/
`new_value` status strings, `actor_membership_id` the caller) - FR-012's
"every change records actor + timestamp."

**`PATCH /organizations/{organization_id}/tasks/{task_id}` - general
editing, gated by `TASK_CREATE_ASSIGN`** (same permission as creation/
assignment, **not** `TASK_VIEW_UPDATE`'s `assigned` scope). FR-011
bundles "set deadline/priority/instructions" together with assignment
itself ("Assignment: assign/reassign, set deadline/priority/
instructions"), framing editing as the same administrative capability
as assigning a task - distinct from status progression (FD-028),
which is explicitly what the baseline matrix's "View/update own
assigned task" row means for an assignee. An Employee/Accountant/
CustomerSupport gets `403` here even when editing a task assigned to
them.

Body (partial update - only fields present are applied):
`{"title"?: "...", "description"?: "...", "priority"?: "low"|"medium"|
"high"|"urgent", "department_id"?: "uuid", "start_date"?: "YYYY-MM-DD",
"due_date"?: "YYYY-MM-DD", "estimated_hours"?: "0.00"-"9999.99",
"actual_hours"?: "0.00"-"9999.99"}`. **Never accepts
`assignee_membership_id` or `status`** - both `422` (unknown field),
steering the caller to `/assign`/`/status` instead. `title`/`priority`
reject an explicit `null` (neither is "clearable"); the rest accept
one. `department_id` is validated the same way as creation
(`422 INVALID_DEPARTMENT` for missing/cross-org/inactive).

**Date validation** checks both within the request (if `start_date`
and `due_date` are both given together, same as creation) *and*
against the task's **resulting merged state** - a request that only
changes one of the two dates is still checked against whichever one
it didn't touch (the task's existing value), `422 INVALID_DATE_RANGE`
either way. This is the one validation FD-026's creation-time check
couldn't need, since there was no existing task to merge against yet.

**History on change**: one `TaskHistory` row **per field whose stored
value actually changes** (`event_type: "<field>_changed"`, e.g.
`title_changed`, `priority_changed`) - not one row per key in the
request body. Compared *after* mutation, not before, so a value that
only differs from the current one by representation (e.g. `title`'s
own model-level whitespace-stripping) doesn't produce a spurious
history entry for a field that didn't really change. A request that
changes nothing is a `200` no-op with no history written at all, same
convention `/assign`/`/status` already established.

**`POST`/`GET /organizations/{organization_id}/tasks/{task_id}/comments`
- both gated by `TASK_VIEW_UPDATE`**, reusing `get_task`'s own
object-level reach check (404 missing/cross-organization, 403 for an
`assigned`-scope caller whose task isn't theirs) as this task's own
"access-restricted" acceptance criterion: posting or reading a task's
comments needs exactly the same access as viewing the task itself,
nothing more and nothing less - `full` scope (Owner/Manager) on any
task, `assigned` scope only on a task actually assigned to the caller.

- `POST` body: `{"body": "..."}` - required, non-blank (same
  `@validates`-backed rule as every other free-text field in this
  project). `author_membership_id` is always the caller's own
  membership, never accepted from the request body. No `attachment`
  field - same documented gap as `Task` itself (Section 10.1's
  `Attachment` entity has no backlog task yet).
- `GET` - paginated with the usual contract, ordered **chronologically,
  oldest first** (a conversation thread) - the opposite of the tasks
  list's own newest-first default, which is about triage, not reading
  a discussion in order.
- No edit or delete endpoint - FD-030's own scope is posting and
  reading comments, not revising or removing them once posted.

**`GET /organizations/{organization_id}/tasks/calendar`** (F-02) - the
task calendar. Query: `due_date_from` and `due_date_to`, both required,
at most 42 days apart (one month grid); `422` otherwise. Same
permission and scope as the task list: an `assigned`-scope caller only
counts their own tasks. Returns one entry per day that has tasks:
`{"date", "total", "tasks"}`, where `total` counts every task due that
day and `tasks` holds only the first `meta.preview_limit` (3), most
urgent first, then newest. The calendar shows "+N more" from these; the
full list for a day is the task list with `due_date_from` and
`due_date_to` set to that day. This replaces the calendar's earlier
"first 100 tasks of the range", which silently dropped the rest.

**`GET /organizations/{organization_id}/tasks/{task_id}/history` -
gated by `TASK_VIEW_UPDATE`**, same object-level reach check as
comments and the single-task view (`full` scope any task, `assigned`
scope only a task assigned to the caller). **Read-only by design** -
there is no corresponding `POST`; "append-only" means every row comes
from assignment/status/editing's own side effects (FD-027/FD-028/
FD-029), never a direct write through this endpoint. Paginated,
ordered **chronologically, oldest first**, same convention as
comments and `Task.history`'s own relationship ordering (FD-025). No
filters (e.g. by `event_type`) - not asked for by this task, easy to
add later if a real need shows up. Each entry is the raw
`TaskHistory` row (`event_type`, `previous_value`/`new_value` as
stored strings, `actor_membership_id`, `created_at`) - no resolved
display names, consistent with how assignment/status/editing store
these values (docs/DATABASE.md's `task_histories` section explains
why `event_type` is a plain string rather than a closed enum).

**`DELETE /organizations/{organization_id}/tasks/{task_id}` - permanent
delete, gated by `TASK_CREATE_ASSIGN`** (Owner/Manager - the same people
who may create and edit tasks; everyone else `403`, non-members and
other organizations' tasks `404`). Requires the CSRF token. Distinct from
the workflow's `cancelled` status, which keeps the record: this removes
the task, and its comments and history with it (`ON DELETE CASCADE`).
Notifications that pointed at the task are removed too, so none link to
a missing record. The activity log is the audit trail and is **kept** -
it gains a `task_deleted` entry with the task's title. Returns
`{"data": null, "message": "Task deleted"}`.

## Customers (FD-035)

Centralized in `backend/app/customers/`, all five endpoints gated by
`require_permission(Permission.CUSTOMER_MANAGE)` from the
Authorization section above (`full` for Owner/Manager/Accountant/
CustomerSupport, `none` for Employee - already finalized by FD-015,
nothing added to the matrix here). Unlike `TASK_VIEW_UPDATE`, this
permission has no scope other than `full`/`none` for any role, so
there's no per-record reach restriction to apply beyond the
`require_permission` gate itself - the same simple shape as
`DEPARTMENT_MANAGE`.

**`DELETE` is a soft archive, never a real row delete** - spec Section
10.3 rule #5 and Section 26's own acceptance criterion ("archived
customers stay linked to historical requests/invoices"). It sets
`status` to `archived`; the row survives untouched, so a future
`CustomerRequest`/`Invoice` (FD-036+) can still reference it. `PATCH`
can set `status` back to `active` (reactivation) - there's no separate
"reactivate" endpoint, same convention `DELETE /departments/{id}`
already established.

- `POST /organizations/{organization_id}/customers` - create. Body:
  `{"name": "...", "email"?: "...", "phone"?: "...", "company"?: "...",
  "address"?: "...", "notes"?: "..."}`. `name` is required and
  trimmed (a whitespace-only name is a `422`, not silently accepted);
  every other field is optional (FD-034's own judgment call - see
  `docs/DATABASE.md`'s customers section). `email`, if given, must be a
  syntactically valid address. `status` isn't accepted here - a new
  customer always starts `active`.
- `GET /organizations/{organization_id}/customers` - search, filter,
  paginate. **`search`** matches `name`/`email`/`phone`/`company` (an
  `OR` across all four, case-insensitive) - the columns FD-034's own
  model docstring indexed specifically for this; `address`/`notes` are
  never searched (free-form, not indexed). **`status`** filters to
  `active` or `archived`; omitted, the list includes both - archiving
  never hides history, same convention `list_departments`/the employee
  directory's own unfiltered `status` default already established.
  Sorted by name. **Pagination** uses the contract from the Pagination
  section above.
- `GET /organizations/{organization_id}/customers/{customer_id}` -
  view one. Same gate as the list endpoint - viewing one customer
  isn't a different capability from viewing many. `404` if the
  customer doesn't exist or belongs to a different organization.
- `PATCH /organizations/{organization_id}/customers/{customer_id}` -
  partial update. Only fields actually present in the request body are
  changed (`model_dump(exclude_unset=True)`, never a plain
  `model_dump()`) - `email`/`phone`/`company`/`address`/`notes` accept
  an explicit `null` to clear them, but `name` and `status` don't
  (neither is a "clearable" concept) and return `422` if sent as
  `null`. Same `404` behavior as `GET` for a missing/cross-tenant
  customer.
- `DELETE /organizations/{organization_id}/customers/{customer_id}` -
  archive (see above). Idempotent - archiving an already-archived
  customer is a `200` no-op, not an error. Same `404` behavior as
  `PATCH` for a missing/cross-tenant customer.

## Customer requests (FD-037)

Centralized in `backend/app/customer_requests/`. Create/retrieve,
assignment, and the status workflow, all in one task - unlike Task's
module, the backlog has no separate "request creation/retrieval" task
(FD-026's equivalent), so FD-037 bundles what FD-026/FD-027/FD-028 did
separately for tasks. Comments and history retrieval are FD-038, a
separate future task (the `RequestComment`/`RequestHistory` models
already exist from FD-036, but nothing writes or reads them yet beyond
this module's own automatic history entries).

**Every endpoint is gated by a single `require_permission(Permission.CUSTOMER_REQUEST_MANAGE)`**
(`full` for Owner/Manager/CustomerSupport, `assigned` for Employee,
`none` for Accountant - already finalized by FD-015). Unlike Task's
two-permission split (`TASK_CREATE_ASSIGN` vs `TASK_VIEW_UPDATE`),
there's only one permission here, so **creating and assigning a
request both explicitly require `full` scope** (checked in
`app/customer_requests/service.py`, not by the decorator, since
`assigned` is a real granted scope here, not `none`) - an `assigned`-scope
caller (Employee) gets `403` from creation/assignment even though the
same decorator lets them reach the list/detail/status endpoints.

**`POST /organizations/{organization_id}/customer-requests`** - create.
Body: `{"customer_id": "uuid", "title": "...", "description"?: "...",
"category"?: "...", "priority"?: "low"|"medium"|"high"|"urgent",
"due_date"?: "YYYY-MM-DD"}`. `customer_id` must reference an *active*
`Customer` in this organization (`422 INVALID_CUSTOMER` otherwise -
missing, cross-org, and archived all rejected identically) - a new
request can't be logged against an archived customer, though an
existing request stays fully usable if its customer is archived later.
Deliberately does not accept `assignee_membership_id` (FR-020's own
"assign" is a separate action) or `status` (always starts `new`).
`creator_membership_id` is always the caller's own membership, never
accepted from the request body.

Each request carries `customer_name` (F-02) alongside `customer_id`, so a
list can name the customer without loading the customer list.

**`GET /organizations/{organization_id}/customer-requests`** - search,
filter, paginate. Filters: `customer_id`, `assignee_membership_id`,
`category`, `priority`, `status`, `due_date_from`/`due_date_to`
(inclusive range, `422` if inverted) - all optional. `assigned` scope
forces the query to the caller's own requests regardless of any
`assignee_membership_id` supplied, same oracle-prevention convention
Task's own list endpoint established. Sorted by `created_at`
descending. **Pagination** uses the contract from the Pagination
section above.

**`GET /organizations/{organization_id}/customer-requests/{request_id}`**
- view one. Same object-level reach as the list endpoint
(`check_scope_allows`): a request outside the caller's `assigned`
reach is `403`, not `404` - same `can_assign_role`-style distinction
established throughout this project.

**`PATCH /organizations/{organization_id}/customer-requests/{request_id}/assign`**
- assign/reassign/unassign. Body: `{"assignee_membership_id": "uuid" |
null}` - required, `null` unassigns. `full` scope only. Must reference
an *active* membership in this organization if non-null (`422
INVALID_ASSIGNEE` otherwise). Idempotent - reassigning to the
assignee a request already has is a `200` no-op with no history
written.

**Assignment and status are not fully independent here**, unlike Task:
`assigned` is itself one of `RequestStatus`'s values (FR-019). The
*first* time a request gets a real assignee while still `new`, status
auto-advances to `assigned` too (its own `status_changed` history
entry, alongside `assignee_changed`). Reassigning a request already
past `new` never regresses its status - it's just an assignee swap.

**`PATCH /organizations/{organization_id}/customer-requests/{request_id}/status`**
- the workflow itself (FR-019: `new → assigned → in_progress →
waiting_for_customer → resolved → closed`, plus the four moves of
decision D3, F-04). Body: `{"status": "...", "resolution_notes"?:
"...", "reason"?: "..."}`.

| From | To | Who |
| --- | --- | --- |
| new | assigned (needs an assignee) | Owner, Manager, Support |
| new, assigned | closed, **with a `reason`** (spam, duplicate, withdrawn) | Owner, Manager, Support |
| assigned | in_progress | everyone with access, incl. the assignee |
| in_progress | waiting_for_customer | everyone with access, incl. the assignee |
| waiting_for_customer | in_progress (customer replied) | everyone with access, incl. the assignee |
| in_progress, waiting_for_customer | resolved | Owner, Manager, Support |
| resolved | in_progress (**reopen**) | Owner, Manager, Support |
| resolved | closed | Owner, Manager, Support |

`closed` is terminal. `reason` is required (non-blank after trimming)
for new/assigned → closed, optional with any other real status change,
and `422 VALIDATION_ERROR` (`details.reason`) without one; it is kept as
a `close_reason` (or `status_reason`) history entry. Reopening keeps the
earlier `resolution_notes`. Checked in order:

1. **Object-level reach** - same as the detail endpoint; an
   `assigned`-scope caller acting on a request that isn't theirs is
   `403` before anything else.
2. **Status checks** (when the status changes): the transition graph
   (`422 INVALID_STATUS_TRANSITION`), the assignee subset (`403`), then
   the close reason (`422`). Nothing is written if any fails.
3. **`resolution_notes`**, if given, is applied regardless of whether
   `status` itself changes (its own `resolution_notes_changed` history
   entry if the value actually changed) - there's no separate
   general-editing endpoint for requests to carry it instead.
4. **Idempotent no-op on status** - requesting the status a request
   already has writes no `status_changed` entry (`resolution_notes`
   may still have been applied in step 3).
5. **Data integrity**: transitioning to `assigned` requires
   `assignee_membership_id` to already be set (`422
   INVALID_STATUS_TRANSITION` otherwise) - guards against reaching an
   inconsistent `status=assigned` with no actual assignee through this
   endpoint directly, bypassing `/assign`'s own auto-advance.

A real transition writes a `RequestHistory` row (`event_type:
"status_changed"`, raw `previous_value`/`new_value` status strings,
`actor_membership_id` the caller).

**`POST`/`GET /organizations/{organization_id}/customer-requests/{request_id}/comments`
- both gated by `CUSTOMER_REQUEST_MANAGE`**, reusing `get_request`'s
own object-level reach check (404 missing/cross-organization, 403 for
an `assigned`-scope caller whose request isn't theirs) as this task's
own "access-restricted" acceptance criterion - posting or reading a
request's comments needs exactly the same access as viewing the
request itself.

- `POST` body: `{"body": "..."}` - required, non-blank.
  `author_membership_id` is always the caller's own membership, never
  accepted from the request body.
- `GET` - paginated with the usual contract, ordered
  **chronologically, oldest first** (a conversation thread).
- No edit or delete endpoint - posting and reading comments only.

**"Internal comments never customer-exposed"** (this task's own
title) is satisfied by construction, not by an access-control flag:
`RequestComment` has no `is_internal` column (FD-036's own model
docstring explains why) because there is no customer-facing surface
anywhere in this backlog for a comment to ever be exposed *to* in the
first place - every comment reachable through this staff-only,
`CUSTOMER_REQUEST_MANAGE`-gated endpoint is implicitly internal.

**`GET /organizations/{organization_id}/customer-requests/{request_id}/history`
- gated by `CUSTOMER_REQUEST_MANAGE`**, same object-level reach check
as comments and the single-request view. **Read-only by design** -
there is no corresponding `POST`; every row comes from `/assign`'s and
`/status`'s own side effects (FD-037), never a direct write through
this endpoint. Paginated, ordered **chronologically, oldest first**.
Each entry is the raw `RequestHistory` row (`event_type`,
`previous_value`/`new_value` as stored strings, `actor_membership_id`,
`created_at`) - no resolved display names, same convention Task's own
history endpoint already established.

## Invoices (FD-042)

Centralized in `backend/app/invoices/`. The first task to expose any
invoice HTTP API - FD-040 built the models, FD-041 built pure
calculation functions (`app/invoices/service.py`'s
`recalculate_invoice`/`compute_line_total`/`build_line_item`) with no
routes at all. **Every endpoint is gated by a single
`require_permission(Permission.INVOICE_PAYMENT_MANAGE)`** - `full` for
Owner/Accountant, `none` (`403`) for Manager/Employee/CustomerSupport
(already finalized by FD-015). Unlike `CUSTOMER_REQUEST_MANAGE`, this
permission has no `assigned`/`limited` scope for any role, so there's
no per-record reach restriction beyond the decorator's own gate - the
same simple shape as `CUSTOMER_MANAGE`.

**Section 35 open decision #7** ("void-only vs. credit-note
corrections") was resolved with the user in favor of **credit-note-style
corrections** for an issued invoice - but that needs a new entity
beyond FD-040's schema, which is new scope outside this task's own
"lifecycle + controlled editing" title and isn't in the original
65-task backlog. **This task implements the locking half only**: once
issued, financial details are immutable here. The correction mechanism
itself is necessary follow-up work for a future task, not built now.

**`POST /organizations/{organization_id}/invoices`** - create. Body:
`{"customer_id": "uuid", "currency": "USD", "issue_date"?: "...",
"due_date"?: "...", "notes"?: "...", "payment_terms"?: "...",
"discount_type"?: "flat"|"percentage", "discount_value"?: "0.00",
"line_items"?: [{"description": "...", "quantity": "1", "unit_price":
"10.00", "tax_rate"?: "8.25"}]}`. `currency` must be an ISO 4217 code
(case-insensitive, stored upper-case; `422 VALIDATION_ERROR` with
`details.currency` otherwise - see `app/currencies.py` for the list,
which leaves out metals, fund and test codes). When both dates are set,
`due_date` must be on or after `issue_date` (`422 VALIDATION_ERROR` with
`details.due_date`), on create and on PATCH, checked against the
invoice's dates after the change. The same ISO 4217 rule applies to an
organization's `currency` (create and settings). Always starts `draft` - `status` and
`invoice_number` are never accepted. `invoice_number` is
server-generated, sequential per organization (`INV-0001`, `INV-0002`,
...) - see `docs/DATABASE.md`'s invoices section for the generation
scheme and its collision-retry. `customer_id` must reference an
*active* customer in this organization (`422 INVALID_CUSTOMER`,
identical rejection for missing/cross-org/archived - same convention
as Customer Requests). `line_items` may be empty - a Draft may
legitimately have none yet (`PATCH .../issue` is what requires at
least one). Every line item's `quantity` must be `> 0`,
`unit_price`/`tax_rate` `>= 0` (`tax_rate` also `<= 100`) - rejected at
the schema layer, not just by `recalculate_invoice`'s own downstream
checks. `quantity`, `unit_price`, `tax_rate` and `discount_value` take
at most 2 decimal places, and `quantity` at most 8 digits before the
point, `unit_price`/`discount_value` at most 10 (the database columns'
own precision) - more is `422 VALIDATION_ERROR`, never silently
rounded. A line total or invoice total too large to store (above
9,999,999,999.99) is `422 AMOUNT_TOO_LARGE`. `subtotal`/`tax_total`/`discount_total`/`total`/each line's
`line_total` are always server-computed (FD-041) and never accepted
from the client. `discount_value` must be `>= 0`, and `<= 100` when
`discount_type` is `percentage` (`422 INVALID_DISCOUNT` either way); a
discount that would drive `total` negative is `422 NEGATIVE_TOTAL`.
`created_by` is always the caller's own membership.

Each invoice carries `customer_name` (F-02) alongside `customer_id`, so a
list can name the customer without loading the customer list.

**`GET /organizations/{organization_id}/invoices`** - search, filter,
paginate. Filters: `customer_id`, `status`, `due_date_from`/`due_date_to`
(inclusive range, `422` if inverted) - all optional. Sorted by
`created_at` descending. **Pagination** uses the contract from the
Pagination section above. **Before the filtered query runs, every
`sent`/`partially_paid` invoice in the organization whose `due_date`
has passed is bulk-transitioned to `overdue`** (see `docs/DATABASE.md`'s
invoices section) - so a `status=overdue` filter sees every row that's
actually overdue, not only whichever single invoice a caller happened
to `GET` individually.

**`GET /organizations/{organization_id}/invoices/{invoice_id}`** -
view one. Same overdue auto-refresh as the list endpoint, scoped to
this one invoice. `404` if the invoice doesn't exist or belongs to a
different organization.

**`PATCH /organizations/{organization_id}/invoices/{invoice_id}`** -
edit. **Draft-only** - the spec's "Important invoice rule" ("once
issued, an invoice's financial details are never silently
overwritten"): any other status is `422 INVOICE_LOCKED` regardless of
what's sent. Partial update (`model_dump(exclude_unset=True)`) - only
fields actually present are applied; `customer_id`/`currency`/
`discount_type`/`discount_value`/`line_items` may not be sent as
explicit `null` (`422` if they are), every other field accepts `null`
to clear it. `invoice_number` and `status` are never accepted - status
changes go through `/issue`/`/cancel` only. `line_items`, if present,
**replaces the entire set** (delete-orphan cascade handles the old
rows) rather than exposing separate add/remove/edit-one-line
sub-endpoints - the simplest shape that still lets a Draft be fully
reworked before issuing. Totals are unconditionally recalculated after
any change, same validation (`INVALID_CUSTOMER`/`INVALID_DISCOUNT`/
`NEGATIVE_TOTAL`) as creation.

**`GET /organizations/{organization_id}/invoices/{invoice_id}/line-items`**
- the invoice's individual line items (description/quantity/unit_price/
tax_rate/line_total), in creation order. **FD-046** - added because no
endpoint previously returned these: `InvoicePublic` only ever carried
the computed aggregates (`subtotal`/`tax_total`/...), enough for a
list/summary view but not for the invoice *editor* (this task's own
job) to show a caller what they'd previously entered. Read-only, not
paginated (an invoice's own line items never need it) - mirrors the
comments/history sub-resource pattern elsewhere in this codebase
rather than embedding the list in `InvoicePublic` itself, which would
otherwise force an N+1 query on every row of the plain `GET .../invoices`
list (which never needs this).

**`PATCH /organizations/{organization_id}/invoices/{invoice_id}/issue`**
- draft → sent, the action that locks financial details going
forward. Only legal from `draft`; requires at least one line item
(`422 EMPTY_INVOICE` otherwise). **Not idempotent** - re-issuing an
already-sent invoice is `422 INVALID_STATUS_TRANSITION`, not a no-op
(issuing is a meaningful one-time action, unlike archiving).

**`PATCH /organizations/{organization_id}/invoices/{invoice_id}/cancel`**
- → cancelled. Allowed from `draft`/`sent`/`overdue`, and only while
no payment still counts; blocked from `partially_paid`/`paid`, or an
`overdue` invoice that holds a payment (`422 INVALID_STATUS_TRANSITION`)
since money has moved. To cancel a paid-against invoice, void its
payments first (F-03, below); credit notes are a later feature.
**Idempotent** on an already-cancelled invoice (`200` no-op, same
convention `DELETE /customers/{id}` already established), unlike
`/issue`.

## Payments (FD-043)

Centralized in `backend/app/payments/`. Both endpoints are gated by
the same `require_permission(Permission.INVOICE_PAYMENT_MANAGE)` as
Invoices - there is no separate "payment" permission in the matrix.

**Two Section 35-adjacent money decisions were resolved with the
user via `AskUserQuestion`, not guessed** (Epic E06's acceptance
criteria name both as open: "no duplicate transaction created";
"total payments can never exceed the outstanding balance absent an
approved overpayment policy"):
- **Duplicate-payment prevention uses a client-supplied
  `idempotency_key`**, not a server-side heuristic (e.g. matching
  amount/method/reference within a time window).
- **Overpayment is rejected**, not allowed - the sum of an invoice's
  recorded payments can never exceed its `total`.

**`POST /organizations/{organization_id}/invoices/{invoice_id}/payments`**
- record a payment. Body: `{"amount": "40.00", "payment_date": "...",
"method": "...", "reference"?: "...", "notes"?: "...",
"idempotency_key": "..."}`. `amount` must be `> 0`; `idempotency_key`
is **required**, not optional - an idempotency scheme only works if
every caller participates. `recorded_by` is always the caller's own
membership.

The invoice must be **payable** (`sent`/`partially_paid`/`overdue`) -
`draft` and `cancelled` are `422 INVOICE_NOT_PAYABLE`; `paid` is
excluded by the same set. The payment amount must not exceed the
invoice's current outstanding balance (`total` minus every payment
already recorded) - `422 OVERPAYMENT` otherwise. `amount` takes at
most 2 decimal places (`422 VALIDATION_ERROR` otherwise). `payment_date`
must not be after today in the organization's own timezone - money
dated in the future hasn't been collected yet (`422 VALIDATION_ERROR`
with `details.payment_date`). A replay of an already-recorded payment
(same `idempotency_key`) still returns it. On success, the
invoice transitions to `paid` (balance reaches `0`) or
`partially_paid` (balance remains positive) in the **same transaction**
as the payment insert (NFR-006).

**Idempotency**, in order:
1. A replay with the **same** `idempotency_key` and the **same**
   `invoice_id`/`amount`/`payment_date`/`method`/`reference`/`notes`
   as an existing payment in this organization returns that original
   payment (`200`, not `201`) - no second row inserted.
2. The same key reused with **any different** detail, or against a
   **different** `invoice_id`, is `409 IDEMPOTENCY_KEY_CONFLICT` - a
   client bug, never silently accepted and never silently returning
   mismatched data.
3. A genuine **race** between two concurrent requests using the same
   brand-new key resolves the same way as (1): the loser's insert
   hits the `(organization_id, idempotency_key)` unique constraint,
   and is recovered into a `200` replay rather than a `500`.

**Response shape** (both `201` new and `200` replay): `data` is
`{"payment": {...}, "invoice": {...}, "amount_paid": "...",
"balance_due": "..."}` - the invoice and balance are included so the
caller can observe the "transactional balance update" this task's own
title promises, without a second request.

**`GET /organizations/{organization_id}/invoices/{invoice_id}/payments`**
- list, paginated, ordered **chronologically, oldest first** (a
running ledger) - same convention as comments/history lists
elsewhere. `404` if the invoice doesn't exist or belongs to a
different organization. Voided payments are included, with their
`voided_at`/`voided_by`/`void_reason` set.

**`POST /organizations/{organization_id}/invoices/{invoice_id}/payments/{payment_id}/void`**
(F-03, decision D2) - void a payment. Body: `{"reason": "..."}`,
required, 1-500 characters after trimming (`422 VALIDATION_ERROR`
otherwise). Owner and Accountant only (`INVOICE_PAYMENT_MANAGE`);
`404` for a payment that isn't on this invoice in this organization.
- The payment is never edited or deleted: `voided_at`, `voided_by` and
  `void_reason` are set (all three or none, a database check), and it
  stays in the payment list.
- A voided payment stops counting everywhere: the invoice balance, the
  overpayment check, the financial summary (`total_collected`,
  `outstanding_balance`, `monthly_revenue_collected`, `recent_payments`),
  analytics `revenue_by_day` and the invoice PDF.
- The invoice status is recomputed in the same transaction:
  `partially_paid` while other payments still count, `sent` when none
  do, `overdue` either way once the due date has passed.
- **Idempotent:** voiding an already-voided payment returns `200` with
  it unchanged (the first reason is kept, nothing new is logged).
- Logged as `payment_voided` (metadata: `amount`, `invoice_id`,
  `reason`; the amount is withheld from roles without finance access).
- Its `idempotency_key` stays taken: replaying it returns the voided
  payment, so a replacement payment needs a new key.

## Financial reports (FD-044)

Added to `backend/app/invoices/` (FR-028/FR-029) rather than a new
domain package - a financial summary is purely an aggregate view over
`Invoice`/`Payment` data already owned by this module, and the
spec's own suggested repository layout (Section 9.3) has no separate
slot for it; the broader cross-entity analytics service (tasks,
requests, employees, *and* finance together) is FD-051/FD-052's own
future `analytics` domain, not this one.

**`GET /organizations/{organization_id}/invoices/financial-summary`**
- gated by **`require_permission(Permission.FINANCIAL_REPORTS_VIEW)`**,
deliberately **not** `INVOICE_PAYMENT_MANAGE` (the permission every
other endpoint in this module uses) - FR-029 ("only Owner and
authorized financial roles see sensitive financial data") names
*financial reports* as its own restriction target. Both permissions
happen to be `full` for Owner/Accountant and `none` for everyone else
in today's matrix, but using the semantically correct one means a
future role change to either doesn't silently affect the other.

Query params: `period_start`/`period_end` (optional, must be given
**together** or not at all, `422` if only one is present or the range
is inverted) - defaults to the **current calendar month** in the
organization's own timezone when omitted. This is deliberately not
the full FR-034 date-filter taxonomy (last 7/30/90 days, arbitrary
custom ranges) - that belongs to FD-052's Analytics API; this
endpoint only overrides the one period-scoped metric below.

Response `data`:

**Currencies.** Each invoice has its own currency, and a payment is in
its invoice's currency. Money is never added across currencies:
- **`currency_totals`** - one row per currency, the organization's own
  currency first, then alphabetically:
  `{"currency", "total_invoiced", "total_collected", "outstanding_balance", "monthly_revenue_collected"}`.
  Always at least one row (zeros in the organization's currency when
  nothing is recorded yet).
- **`currency`** - the one currency every figure is in, or `null` when
  more than one currency is involved.
- The four scalar money fields below are that single currency's
  figures, and **`null` when more than one currency is involved** -
  read `currency_totals` then.

- **`total_invoiced`** / **`total_collected`** / **`outstanding_balance`**
  - all-time cumulative, not period-scoped (FR-028's own wording
  singles out only "monthly revenue collected" as period-scoped).
  `total_invoiced` sums every invoice ever actually issued and not
  voided (`sent`/`partially_paid`/`overdue`/`paid`) - a `draft` was
  never billed, and a `cancelled` invoice is withdrawn billing, not
  revenue. `outstanding_balance` = `total_invoiced - total_collected`,
  exact rather than approximate: every `Payment` in an organization
  is necessarily attached to an invoice in that same status set (a
  payment can only ever be recorded against
  `sent`/`partially_paid`/`overdue`, per FD-043, and a full payment
  only ever advances one of those to `paid` - also in the set), so
  the two sums are always over consistent underlying invoices.
- **`overdue_invoice_count`** - computed *after* the same lazy
  overdue auto-refresh `GET .../invoices` already applies (FD-042),
  so this is never stale.
- **`monthly_revenue_collected`** - sum of `Payment.amount` where
  `payment_date` (not `created_at` - when the money was dated, not
  when the record was entered) falls within `period_start`/
  `period_end` inclusive.
- **`recent_payments`** - the latest 10 payments across the whole
  organization (not paginated/filterable - a dashboard widget, not a
  payments browser; drill into one invoice's full history via
  `GET .../invoices/{id}/payments` instead), newest first. Each
  carries its invoice's **`currency`**.

All four money fields are decimal strings, computed purely from
already-server-computed `Invoice.total`/`Payment.amount` - there is
no request-body total anywhere in this read-only endpoint for a
client to even attempt to override.

## Invoice PDF (FD-045)

**`GET /organizations/{organization_id}/invoices/{invoice_id}/pdf`**
- gated by the same `INVOICE_PAYMENT_MANAGE` as the plain JSON detail
view (`GET .../invoices/{invoice_id}`) - downloading the PDF isn't a
different capability from viewing the invoice. Returns
`Content-Type: application/pdf` with the raw PDF bytes (not the usual
JSON success/error envelope - a binary document, not an API resource
response); `404` if the invoice doesn't exist or belongs to a
different organization, same as the JSON detail endpoint.

Per FR-027: logo, business info, customer info, line items,
taxes/discounts, totals, and payment status (status label + amount
paid + balance due, the latter via FD-043's `get_invoice_balance`) -
rendered from `backend/app/invoices/pdf.py`'s `build_invoice_pdf_html`
(a pure HTML-string function, independently testable) and handed to
WeasyPrint by `generate_invoice_pdf`. Every value comes from
already-server-computed columns or a fresh balance query, never from
request input - there's nothing in this endpoint for a client to
submit at all.

**The logo is an uploaded image, and rendering never touches the
network** (security report findings F4/F16 - the old design fetched a
tenant-set logo URL on every render, so a slow or hostile host could hold
a sync worker). The logo is uploaded once with
`POST /organizations/{organization_id}/logo` (see "Settings" below),
validated and re-encoded there, and stored; the PDF embeds the stored
bytes as an inline `data:` URI. WeasyPrint is given a URL fetcher that
refuses every URL that isn't `data:` (http, https, file, relative, ...),
so nothing in the document can open a connection or read a file. An
organization that still has a pre-upload logo link (`legacy_logo_url`)
gets a PDF without a logo until someone uploads the image.

**Bounds** (`422 INVOICE_PDF_TOO_LARGE`, checked before WeasyPrint runs,
`details` names `line_items` or `content`):
- more than `INVOICE_PDF_MAX_LINE_ITEMS` line items (default 250);
- more than `INVOICE_PDF_MAX_HTML_BYTES` of document text (default
  512 KiB; the embedded logo isn't counted - it is bounded at upload).

**Render time is bounded** without adding length limits to the edit forms
(they resend stored text):
- Each tenant text field is shortened in the PDF only, with an ellipsis:
  names and company 200 characters, emails 254, phones 50, addresses
  600, notes 3,000, payment terms 255, line item descriptions 500,
  invoice number 64. Stored data is unchanged.
- The layout uses no flex and no automatic table layout (floats with
  set widths, `table-layout: fixed`). WeasyPrint's min-content passes for
  those are quadratic on text with dense break points (CJK, or words
  joined by U+200B). Measured on the dev machine: 3,000 CJK characters
  in a flex box took 44 s, and 250 rows of 500-character descriptions in
  an auto-layout table did not finish in 120 s. With the new layout, a
  worst-case invoice (every field at its limit, 250 such rows) rendered
  in 6.7 s including process start-up.
- The render runs in a child process (`app/invoices/pdf_render_child.py`,
  started as `python -I`, which never imports the app) that is killed
  after `INVOICE_PDF_RENDER_TIMEOUT_SECONDS` (default 20) -
  `422 INVOICE_PDF_RENDER_TIMEOUT`. On Linux the child is also limited to
  `INVOICE_PDF_RENDER_MEMORY_MB` (default 2048) of address space and a
  CPU-time limit. Process start-up adds about 1-2 s per PDF. The child
  gets a minimal environment (PATH, the OS/temp/font/library variables
  WeasyPrint needs) - never the parent's database URL, secret key, API
  keys or mail credentials (`app/child_process.py`).

**Admission control** (`app/work_slots.py`, Redis-backed and shared by every
worker). Busy requests are refused at once, never queued, because a waiting
request would itself hold a worker:
- Per user, `INVOICE_PDF_RATE_LIMIT` (default `10 per minute;100 per
  hour`, `429`).
- One render at a time per user (`429 PDF_RENDER_IN_PROGRESS`) and per
  organization (`503 PDF_RENDER_BUSY`).
- At most `HEAVY_WORK_MAX_CONCURRENT` (default 1) PDF renders *or logo
  decodes* at once across all workers (`503 PDF_RENDER_BUSY`). With
  gunicorn's 2 workers, heavy work can never occupy both.
- A heavy-work budget, shared with logo processing: each user and each
  organization may spend `INVOICE_PDF_RENDER_BUDGET_SECONDS` (default 60)
  of render *and logo-processing* time per
  `INVOICE_PDF_RENDER_BUDGET_WINDOW_SECONDS` (default 600). After that
  they get `429 PDF_RENDER_BUDGET_EXCEEDED` (or
  `429 LOGO_PROCESSING_BUDGET_EXCEEDED` for uploads) until the window
  rolls over. The elapsed time is charged even when the job fails or
  times out. This caps any one user or organization at about 10% of the
  shared slot's time (plus one job's overshoot), however they mix renders
  and uploads.
- Accepted residual: the budget is per account and per organization, so
  about ten coordinated accounts in ten organizations could together keep
  the single global slot busy, making PDFs and logo uploads answer `503`
  for others (the rest of the API keeps the second worker). Required
  email verification and Turnstile on sign-up make each extra account
  cost something; more workers with a higher `HEAVY_WORK_MAX_CONCURRENT`,
  or a render queue, would remove it.
- Not covered: the analytics PDF exports (`app/analytics/export.py`,
  pre-existing finding F15) still render in the request process. They use
  the same data:-only URL fetcher but no child process, time limit or
  admission control.
- Slots expire after `HEAVY_WORK_SLOT_SECONDS` (default 75, never less than
  the longest child timeout + 30 s) if a worker dies mid-job. Release is an
  atomic compare-and-delete: a Lua script, or a WATCH/MULTI transaction
  where the server has no Lua.

No CSRF token is required - it's a read-only GET opened by a plain link.

Every other admin/customer-supplied free-text field interpolated into
the document (customer name/company/email/phone/address, invoice
notes/payment terms, organization name/email/phone/address) is
HTML-escaped - this is a generated document, not a live page, but the
escaping is still the correct default rather than trusting any of
that text to be safe to interpolate raw.

## Activity log (FD-047)

Centralized in `backend/app/activity/`. There is no write endpoint -
every row is written as a side effect of the business action it
describes (FR-037: immutable through the normal application
interface); see `docs/DATABASE.md`'s own `activity_logs` section for
the full list of wired trigger points and the one named, deliberately
unwired gap ("role-changed").

**`GET /organizations/{organization_id}/activity`** - gated by
**`require_permission(Permission.ACTIVITY_HISTORY_VIEW)`**. Query
params: `page`/`per_page` (same pagination convention as every other
list endpoint). Response `data` is a list of
`{"id", "organization_id", "actor_membership_id", "action",
"entity_type", "entity_id", "metadata", "created_at", "amounts_hidden"}`
objects, newest first.

**Money amounts are Owner/Accountant only** (spec Section 35 #9). For a
caller without `FINANCIAL_REPORTS_VIEW` - in practice a Manager, the
only such role whose scope reaches invoice/payment entries -
`app.activity.service.public_activity_dict` removes the money keys
(`invoice_created.total`, `payment_recorded.amount`; the full list is
`_MONEY_METADATA_KEYS`) from `metadata` and sets `amounts_hidden: true`
on that entry. The entries themselves stay: who created an invoice or
recorded a payment, and when, is operational activity, and keeping
them keeps the feed and its pagination totals consistent. A new call
site that logs a money field must add its key to `_MONEY_METADATA_KEYS`.

**Scope determines which entries are visible, not which fields**
(same shape as Tasks' `assigned` scope):
- **`full`** (Owner/Manager) - every entry in the organization.
- **`own`** (Employee) - only entries where the caller themselves is
  the recorded actor.
- **`limited`** (Accountant **or** CustomerSupport) - this permission's
  one scope value means two *different* filters depending on role,
  since the baseline matrix grants both roles `limited` for different
  reasons: Accountant sees only `invoice`/`payment` entity-type
  entries; CustomerSupport sees only `customer`/`customer_request`
  entity-type entries. `app.activity.service.list_activity` takes the
  caller's role alongside the resolved scope to disambiguate, and
  fails closed (matches nothing) for any other role a future
  permissions change might grant `limited` to, rather than falling
  through to an unfiltered result.

## Notifications (FD-048/FD-049)

Centralized in `backend/app/notifications/`. These three endpoints are
the model's read/mark-read side (FR-039); see `docs/DATABASE.md`'s
`notifications` section for the full list of FD-049's wired trigger
points (task/request assignment, task/request comments, request
status changes, invoice paid) and its two named, deliberately unwired
gaps ("invitation received", "deadline approaching/overdue").

**No `Permission` gates any of these endpoints** - unlike every other
organization-scoped resource in this API, Section 7.2's baseline
matrix has no notification row. Each endpoint instead only confirms
the caller is an active member of `organization_id` (`404` for
missing/inactive/cross-tenant membership, same convention as
everywhere else) and then unconditionally scopes the result to that
membership's own id - nobody, not even Owner/Manager, can see or
mark-read another member's notifications.

**`GET /organizations/{organization_id}/notifications`** - list,
paginated, newest first. Query params: `page`/`per_page` (standard
convention) and `unread_only` (optional, default `false`) - a caller
gets their own unread count by reading `meta.total` on a request with
`unread_only=true`, rather than this task adding a separate dedicated
count endpoint. Response `data` is a list of
`{"id", "organization_id", "recipient_membership_id", "type", "title",
"body", "entity_type", "entity_id", "read_at", "created_at"}` objects.

**`PATCH /organizations/{organization_id}/notifications/{notification_id}/read`**
- mark one notification read. Idempotent (marking an already-read
notification read again changes nothing). `404` if the notification
doesn't exist *or* belongs to a different recipient - both cases are
indistinguishable to the caller, same "never confirm existence of
something you have no reach over" convention used everywhere else in
this API.

**`PATCH /organizations/{organization_id}/notifications/read-all`** -
mark every one of the caller's own unread notifications read in a
single bulk update. Response `data` is `{"updated_count": N}` (`0` if
nothing was unread). Both PATCH endpoints use `PATCH`, not the spec
outline's own literal `POST` - a deliberate judgment call for
consistency with every other idempotent state-change endpoint in this
API (Tasks' assign/status, Invoices' issue/cancel).

## Analytics (FD-051/FD-052/FD-054)

Centralized in `backend/app/analytics/`. FD-051 built the service
layer (`app/analytics/service.py`) as four deterministic, org-scoped
functions requiring already-resolved `period_start`/`period_end`
dates; FD-052 adds the four HTTP endpoints below plus the FR-034
date-filter taxonomy that resolves a named window into those dates
(`resolve_period_filter`). All four are gated by
**`require_permission(Permission.ANALYTICS_VIEW)`**; which scope each
caller gets is Section 7.2's baseline matrix (Owner/Manager `full`,
Employee `own`, Accountant `limited`, CustomerSupport `limited`), but
each endpoint below additionally restricts *which* scopes it actually
honors, per FR-030 through FR-033, not per `ANALYTICS_VIEW`'s own
scope comments - see `app/analytics/service.py`'s module docstring for
why the four categories are drawn this way, and for the deliberate,
documented gap that CustomerSupport's own `limited` grant (a
customer/request analytics subset) has no matching endpoint: no FR
asks for one, and FD-037's own `GET .../customer-requests` with its
filters already serves that role's real-time dashboard.

**Query params, shared by all four endpoints:**
- **`period`** (required) - one of `last_7_days`, `last_30_days`,
  `last_90_days`, `current_month`, `previous_month`, `custom`. The
  named windows are resolved in the organization's own timezone:
  `last_N_days` is inclusive of today (`today - (N-1)` through
  `today`); `current_month`/`previous_month` are the *full* calendar
  month (1st through last day), the same convention
  `app.invoices.service._current_month_bounds` (FD-044) already
  established for its own default - never bounded to "today" partway
  through the month.
- **`period_start`/`period_end`** - **required together, and only**
  when `period=custom` (`422` otherwise, either for `custom` missing
  either bound, or for a named `period` value given either bound at
  all - a caller never has an explicit range silently ignored in
  favor of a named one). Must not be inverted.

**`GET /organizations/{organization_id}/analytics/overview`** (FR-030)
- **`full` scope only** (Owner/Manager; `403` for every other role).
Response `data`: `employee_count`/`active_tasks`/`overdue_tasks`/
`open_requests` (current-state snapshots, not period-scoped) plus
`completed_tasks`/`monthly_invoiced`/`monthly_collected` (scoped to
the resolved period) and the resolved `period_start`/`period_end`
themselves. **`monthly_invoiced`/`monthly_collected` are `null` unless
the caller's role holds `FINANCIAL_REPORTS_VIEW`** - so a Manager gets
every count but no money totals (over a custom all-time range those
two fields would otherwise equal the organization's total invoiced and
collected). **`money_by_currency`** (`[{"currency", "invoiced",
"collected"}, ...]`, organization currency first) has the per-currency
figures, and is `null` under the same rule; `monthly_invoiced`/
`monthly_collected` are also `null` when it has more than one row.

**`GET /organizations/{organization_id}/analytics/employees`** (FR-031)
- **`full`** (Owner/Manager) may add `target_membership_id` to scope
to one employee, or omit it for every active employee in the org; a
`target_membership_id` that doesn't resolve to an active membership
*in this organization* is `404` (checked by the route itself before
calling the service, which would otherwise just return an empty
list - no existence oracle for a cross-tenant id either way). **`own`**
(Employee) is always silently forced to the caller's own membership,
regardless of any `target_membership_id` given - never a `403`, same
convention `GET .../tasks`' own `assigned` scope already established.
Any other scope (Accountant/CustomerSupport's `limited`) is `403`.
Response `data` is a list of `{"membership_id", "name",
"assigned_tasks", "completed_tasks", "overdue_tasks",
"completion_rate", "avg_completion_time_hours"}` - the rate/average
are `null`, never `0`, when no task was assigned/completed in the
period (no signal to report, not a fabricated zero).

**`GET /organizations/{organization_id}/analytics/departments`** (FR-032)
- **`full` scope only**. Optional `department_id` scopes to one
department, `404` if it doesn't belong to this organization (same
route-level check as above). Response `data` is a list of
`{"department_id", "department_name", "active_tasks",
"completed_tasks", "overdue_tasks", "request_volume"}` - one entry per
department (or just the one given), plus a trailing
`department_id: null` entry for genuinely department-less tasks when
no `department_id` filter was given. `request_volume` is derived via
each request's *assignee's own* department (`CustomerRequest` has no
department column of its own) and has no "unassigned" bucket of its
own - a request with no assignee, or an assignee with no employee
profile yet, isn't counted anywhere.

**`GET /organizations/{organization_id}/analytics/finance`** (FR-033)
- **Requires `FINANCIAL_REPORTS_VIEW`** (Owner, Accountant) on top of
`ANALYTICS_VIEW` - a Manager (`ANALYTICS_VIEW` full, no financial
reports) gets `403`, checked in the route and again in the service.
- **`full`, or `limited` when the caller's role is Accountant**
specifically (`403` for CustomerSupport's own `limited`, and for
Employee's `own`) - the same scope-plus-role disambiguation the
Activity log's own `limited` value already needed. Response `data` is
`app.invoices.service.get_financial_summary`'s own fields
(`total_invoiced`/`total_collected`/`outstanding_balance`/
`overdue_invoice_count`/`monthly_revenue_collected`/`recent_payments`,
all-time vs. period-scoped exactly as documented in the Financial
reports section above) merged with two period-scoped fields:
`revenue_by_day` (`[{"date", "currency", "amount"}, ...]`, one entry
per day and currency that actually had a payment - never zero-filled) and
`invoice_distribution` (`{"draft": N, "sent": N, ...}`, a count of
this organization's invoices grouped by status, issued within the
period).

### CSV/PDF export (FD-054)

Each of the four endpoints above has an `.../export` sibling taking
the exact same query params plus a required **`format`** (`csv` or
`pdf`) - same permission (`Permission.ANALYTICS_VIEW`, plus
`FINANCIAL_REPORTS_VIEW` for the finance export, so a Manager gets
`403` there), same per-endpoint scope restriction, same period taxonomy, same cross-org
`404`s for `target_membership_id`/`department_id`, same `422`s for a
bad `period`/`format`. The export route is never anything but its
JSON sibling's own call sequence (query validation, period
resolution, existence check, service call) handed to
`app.analytics.export` for rendering instead of `jsonify` - no
business logic is duplicated between the two.

- **`GET .../analytics/overview/export`**, **`GET .../analytics/employees/export`**,
  **`GET .../analytics/departments/export`**, **`GET .../analytics/finance/export`**.
- Response is `text/csv` or `application/pdf` with
  `Content-Disposition: attachment; filename="<report>-<period_start>-to-<period_end>.<ext>"`.
- **CSV injection defense:** any cell whose text starts with `=`, `+`,
  `-`, `@`, a tab, or a CR is prefixed with a leading `'` before being
  written - the standard defusing prefix spreadsheet programs treat as
  "this is text, not a formula" - since a department/employee display
  name is organization-controlled free text with no character
  restriction at the model level. The same `'` is inserted inside a
  value after any `;`, `,`, LF or CR (and any `"` run after it) that is
  followed by one of those characters or ends the value, since a
  spreadsheet whose list separator is `;` starts a new cell or record
  there. Data cells are always double-quoted; the title and header rows
  are not. The CSV also starts with a UTF-8 BOM
  so Excel doesn't mis-decode a non-ASCII name.
- The Finance export's CSV/PDF has four sections (summary, revenue by
  day, invoice distribution, recent payments), mirroring the JSON
  response's own shape rather than flattening it into one table; every
  other export is a single table with the same fields as its JSON
  sibling's own `data`. For a caller without `FINANCIAL_REPORTS_VIEW`
  (Manager) the overview export leaves out the Monthly invoiced and
  Monthly collected columns.
- No frontend consumes these yet - same documented gap as every other
  FD-053 sidebar entry with no FR actually asking for it; `AnalyticsPage`
  has no export button.

## AI Reporting Service (FD-055/FD-056/FD-057/FD-058/FD-059/FD-060/FD-061)

**`backend/app/ai/`** stays the stateless generation pipeline built
in FD-055/056/057 (no DB model, no HTTP routes): `providers.py` (the
swappable `AIProvider` abstraction + the one real implementation,
`AnthropicProvider`), `schemas.py` (`WeeklyReportInput`/
`WeeklyReportOutput`, FR-040/FR-042's contract), `service.py`
(`generate_weekly_report`, and FD-057's
`generate_report_for_organization`, below), `snapshot.py` (FD-056's
`build_weekly_metrics_snapshot`). **`backend/app/ai_reports/`**
(FD-058, new) owns the one genuinely persisted entity this epic
needs - the `AIReport` model and its own HTTP surface - the same
separation `app.analytics` (computes, owns no model) and
`app.invoices`/`app.payments` (own their own models) already draw
elsewhere in this codebase.

**Weekly summary generation** (`app/ai/service.py`,
`generate_report_for_organization`): the one function that actually
ties an organization + period to a validated `GeneratedWeeklyReport`
(the `WeeklyReportOutput` **and** the `metrics_snapshot` it was built
from - widened from just the output once FD-058 needed to persist the
exact snapshot a report was generated from, rather than recomputing
it a second time). Builds that organization's own metrics snapshot
(FD-056), wraps it in the FR-040/FR-042 input contract, and calls
`generate_weekly_report` (FD-055). Takes an already-loaded
`Organization` ORM instance, not an `organization_id` it would look
up itself - issues no database query of its own (the only queries
happen inside `build_weekly_metrics_snapshot`, unchanged).
`provider`/`max_tokens`/`timeout_seconds`/`max_retries` default to
`None`, resolved from `current_app.config` (`ANTHROPIC_API_KEY`/
`ANTHROPIC_MODEL`/`AI_MAX_TOKENS`/`AI_REQUEST_TIMEOUT_SECONDS`/
`AI_MAX_RETRIES`) only when actually needed, so a test can supply a
fake provider and explicit overrides without needing a real API key
configured. Building the default provider when none is given can
itself fail (no `ANTHROPIC_API_KEY` configured) - caught and
re-raised as `AIReportGenerationError` too, so a caller only ever
needs to catch one exception type to know "no report was produced".

### AI report persistence (FD-058)

`app/ai_reports/service.py`: `save_ai_report` (pure persistence - no
AI call, no snapshot computation; a collision with an existing
`(organization_id, report_type, period_start, period_end)` row raises
`APIError(409)`, never a silent duplicate or overwrite) and
`generate_and_store_report` (ties `generate_report_for_organization`
to it). Gated by **`require_permission(Permission.ANALYTICS_VIEW)`**
plus an explicit **full-scope-only** check in `app/ai_reports/routes.py`
(Owner/Manager) - reusing `ANALYTICS_VIEW` rather than inventing a new
`Permission` the spec never names, required for consistency: a
report's content includes department/employee/overview data an
Accountant/CustomerSupport (`limited`) or Employee (`own`) can't
otherwise see via the analytics API at their own scope.

- **`POST /organizations/{organization_id}/ai-reports/generate`** -
  body `{"period", "period_start"?, "period_end"?}` (same FR-034
  taxonomy as the analytics endpoints, duplicated into
  `app.ai_reports.schemas.GenerateReportRequest` rather than imported,
  same "don't cross-import a private per-module helper" convention).
  `202` with an AI job (see "AI jobs" below); the finished job's
  `result.report` is the full report. `409` for a period collision
  (checked before queueing). If the AI provider call itself fails or
  returns an invalid response, the job fails with
  `AI_GENERATION_FAILED` (`status_code` 502) - nothing is ever
  persisted in that case, and the error's `details` stays a fixed
  `{"reason": "upstream_provider_error"}`, never the caught
  exception's own text (which can carry a raw upstream error body) -
  that's logged server-side instead.
- **`GET /organizations/{organization_id}/ai-reports`** - paginated,
  newest period first.
- **`GET /organizations/{organization_id}/ai-reports/{report_id}`** -
  one report in full, `404` for a cross-organization id.

**Finance in AI reports is Owner/Accountant only** (spec Section 35 #9;
in practice this affects Managers, the only non-finance role that can
read AI reports). A weekly report is one row the whole organization
shares, so the design works per viewer, not per report:
- **Generation keeps finance separate.** `app.ai.service.
  generate_report_for_organization` splits the snapshot
  (`app.ai.snapshot.split_finance_snapshot`) and makes two provider
  calls: a finance-only call that writes `summary.financial_overview`
  plus `summary.financial_recommendations`/`financial_missing_data`,
  then the main call, which writes every other section and
  `recommendations` from a snapshot with no money figure in it (no
  `finance`, no `overview.monthly_invoiced`/`monthly_collected`).
  The stored row keeps the full snapshot and both halves.
- **Every response is redacted per caller.** All three endpoints go
  through `app.ai_reports.service.public_ai_report_dict` with
  `include_finance=can_view_financial_reports(<caller's role>)`.
  Without finance access: `finance_redacted: true`,
  `metrics_snapshot.finance` and the overview's two money totals are
  `null`, `summary.financial_overview` is `null` and the two
  `financial_*` lists are empty. A Manager who generates a report gets
  it back redacted; the Owner later reads the same row in full.
- **Older reports** (stored before the split, recognisable by having
  no `financial_recommendations` key) had every section written from
  the full snapshot, so for such callers their whole narrative and
  recommendations are withheld too (`narrative_withheld: true`); the
  redacted metrics stay visible.
- **What is left:** the main call has no finance data, so it can't
  repeat real figures. It could still make up a money claim against
  its instructions, which would be false rather than leaked.
- **Cost:** each report is now two provider calls (the finance one is
  small). Any AI budget or cap that counts provider calls should count
  both.

`AIReport.summary` (JSONB) holds the four FACTUAL narrative sections
plus `missing_data`; `recommendations` (JSONB) is its own top-level
column, matching the spec's own literal two-field split ("summary,
recommendations") and FR-042's "clearly separate facts from
AI-generated recommendations" - `frontend/src/pages/AIReportDetailPage.tsx`
(FD-060) never has to re-parse one blob to tell the two apart; it
renders the four factual fields as plain text and `recommendations`
in its own visually distinct, "ADVISORY"-labeled section.
`metrics_snapshot` is stored verbatim. A `UniqueConstraint` on
`(organization_id, report_type, period_start, period_end)` is the
natural key FD-059's own "no duplicates" requirement actually uses
(see below), defined at FD-058 time rather than retrofitted onto a
live table later.

### Scheduled AI reports (FD-059)

Resolves spec Section 35 open decision #11 ("weekly-report day/time
and behavior when an organization has insufficient data") at the
user's explicit direction: **every Monday at 06:00, in each
organization's own local timezone**, covering the preceding
Monday-Sunday week.

**Only organizations with activity that week** (product decision,
security findings F5/F12): an organization is reported on only if at
least one of its own tasks, customer requests or payments was created
or updated, or an invoice created, during the reported week, or a task
or request history entry (status change, assignment, edit) was
recorded in it (invoice *updates* don't count: the overdue refresh
updates invoices automatically whenever they are read) -
using the organization's own local midnight-to-midnight bounds.
Organization settings changes don't count. Others are skipped with
`detail: "no_activity"` and logged; no AI call is made for them.

**Budgets and fair share**: each report draws on the organization's
monthly AI budget, its creator's budget and the deployment ceiling,
including the headroom interactive AI can't use (see "AI limits"
below). An organization whose budget is used up is skipped
(`organization_budget_exhausted` / `creator_budget_exhausted`); once
the deployment ceiling is
reached, the rest of that run is skipped
(`deployment_budget_exhausted`). Due organizations are processed
**round-robin by the account that created them** - each creator's
oldest organization first, then each creator's second, and so on - so
one account's many organizations can never all go ahead of another
account's first one. Each skip is logged.

`app/celery_app.py` is the Celery app factory + Beat schedule (one
entry, `crontab(minute=0)` - every hour, on the hour, UTC). **The sweep
is bounded and fanned out** (finding F11): the hourly
`generate_weekly_reports_task` only lists the organizations at their
own Monday 06:00 right now, in fair-share order
(`app.ai_reports.tasks.plan_due_weekly_reports`, one cheap query), and
queues one `generate_weekly_report_for_organization` task per
organization (`run_weekly_report_for_organization`: activity check,
budget check, report). Each per-organization report has its own
deadline, `AI_SCHEDULED_REPORT_DEADLINE_SECONDS` (default **90**),
covering the metrics snapshot's queries (a transaction-local
PostgreSQL `statement_timeout`, reset to the time left before each
analytics group) and every AI call;
Celery stops that task 15 s (soft) / 30 s (hard) after the deadline,
and the sweep itself after 120 s / 150 s - so one large organization
can never hold the sweep or the organizations after it. All of these
tasks run on the **`ai_scheduled`** queue (see "AI jobs" below). Each
per-organization run first takes a Redis `SET NX` lock for that
organization and week (expires after the deadline + 60 s), so a
double-fired Beat tick or a redelivered task can't generate the same
report twice at once; the second run is skipped with
`detail: "already_running"`.
`run_due_weekly_reports` runs the same units one after another in the
calling process (tests, or by hand). Being Celery-free is deliberate:
the functions are directly unit-testable with no broker/worker involved,
and no test ever imports `app.celery_app` itself (which eagerly
builds a second, separately-configured Flask app at import time).

**"One organization's failure never blocks another's"** (Epic E08's
acceptance criterion): every organization is processed inside its own
try/except, including a final catch-all; an `AIReportGenerationError`
(provider failure), a budget refusal, a `409` (a report for that
organization/period already exists - e.g. the same hour's Beat tick
firing twice, now checked before the AI call), or any unexpected error
is logged and the sweep moves on to the next organization, never
raised past that one.

**"No duplicates"**: this job tracks nothing of its own - it relies
entirely on `AIReport`'s own `UniqueConstraint` (FD-058) via
`save_ai_report`'s `409`. Re-running the sweep (a worker restart
mid-run, a retried task, Beat double-firing) is always safe: an
organization already generated this week is skipped by the database,
not by any bookkeeping this job would otherwise have to keep in sync
itself.

**No real Redis in this dev environment** (same gap as Docker
elsewhere in this project) - see `backend/README.md`'s own "Scheduled
AI reports" section under Running for how to start the worker/beat
processes once a real broker is available.

**Weekly metrics aggregation** (`app/ai/snapshot.py`,
`build_weekly_metrics_snapshot`): combines FD-051's four already-
deterministic analytics functions (overview/employees/departments/
finance) into one JSON-serializable dict for one organization and one
already-resolved period - no new query, no new aggregation logic of
its own. Always calls them with `PermissionScope.FULL` (there is no
HTTP caller to scope to; a weekly summary is inherently org-wide, per
FR-040). `finance.recent_payments` is trimmed to `payment_date`/
`amount`/`method`/`reference` only - not `id`/`idempotency_key`/
`recorded_by`/`notes`, the same minimization FD-054's CSV/PDF export
already applied before sending payment data outside the system. The
snapshot is organization-level, not built for one caller, so it still
includes the finance section even though a Manager (who keeps AI
Reports) cannot call the finance analytics endpoints themselves. Pure
and side-effect-free (no database write) - calling it twice for the
same organization+period over an unchanged database returns an
identical result, which is this task's own "idempotent" (retrying it
is always safe; the *persisted* idempotency a scheduled job needs -
never writing a duplicate `AIReport` row - is FD-058's job, since this
function writes nothing of its own to deduplicate).

This resolves spec Section 35 open decision #12 ("AI provider,
budget limits, privacy terms, and model selection"): **Anthropic's
Messages API** via plain stdlib `urllib` (no vendor SDK - same
reasoning `app/email/client.py` already used for choosing SMTP over a
vendor SDK), model configurable via `ANTHROPIC_MODEL` (default
`claude-haiku-5-5`, a cost-effective choice since this will
eventually run on a recurring per-organization schedule); a bounded
`AI_MAX_TOKENS` + a request timeout (`AI_REQUEST_TIMEOUT_SECONDS`) per
call, plus the monthly budgets under "AI limits" below (budget limits
decided later by the product owner); and the AI provider **only
ever receives `WeeklyReportInput.metrics_snapshot`** - an
already-computed dict from the deterministic Analytics Service
(FD-051), never a database session, ORM object, or another
organization's data. This directly satisfies Epic E08's own
acceptance criterion ("AI never queries the database directly and
never receives another organization's data").

**Timeout/retry rules** (`complete_with_retries`): retries only
transient failures - request timeout, rate limit (429), the
provider's own 5xx/unreachable, or a 2xx reply this module couldn't
parse - with exponential backoff, up to `AI_MAX_RETRIES` (default 2).
It never retries an authentication failure (401/403) or a request
this codebase itself sent maliciously/malformed (400/422), since
retrying either can't succeed.

**Output validation** (`generate_weekly_report`): the provider's raw
text is parsed as JSON and validated against `WeeklyReportOutput` by
pydantic; any parse/validation failure raises
`AIReportGenerationError` rather than guessing or returning a partial
result - satisfying the Epic's "a failed generation never produces a
misleading 'successful' report." `period_start`/`period_end`/`model`
on the output always come from the trusted input/response metadata,
never from the AI's own response text, so a misbehaving provider
can't claim a period or model it didn't actually use.

**What the model sees** (security finding F19; `app/ai/prompt_data.py`):
the stored `metrics_snapshot` is unchanged, but the prompt gets a
reduced view of it. Employee and department names are replaced by
labels (`Employee #1`, `Department #2`; the finished report maps the
labels back to the real names), payment method and reference are
dropped, at most 50 employees and 50 departments are sent (the most
active; the rest are summed under `employees_omitted`/
`departments_omitted`), and revenue is grouped by day for periods up
to 62 days, by week up to 728 days and by month beyond, with at most
the 60 most recent buckets listed and older ones summed - so a custom
period of any length gives a bounded prompt. Everything sits in a
`<metrics_data>` block (with `<`/`>` escaped) that the system prompt
declares to be data, never instructions. The assistant's tools apply
the same row caps and revenue bucketing, and clip names to 100
characters. A reply containing NUL characters or lone surrogates is
cleaned before it is stored.

**AI jobs** (`app/ai_jobs/`; security finding F11). The assistant
and on-demand report generation never call Anthropic inside a gunicorn
request worker (the API has only two). `POST .../ai-assistant/ask` and
`POST .../ai-reports/generate` validate the request, check the budgets,
take the in-flight slots, store a job in Redis and hand it to the
Celery worker, then answer **`202`** with the job and a `Location`
header:

    {"success": true, "message": "...", "data": {
      "id": "<uuid>", "kind": "assistant_answer" | "ai_report",
      "status": "queued" | "running" | "succeeded" | "failed",
      "created_at": "...", "started_at": null, "finished_at": null,
      "result": null, "error": null}}

- **`GET /organizations/{organization_id}/ai-jobs/{job_id}`** - the
  job's status. When `succeeded`, `result` is `{"answer": "..."}` or
  `{"report": <AIReportPublic>}`; when `failed`, `error` is
  `{"status_code", "code", "message", "details"}` with the status and
  code the same failure used to return directly (`AI_ASSISTANT_FAILED`
  / `AI_GENERATION_FAILED` 502, `AI_BUDGET_EXHAUSTED` 429,
  `REPORT_ALREADY_EXISTS` 409, ...) plus `AI_JOB_EXPIRED` (waited in
  the queue longer than `AI_JOB_MAX_QUEUE_SECONDS`, default 120, so no
  AI call was made) and `AI_JOB_TIMED_OUT`. **Only the member who
  started the job can read it**, and only through its own
  organization; anyone else - another member, another organization -
  and an unknown or expired id all get the same `404`. Finished jobs
  expire after `AI_JOB_RESULT_TTL_SECONDS` (default 600). Polling is
  limited per account (`AI_JOB_STATUS_RATE_LIMIT`, default 120 per
  minute). The frontend polls every 1.5 s.
- When the job runs, the worker re-checks that the requester is still
  an active member with a role allowed to do it (`404` / `403` on the
  job otherwise), and the whole job - every model round, retry, read
  and tool call - runs under one deadline, `AI_JOB_DEADLINE_SECONDS`
  (default **60**). Each assistant tool's database queries are
  limited to the time left (PostgreSQL `statement_timeout`, set
  locally to the transaction), and the Celery task itself is stopped
  10 s (soft) / 20 s (hard) after the deadline.
- **Snapshot work is inside the deadline too.** An on-demand report's
  metrics snapshot runs after the deadline has started, under the same
  transaction-local `statement_timeout` (the time left), and storing
  the finished report gets a fixed 10 s.
- **Two queues** (`app/ai_jobs/queues.py`, used both as the worker's
  `task_routes` and by the web process when it sends a job - Celery
  picks the queue on the sending side, and the API passes
  `queue="ai_interactive"` explicitly): AI jobs
  (`run_ai_job`) go to **`ai_interactive`**, the weekly sweep and its
  per-organization reports to **`ai_scheduled`**, so a slow weekly run
  can't hold members' requests and a burst of member requests can't
  delay the weekly reports. Run **one worker per queue**:

      celery -A app.celery_app.celery_app worker -Q ai_interactive --loglevel=info
      celery -A app.celery_app.celery_app worker -Q ai_scheduled --loglevel=info

  or one worker consuming both with a concurrency of **at least 2**
  (`-Q ai_interactive,ai_scheduled --concurrency=2`), plus
  `celery -A app.celery_app.celery_app beat`. A worker started without
  `-Q` consumes only the default `celery` queue and runs no AI work.
  Celery's soft/hard time limits need the default prefork pool (Linux);
  the job's own deadline applies on any pool.
- `AI_JOB_DISPATCH` is `celery` everywhere except tests (`inline`);
  production always uses `celery`.

**AI limits** (`app/ai/limits.py`; Section 35 #12 budget limits,
decided by the product owner; security findings F5, F11, F12, F13):

- **What is counted.** Every call actually sent to Anthropic - each
  attempt, retry and assistant tool round, from the weekly job or an
  AI job - costs **one request** and **its tokens** (the reply's
  reported input + output tokens), per calendar month in UTC, in every
  bucket it draws on:

  | Bucket | Requests | Tokens | Who draws on it |
  |---|---|---|---|
  | member (one member, one organization) | `AI_MEMBER_BUDGET_SHARE_PERCENT` (default **20%**) of the organization's | same share | AI jobs only |
  | organization | `AI_ORG_MONTHLY_REQUEST_BUDGET` (default **500**) | `AI_ORG_MONTHLY_TOKEN_BUDGET` (default **2,000,000**) | its AI jobs and weekly reports |
  | creator - the *account budget* (all organizations whose **owner of record** is one account) | `AI_CREATOR_MONTHLY_REQUEST_BUDGET` (default **1000**, 2x the organization's) | `AI_CREATOR_MONTHLY_TOKEN_BUDGET` (default **4,000,000**) | AI jobs and weekly reports of those organizations |
  | deployment | `AI_DEPLOYMENT_MONTHLY_REQUEST_CEILING` (default **50000**) | `AI_DEPLOYMENT_MONTHLY_TOKEN_CEILING` (default **200,000,000**) | everyone |

- **Owner of record.** An organization's account budget is that of its
  *owner of record* (`app.ai.limits.owner_of_record_id`): its creator
  while the creator is an active user with an active Owner membership
  in it; otherwise its longest-standing active Owner who is an active
  user (earliest `joined_at`, then membership id); otherwise none (only
  its own, member and deployment buckets). A creator who has left, been
  demoted or deactivated no longer shares a bucket with the
  organization, and handing ownership to another account just moves
  the organization into that account's budget - however many
  organizations one account owns of record, they share one account
  budget. The config names keep the historical `AI_CREATOR_` prefix
  and the refusal scope stays `"creator"`.
- **Weekly-report headroom.** AI jobs may use only 90% of the
  organization and creator buckets (`AI_WEEKLY_REPORT_RESERVED_PERCENT`,
  default 10) and 80% of the deployment ceiling
  (`AI_DEPLOYMENT_SCHEDULED_RESERVED_PERCENT`, default 20); the rest is
  kept for the weekly report.
- **How a call is charged.** Before each call an *estimate* (prompt
  characters / 3 + `max_tokens`) and one request are taken from every
  bucket with atomic Redis `INCRBY`s; if any bucket would go over, all
  of it is given back and the call is refused, so concurrent calls can
  never push a counter past its limit. When the reply arrives the
  estimate is replaced by the real usage. A call that never left the
  server (DNS failure, connection refused) is refunded; other failures
  keep their estimate charged.
- **Preparation charge.** The database work that prepares AI input -
  building a report's metrics snapshot, and each assistant tool call -
  first takes `AI_PREPARATION_TOKEN_CHARGE` tokens (default **2000**,
  no request unit) from every bucket, never refunded, so a job that
  makes the database work and then fails or times out is not free. If
  it doesn't fit, the job is refused like any other budget refusal. Requests refused earlier (validation,
  permission, rate limit, busy) cost nothing. A job is also refused at
  queueing time (`429`, nothing queued) when a bucket has no request
  left or fewer than `AI_MAX_TOKENS` tokens.
- **Refusal**: `429 AI_BUDGET_EXHAUSTED`, `details: {"scope":
  "member" | "organization" | "creator" | "deployment", "resets_at":
  "<start of next month, UTC>"}` - immediately when queueing, or as the
  job's error if a budget runs out mid-job. The weekly job skips the
  organization (`*_budget_exhausted`).
- **Assistant tool limits.** Per question, at most
  `AI_ASSISTANT_MAX_TOOL_USES_PER_ROUND` (default **4**) tool calls of
  one model turn are run - the rest get an error result asking the
  model to call them in a later turn - and the tool results together
  may total at most `AI_ASSISTANT_MAX_TOOL_RESULT_CHARS` (default
  **60000**) characters; a result that would go over is replaced by an
  error result. The tool-use loop stops after 5 rounds.
- **In-flight limits.** A queued or running job holds one slot for its
  user (`AI_MAX_IN_FLIGHT_PER_USER`, default **1**) and one for its
  organization (`AI_MAX_IN_FLIGHT_PER_ORGANIZATION`, default **3**) -
  Redis `SET NX EX` keys that expire by themselves
  (queue limit + deadline + 30 s) if a worker dies; release is an
  atomic compare-and-delete, so a job never frees a slot another job
  now holds. With one slot per user, a single member can never fill
  the organization's slots. Otherwise `429 AI_REQUEST_IN_PROGRESS`,
  `details: {"scope": "user" | "organization"}`. There is no shared,
  deployment-wide slot.
- If Redis or the job queue can't be reached, nothing is queued and no
  paid call is made: `503 AI_LIMITS_UNAVAILABLE`.
- **The deployment ceiling - residual risk and alerting.** The ceiling
  is shared: when it is reached, interactive AI stops for every tenant
  until the month ends (the weekly report keeps its reserved slice).
  The buckets above make that expensive - with the defaults, draining
  the interactive part (80% of 50000 = 40000 requests) takes at least
  45 verified accounts that each create organizations and spend their
  whole creator allowance (90% of 1000 = 900 interactive requests),
  with several members per organization (one member can spend at most
  20% of 500 = 100), each account passing email verification and
  Turnstile. Handing organizations between accounts doesn't help: an
  organization always draws on its owner of record's account budget,
  so each verified account adds at most 900 interactive requests a
  month however many organizations it owns. These limits make draining
  the ceiling costly but cannot rule it out. Operators should **alert well
  before the ceiling** - for example at 50% and 80% of
  `flowdesk:ai:budget:deployment:<YYYY-MM>:requests` and `:tokens` in
  Redis (`app.ai.limits.ai_budget_usage` returns used and limit per
  bucket) - and on unusual growth of the per-creator counters, and set
  a spending limit on the Anthropic account itself as the last
  backstop.

Env vars (`.env.example`): `ANTHROPIC_API_KEY` (empty = nothing can
call `AnthropicProvider` yet - no production-startup requirement,
unlike `SMTP_HOST`, since nothing is wired to call it yet),
`ANTHROPIC_MODEL`, `AI_REQUEST_TIMEOUT_SECONDS`, `AI_MAX_RETRIES`,
`AI_MAX_TOKENS`, `AI_ORG_MONTHLY_REQUEST_BUDGET`,
`AI_ORG_MONTHLY_TOKEN_BUDGET`, `AI_MEMBER_BUDGET_SHARE_PERCENT`,
`AI_CREATOR_MONTHLY_REQUEST_BUDGET`, `AI_CREATOR_MONTHLY_TOKEN_BUDGET`,
`AI_DEPLOYMENT_MONTHLY_REQUEST_CEILING`,
`AI_DEPLOYMENT_MONTHLY_TOKEN_CEILING`,
`AI_WEEKLY_REPORT_RESERVED_PERCENT`,
`AI_DEPLOYMENT_SCHEDULED_RESERVED_PERCENT`, `AI_MAX_IN_FLIGHT_PER_USER`,
`AI_MAX_IN_FLIGHT_PER_ORGANIZATION`, `AI_JOB_DEADLINE_SECONDS`,
`AI_JOB_MAX_QUEUE_SECONDS`, `AI_JOB_RESULT_TTL_SECONDS`,
`AI_JOB_STATUS_RATE_LIMIT`, `AI_JOB_DISPATCH`,
`AI_SCHEDULED_REPORT_DEADLINE_SECONDS`, `AI_PREPARATION_TOKEN_CHARGE`,
`AI_ASSISTANT_MAX_TOOL_USES_PER_ROUND`,
`AI_ASSISTANT_MAX_TOOL_RESULT_CHARS`.

### Conversational AI assistant (FD-061)

**`POST /organizations/{organization_id}/ai-assistant/ask`** (FR-041:
"How many tasks were completed this month?", "Which department has
the most overdue tasks?" - retrieves authorized, structured data
before answering). Body `{"question": string}`. Answers `202` with an AI job (see "AI
jobs" above); the finished job's `result.answer` is the answer. Gated by
`require_permission(Permission.ANALYTICS_VIEW)`, but every role has at
least some non-`none` scope for it, so the route itself never `403`s
any role - what varies by role is the real answer: each tool the
assistant can call enforces its own scope/role check internally,
exactly like the equivalent analytics endpoint already does, rather
than a blanket route-level gate.

**No new authorization logic, no new tool-calling framework of its
own weight** - `app/ai_assistant/tools.py`'s four tools
(`get_overview_metrics`/`get_employee_performance`/
`get_department_analytics`/`get_financial_analytics`) are thin
wrappers around FD-051's own already-reviewed analytics functions,
taking only the FR-034 period taxonomy as input (no
`target_membership_id`/`department_id` filter is exposed to the model -
resolving a name the user typed to an id would need a further
"search by name" tool this task wasn't asked to build). A tool call
the real caller's own role/scope doesn't allow comes back as a
`{"error": ...}` JSON result fed to the model, never a crashed
request - the system prompt instructs the model to tell the user
plainly it can't access that information, never to guess a number.
Finance figures follow `FINANCIAL_REPORTS_VIEW`: a Manager's
`get_financial_analytics` call returns an error and their
`get_overview_metrics` result has `monthly_invoiced`/
`monthly_collected` set to `null`.

**"No unapproved writes"** (this task's own title): every tool is
read-only; there is no tool that creates, edits, or deletes anything.
This isn't a runtime-enforced sandbox around a larger tool surface -
no write tool exists for the model to call, full stop.

**Stateless, one question in, one answer out** (FR-041's own example
shape) - `app/ai_assistant/service.py`'s `ask_assistant` runs a
bounded (5-round) tool-use loop internally per request, but nothing is
persisted; unlike `AIReport` (FD-058), there is no conversation-history
model.

`app/ai/providers.py` gained `complete_with_tools`/
`complete_with_tools_with_retries` for this - additive alongside the
original single-turn `complete`/`complete_with_retries` (unchanged,
still what `generate_weekly_report` uses). `AIProvider
.complete_with_tools` is a concrete method with a `NotImplementedError`
default rather than a second `@abc.abstractmethod`, so every provider
subclass FD-055/057 already shipped - including every fake test
provider - stays valid without retrofitting a method it never needed.

**Backend only** - no frontend chat widget exists (unlike every other
frontend task in this backlog, FD-061's own title names no "frontend";
documented gap, same precedent as Activity/Settings never getting
pages).

## Editing and deleting comments; deleting customer requests

The same rules apply to task comments and customer-request comments
(`backend/app/comment_rules.py`). Each call first passes the same access
check as viewing the parent record, so a caller can only ever act on
comments they can already see. A comment id that belongs to a different
parent (or organization) is `404`.

**`PATCH .../tasks/{task_id}/comments/{comment_id}`** and
**`PATCH .../customer-requests/{request_id}/comments/{comment_id}`** -
body `{"body": "..."}`. **Author only** - Owner/Manager included, nobody
can rewrite someone else's words (`403`). Blank bodies are `422`. Comments
now carry `edited_at` (`null` until edited).

**`DELETE .../tasks/{task_id}/comments/{comment_id}`** and
**`DELETE .../customer-requests/{request_id}/comments/{comment_id}`** -
the author, or an Owner/Manager as moderator; anyone else `403`.

**`DELETE /organizations/{organization_id}/customer-requests/{request_id}`**
- permanent, **Owner/Manager only** (Customer Support and Employees
`403`, even with full request access). Same model as task delete: comments
and history go with it, its notifications are removed, and the activity
log keeps a `request_deleted` entry with the title.

`GET /organizations` memberships now also include `membership_id` (the
caller's own membership in that organization), so the UI can recognise
the caller's own comments.

## Settings: organization, members, my account

Backs the Settings page. Reuses the permission matrix's existing rules
rather than adding new ones.

**`PATCH /organizations/{organization_id}` - `ORGANIZATION_SETTINGS_MANAGE`.**
Body: any of `name`, `logo`, `email`, `phone`, `address`, `currency`,
`timezone`, `date_format`; only fields sent change. Owner (`full`): every
field. Manager (`limited`): `logo`, `email`, `phone`, `address`,
`date_format` only - sending `name`/`currency`/`timezone` is `403` with
those fields named in `details`. Employee/Accountant/Customer Support:
`403`. Unknown fields (`slug`, `id`, ...) are `422`. `timezone` must be a
real IANA zone, `currency` three letters (stored upper-case), and
`name`/`currency`/`timezone` can't be set to `null`. Logs
`organization_updated` with the changed field names. Returns the
organization.

`logo` is deprecated here: only `"logo": null` is accepted (it removes
the stored logo and any legacy link, like `DELETE .../logo`). A URL
string is `422 VALIDATION_ERROR` with `details.logo` telling the caller
to upload the image. Refusing (rather than accepting and ignoring) was
chosen so an old client learns its change didn't happen instead of
believing a logo link was saved; the frontend never sent `logo`, so
nothing in the app breaks.

**Organization logo (security report F4/F16).** Logos are uploaded and
stored once; invoice PDFs never fetch a URL.
- `POST /organizations/{organization_id}/logo` - Owner or Manager
  (`ORGANIZATION_SETTINGS_MANAGE`), session + CSRF token,
  `multipart/form-data` with one `file` field. PNG or JPEG only, decided
  from the file's own bytes (the filename and the part's Content-Type are
  ignored; SVG, GIF, WebP and everything else are `422
  LOGO_UNSUPPORTED_TYPE`). At most `ORG_LOGO_MAX_BYTES` (default 1 MiB;
  `413 LOGO_TOO_LARGE`, also returned before parsing when the request
  body itself is too large; `411` without Content-Length), at most
  `ORG_LOGO_MAX_SIDE` px per side (4096) and `ORG_LOGO_MAX_PIXELS` px in
  total (4,000,000) - checked from the header before any pixel is decoded
  (`422 LOGO_DIMENSIONS_TOO_LARGE`). A damaged file is `422 LOGO_INVALID`.
  JPEGs are checked from their markers before decoding. At a marker
  position only SOF0/SOF1, DHT, DQT, DRI, SOS, APP0-APP15, COM and EOI
  are accepted; fill bytes and restart markers only inside or right after
  scan data. Any other marker (`FF 00`, TEM, a second SOI, JPG, DNL,
  DHP, EXP, reserved `F0`-`FD`) is `422 LOGO_INVALID` - decoders step
  over bytes a looser check would skip as a segment, which once let a
  progressive frame hide behind an `FF 00` "segment". Only one
  baseline or extended-sequential Huffman frame (SOF0/SOF1) with at most
  4 scans is accepted; progressive (SOF2/SOF6/SOF10), arithmetic-coded
  (SOF9-SOF15, DAC), lossless and hierarchical JPEGs are
  `422 LOGO_UNSUPPORTED_JPEG`, and so is any JPEG that the decoder itself
  reads as progressive. The decoder handles every scan, so a small
  progressive file that repeats one scan thousands of times can take
  over a minute to decode; a sequential JPEG never needs more than one
  scan per component.
  All decoding runs in a child process (`python -I`, minimal environment)
  killed after `ORG_LOGO_PROCESS_TIMEOUT_SECONDS` (default 10;
  `422 LOGO_PROCESSING_TIMEOUT`), limited on Linux to
  `ORG_LOGO_PROCESS_MEMORY_MB` (default 1024) of address space. It takes
  the shared heavy-work slot plus one slot per user
  (`503 LOGO_PROCESSING_BUSY` when taken), and its time counts against
  the same per-user/per-organization heavy-work budget as PDF renders
  (`429 LOGO_PROCESSING_BUDGET_EXCEEDED`).
  The image is decoded, EXIF-rotated, scaled down to fit
  `ORG_LOGO_STORED_MAX_SIDE` (800 px) and re-encoded (PNG stays PNG, JPEG
  stays JPEG) with every metadata chunk dropped. Replaces any existing
  logo and clears `legacy_logo_url`. Per-user limit
  `ORG_LOGO_UPLOAD_RATE_LIMIT` (default `10 per hour`). Logs
  `organization_updated` with `fields: ["logo"]`. Returns the
  organization.
- `DELETE /organizations/{organization_id}/logo` - same roles, CSRF.
  Removes the logo and any legacy link; idempotent. Returns the
  organization.
- `GET /organizations/{organization_id}/logo` - any active member; the
  image with its stored type, `X-Content-Type-Options: nosniff`,
  `Cache-Control: private, max-age=86400`. `404` when there is no logo or
  for a non-member.
- In every organization object, `logo` is now that endpoint's path with a
  content-hash version (`/api/v1/organizations/{id}/logo?v=...`) or
  `null`, and `legacy_logo_url` is the pre-upload logo link, read-only.

**Migrating old logo links** (migration `3c9e5b7a1d42`): the old
`organizations.logo` column is renamed to `legacy_logo_url`; nothing is
fetched during the migration and the value is never rendered again.
Organizations that had a logo link must re-upload the image under
Settings > Organization - the page shows a notice while a legacy link is
present. Uploading or removing a logo clears it.

**`GET /organizations/{organization_id}/members` - `MEMBERSHIP_MANAGE`**
(Owner/Manager). Every membership, including removed (`inactive`) ones so
they can be restored: `membership_id`, `user_id`, `name`, `email`,
`role`, `status`, `joined_at`. Active before removed, owners first.

**`PATCH /organizations/{organization_id}/members/{membership_id}` -
`MEMBERSHIP_MANAGE`.** Body: `role` and/or `status` (`active` /
`inactive`). Reach is `can_assign_role` for both: never your own
membership; a Manager only for Employee/Customer Support members and
only to one of those roles (the Accountant role is Owner-only to grant,
change or remove). Setting `inactive` removes
access - every request the member makes in this organization then gets
`404` - without deleting anything they created; `active` restores it.
The organization must always keep at least one active Owner (`409
LAST_OWNER`). Logs `member_role_changed` (`{from, to}`) /
`member_access_removed` / `member_access_restored`.
When the member's resulting status isn't `active`, `data` also carries
`open_assignments: {open_tasks, open_requests}`: tasks not completed or
cancelled, and requests not resolved or closed, still assigned to them.
Nothing is reassigned automatically (FD-023 keeps historical ownership);
the counts let whoever removed access reassign the work. The same field
comes back from `PATCH …/employees/{membership_id}` when the profile's
resulting status is `inactive` or `suspended`.

**`PATCH /auth/me`** - session + CSRF. Body `{"name": "..."}` only;
email is the login identity and isn't changeable here (no
email-verification flow yet). Blank names are `422`.

**`POST /auth/change-password`** - session + CSRF, rate-limited 10/hour
per IP. Body `{"current_password", "new_password"}`; a wrong current
password is `400 INVALID_CURRENT_PASSWORD` (with
`details.current_password`), a new password under 8 characters or equal
to the current one is `422`. The current session stays signed in. The
5th wrong current password on one session (`CHANGE_PASSWORD_MAX_WRONG_PER_SESSION`)
returns `401 SESSION_ENDED` and ends that session permanently (see the
Authentication section).

## Current endpoints

| Method | Path | Purpose | Added in |
|---|---|---|---|
| POST | `/api/v1/auth/register` | Start a sign-up with just the email: always `202`, emails a confirmation link (or an "already have an account" notice) | FD-009, email verification |
| POST | `/api/v1/auth/verify-email` | Confirm a sign-up (token + chosen name and password) and create the account | Email verification |
| POST | `/api/v1/auth/verify-email/lookup` | The address a confirmation link is for (shown on the page before anything is set) | Email verification |
| POST | `/api/v1/auth/reset-password/lookup` | The address of the account a reset link is for | Password reset |
| POST | `/api/v1/auth/resend-verification` | Email the confirmation link again; always `202` | Email verification |
| POST | `/api/v1/auth/request-password-reset` | Email a password reset link; always `202` | Password reset |
| POST | `/api/v1/auth/reset-password` | Set a new password from a reset link; ends every session of the account | Password reset |
| POST | `/api/v1/auth/login` | Verify credentials, start a session, return a CSRF token | FD-010 |
| POST | `/api/v1/auth/logout` | Destroy the session (requires session + CSRF token) | FD-010 |
| GET | `/api/v1/auth/csrf-token` | The session's CSRF token, for a tab with no copy of the login one (so it can log out) | Security fix |
| GET | `/api/v1/auth/me` | Current user's profile (no memberships yet — see below) | FD-011 |
| PATCH | `/api/v1/auth/me` | Change your own display name | Settings |
| POST | `/api/v1/auth/change-password` | Change your own password (current password required) | Settings |
| POST | `/api/v1/organizations` | Create a business workspace, creator becomes Owner | FD-013 |
| GET | `/api/v1/organizations` | List the caller's own organization memberships | FD-014 |
| PATCH | `/api/v1/organizations/{organization_id}` | Update the organization profile (Owner all fields, Manager contact details) | Settings |
| GET | `/api/v1/organizations/{organization_id}/logo` | The organization's stored logo image (any member) | Settings |
| POST | `/api/v1/organizations/{organization_id}/logo` | Upload or replace the logo (PNG/JPEG, multipart; Owner/Manager) | Settings |
| DELETE | `/api/v1/organizations/{organization_id}/logo` | Remove the logo (Owner/Manager) | Settings |
| GET | `/api/v1/organizations/{organization_id}/members` | List every member, removed ones included (Owner/Manager) | Settings |
| PATCH | `/api/v1/organizations/{organization_id}/members/{membership_id}` | Change a member's role or remove/restore their access | Settings |
| POST | `/api/v1/organizations/{organization_id}/invitations` | Create and email an invitation | FD-016 |
| GET | `/api/v1/organizations/{organization_id}/invitations` | List every invitation for the org | FD-016 |
| DELETE | `/api/v1/organizations/{organization_id}/invitations/{invitation_id}` | Cancel a pending invitation | FD-016 |
| POST | `/api/v1/invitations/accept` | Accept an invitation by its raw token | FD-016 |
| GET | `/api/v1/invitations/mine` | List the signed-in person's own pending invitations | Invitations |
| POST | `/api/v1/invitations/{invitation_id}/accept` | Accept one of the signed-in person's own invitations | Invitations |
| POST | `/api/v1/organizations/{organization_id}/departments` | Create a department | FD-021 |
| GET | `/api/v1/organizations/{organization_id}/departments` | List every department for the org | FD-021 |
| PATCH | `/api/v1/organizations/{organization_id}/departments/{department_id}` | Update a department | FD-021 |
| DELETE | `/api/v1/organizations/{organization_id}/departments/{department_id}` | Deactivate a department (soft) | FD-021 |
| GET | `/api/v1/organizations/{organization_id}/employees` | Search/filter/paginate the org's employee directory | FD-022 |
| GET | `/api/v1/organizations/{organization_id}/employees/{membership_id}` | View one employee's full or limited profile | FD-023 |
| PATCH | `/api/v1/organizations/{organization_id}/employees/{membership_id}` | Update (and implicitly create) an employee's profile/status | FD-023 |
| POST | `/api/v1/organizations/{organization_id}/tasks` | Create a task (always unassigned, creator is the caller) | FD-026 |
| GET | `/api/v1/organizations/{organization_id}/tasks` | Search/filter/paginate the org's tasks (full or assigned-only scope) | FD-026 |
| GET | `/api/v1/organizations/{organization_id}/tasks/calendar` | Per-day task counts plus a preview of each day, for a range of up to 42 days | F-02 |
| GET | `/api/v1/organizations/{organization_id}/tasks/{task_id}` | View one task | FD-026 |
| PATCH | `/api/v1/organizations/{organization_id}/tasks/{task_id}/assign` | Assign/reassign/unassign a task, recording history | FD-027 |
| PATCH | `/api/v1/organizations/{organization_id}/tasks/{task_id}/status` | Move a task through its status workflow, recording history | FD-028 |
| PATCH | `/api/v1/organizations/{organization_id}/tasks/{task_id}` | Edit a task's fields (not assignee/status), recording history | FD-029 |
| POST | `/api/v1/organizations/{organization_id}/tasks/{task_id}/comments` | Post a comment on a task | FD-030 |
| GET | `/api/v1/organizations/{organization_id}/tasks/{task_id}/comments` | List a task's comments, chronologically | FD-030 |
| GET | `/api/v1/organizations/{organization_id}/tasks/{task_id}/history` | List a task's history, chronologically (read-only) | FD-031 |
| PATCH | `/api/v1/organizations/{organization_id}/tasks/{task_id}/comments/{comment_id}` | Edit your own task comment | Comment edit |
| DELETE | `/api/v1/organizations/{organization_id}/tasks/{task_id}/comments/{comment_id}` | Delete a task comment (author or Owner/Manager) | Comment edit |
| DELETE | `/api/v1/organizations/{organization_id}/tasks/{task_id}` | Permanently delete a task with its comments/history (Owner/Manager) | Task delete |
| POST | `/api/v1/organizations/{organization_id}/customers` | Create a customer | FD-035 |
| GET | `/api/v1/organizations/{organization_id}/customers` | Search/filter/paginate the org's customers | FD-035 |
| GET | `/api/v1/organizations/{organization_id}/customers/{customer_id}` | View one customer | FD-035 |
| PATCH | `/api/v1/organizations/{organization_id}/customers/{customer_id}` | Update a customer | FD-035 |
| DELETE | `/api/v1/organizations/{organization_id}/customers/{customer_id}` | Archive a customer (soft) | FD-035 |
| POST | `/api/v1/organizations/{organization_id}/customer-requests` | Create a customer request | FD-037 |
| GET | `/api/v1/organizations/{organization_id}/customer-requests` | Search/filter/paginate the org's customer requests | FD-037 |
| GET | `/api/v1/organizations/{organization_id}/customer-requests/{request_id}` | View one customer request | FD-037 |
| PATCH | `/api/v1/organizations/{organization_id}/customer-requests/{request_id}/assign` | Assign/reassign/unassign a request | FD-037 |
| PATCH | `/api/v1/organizations/{organization_id}/customer-requests/{request_id}/status` | Move a request through its status workflow | FD-037 |
| POST | `/api/v1/organizations/{organization_id}/customer-requests/{request_id}/comments` | Post a comment on a customer request | FD-038 |
| GET | `/api/v1/organizations/{organization_id}/customer-requests/{request_id}/comments` | List a customer request's comments, chronologically | FD-038 |
| GET | `/api/v1/organizations/{organization_id}/customer-requests/{request_id}/history` | List a customer request's history, chronologically (read-only) | FD-038 |
| PATCH | `/api/v1/organizations/{organization_id}/customer-requests/{request_id}/comments/{comment_id}` | Edit your own request comment | Comment edit |
| DELETE | `/api/v1/organizations/{organization_id}/customer-requests/{request_id}/comments/{comment_id}` | Delete a request comment (author or Owner/Manager) | Comment edit |
| DELETE | `/api/v1/organizations/{organization_id}/customer-requests/{request_id}` | Permanently delete a request with its comments/history (Owner/Manager) | Request delete |
| POST | `/api/v1/organizations/{organization_id}/invoices` | Create a draft invoice (with line items) | FD-042 |
| GET | `/api/v1/organizations/{organization_id}/invoices` | Search/filter/paginate the org's invoices (overdue auto-refreshed first) | FD-042 |
| GET | `/api/v1/organizations/{organization_id}/invoices/{invoice_id}` | View one invoice | FD-042 |
| PATCH | `/api/v1/organizations/{organization_id}/invoices/{invoice_id}` | Edit a draft invoice (locked once issued) | FD-042 |
| GET | `/api/v1/organizations/{organization_id}/invoices/{invoice_id}/line-items` | List an invoice's individual line items | FD-046 |
| PATCH | `/api/v1/organizations/{organization_id}/invoices/{invoice_id}/issue` | Issue a draft invoice (draft → sent) | FD-042 |
| PATCH | `/api/v1/organizations/{organization_id}/invoices/{invoice_id}/cancel` | Cancel an invoice (not while a payment still counts) | FD-042 |
| POST | `/api/v1/organizations/{organization_id}/invoices/{invoice_id}/payments` | Record a payment (idempotent, rejects overpayment) | FD-043 |
| GET | `/api/v1/organizations/{organization_id}/invoices/{invoice_id}/payments` | List an invoice's payments, chronologically | FD-043 |
| POST | `/api/v1/organizations/{organization_id}/invoices/{invoice_id}/payments/{payment_id}/void` | Void a payment with a reason (Owner, Accountant) | F-03 |
| GET | `/api/v1/organizations/{organization_id}/invoices/financial-summary` | Invoiced/collected/outstanding, overdue count, monthly revenue, recent payments | FD-044 |
| GET | `/api/v1/organizations/{organization_id}/invoices/{invoice_id}/pdf` | Invoice as a PDF (logo, items, totals, payment status) | FD-045 |
| GET | `/api/v1/organizations/{organization_id}/activity` | Search/paginate the org's centralized activity log (role/scope-filtered) | FD-047 |
| GET | `/api/v1/organizations/{organization_id}/notifications` | List the caller's own notifications, paginated, optionally unread-only | FD-048 |
| PATCH | `/api/v1/organizations/{organization_id}/notifications/{notification_id}/read` | Mark one of the caller's own notifications read | FD-048 |
| PATCH | `/api/v1/organizations/{organization_id}/notifications/read-all` | Mark every one of the caller's own unread notifications read | FD-048 |
| GET | `/api/v1/organizations/{organization_id}/analytics/overview` | Org-wide overview metrics for a resolved period (full scope only) | FD-052 |
| GET | `/api/v1/organizations/{organization_id}/analytics/employees` | Per-employee performance for a resolved period (full/own scope) | FD-052 |
| GET | `/api/v1/organizations/{organization_id}/analytics/departments` | Per-department breakdown for a resolved period (full scope only) | FD-052 |
| GET | `/api/v1/organizations/{organization_id}/analytics/finance` | Financial analytics for a resolved period (Owner/Accountant; needs financial reports) | FD-052 |
| GET | `/api/v1/organizations/{organization_id}/analytics/overview/export` | Overview metrics as a sanitized CSV or PDF | FD-054 |
| GET | `/api/v1/organizations/{organization_id}/analytics/employees/export` | Employee performance as a sanitized CSV or PDF | FD-054 |
| GET | `/api/v1/organizations/{organization_id}/analytics/departments/export` | Department analytics as a sanitized CSV or PDF | FD-054 |
| GET | `/api/v1/organizations/{organization_id}/analytics/finance/export` | Financial report as a sanitized CSV or PDF | FD-054 |
| POST | `/api/v1/organizations/{organization_id}/ai-reports/generate` | Queue generation of a new AI weekly report (full scope only) | FD-058 |
| GET | `/api/v1/organizations/{organization_id}/ai-reports` | List this organization's AI reports, newest period first | FD-058 |
| GET | `/api/v1/organizations/{organization_id}/ai-reports/{report_id}` | View one AI report in full | FD-058 |
| POST | `/api/v1/organizations/{organization_id}/ai-assistant/ask` | Ask the conversational AI assistant a question (read-only); queues an AI job | FD-061 |
| GET | `/api/v1/organizations/{organization_id}/ai-jobs/{job_id}` | Status and result of the caller's own AI job | F11 |
| GET | `/api/v1/health` | Liveness + DB connectivity check | FD-002, FD-004 |
| GET | `/api/v1/health/ready` | Readiness: 200 when PostgreSQL and Redis answer, else 503 `NOT_READY` with each check | F-18 |
| GET | `/api/v1/openapi.json` | This contract, as JSON | FD-007 |
| GET | `/api/v1/docs` | Interactive Swagger UI | FD-007 |

**`GET /auth/me` specifics:**
- Requires a valid session (no CSRF token needed — it's a read, not a state change)
- Returns only the profile today; no `memberships` field. The `Membership` model exists since FD-012, but adding it to this response isn't part of any assigned task yet — don't add an empty placeholder array speculatively; extend this once a task explicitly calls for it.

**`POST /organizations` specifics:**
- Requires a valid session + CSRF token (state-changing)
- Request: `{"name": "...", ...optional: email/phone/address/currency/timezone/date_format}` — only `name` is required; a non-null `logo` is refused with `422` (logo links are retired - upload the image with `POST /organizations/{id}/logo` afterwards) (Section 35 open decision #1, resolved with the user); `currency`/`timezone` default to `USD`/`UTC` if omitted
- Unknown/extra fields (e.g. `role`, `user_id`, `organization_id`) are rejected with `422`, not silently dropped — there's no way to specify a different owner or inject a role
- `slug` is auto-generated from `name` (collision-handled with `-2`, `-3`, ... suffixes) — not accepted in the request
- The `Organization` row and the creator's `Membership(role=owner)` row commit together in one transaction; a failure on either leaves neither persisted
- A user may create at most `MAX_ORGANIZATIONS_PER_USER` organizations (default **5**, a product decision). Only organizations the user created count (`organizations.created_by_user_id`) — never ones joined through an invitation or where the user was later made Owner. The next one is refused with `403 ORGANIZATION_LIMIT_REACHED`, `details: {"limit": 5}`. The check locks the creator's own `users` row, so concurrent requests can't slip past it
- `PATCH /organizations/{id}` now exists (see "Settings" above); there's still no separate `GET /organizations/{id}` - each membership in `GET /organizations` already carries its organization.

**`GET /organizations` specifics (FD-014):**
- Requires a valid session (no CSRF token — it's a read)
- Lists only the caller's *own* memberships, each with the organization's public data, the caller's `role` in it, `status`, and `joined_at` — scoped by `g.current_user`, never by a client-supplied `user_id`/`org_id`, so there's no cross-tenant surface by construction
- A membership with status `inactive`/`suspended` still appears (with that status shown), rather than being silently filtered out — mirrors FR-009's "deactivation never deletes historical visibility," applied to membership here. This endpoint doesn't grant *access* to anything; once FD-015 (RBAC) builds org-scoped read/write endpoints, those must check `status == active` themselves — a non-active membership showing up in this list is not the same as it granting access elsewhere
- Listing the *members of* an organization is `GET /organizations/{id}/members` (see "Settings" above), gated by `MEMBERSHIP_MANAGE`

**Registration (`POST /auth/register`) specifics:**
- Request: `{"email": "..."}` only. The name and password are set at `POST /auth/verify-email` — `password` is 8–128 characters, no forced complexity rules (follows NIST 800-63B rather than inventing a policy the spec doesn't specify)
- Email is normalized (trimmed, lowercased) before uniqueness is checked or stored
- Always `202` with the same "check your email" body and no data, whether or not the address already has an account (no `409` any more - see "Email verification" above); the account is created by `POST /auth/verify-email`, where the database's unique constraint still decides a race between two confirmations
- Response never includes `password_hash`

**Login (`POST /auth/login`) specifics:**
- Request: `{"email": "...", "password": "..."}`
- Wrong password and unknown email return the **identical** `401 INVALID_CREDENTIALS` response — including response *timing*: the Argon2 verification always runs (against a fixed dummy hash when no account matches), so a non-existent email can't be distinguished from a wrong password by how long the request takes
- Account status (`inactive`/`suspended`) is only revealed with a specific `403 ACCOUNT_<STATUS>` once credentials are already proven correct — not before, to avoid leaking account state to a guessing attacker

See `backend/openapi.yaml` for the full machine-readable contract.
