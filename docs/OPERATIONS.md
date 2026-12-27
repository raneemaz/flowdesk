# Operating FlowDesk

How to deploy, watch, back up, restore and roll back FlowDesk. Hosting
is Render (API, worker, scheduler, PostgreSQL, Redis) and Vercel
(frontend), per spec §17 and open decision #13. Setup, run and test
steps live in the READMEs; this file covers production.

Nothing here has been run against a real production or staging
environment yet. Commands marked **checked locally** were run on a
development machine; everything else is the intended procedure.

## 1. What runs where

| Service | What it is | Start command |
| --- | --- | --- |
| API | `backend/Dockerfile`: gunicorn, 2 workers | the Dockerfile's `CMD` |
| AI worker | Celery, both AI queues | `celery -A app.celery_app.celery_app worker -Q ai_interactive,ai_scheduled --concurrency=2 --loglevel=info` |
| Scheduler | Celery Beat: the hourly weekly-report sweep and the hourly reminder sweep (both on `ai_scheduled`) | `celery -A app.celery_app.celery_app beat --loglevel=info` |
| PostgreSQL | Render managed Postgres | |
| Redis | Render Key Value (Redis-compatible): sessions, rate limits, AI limits, Celery broker | |
| Frontend | Vercel, root `frontend/`, `npm run build`, output `dist/` | |

- Run **exactly one** Beat. Two would queue every weekly report twice.
  The reports are protected against that (a lock per organization and
  week), and reminders are sent once per recipient and key, but it
  wastes work.
- The worker and Beat use the same Docker image as the API, with the
  start command above, as Render Background Workers.
- Put the API, worker, Postgres and Redis in the **same region** and
  connect with internal URLs. Every request makes several database and
  Redis round trips.

## 2. Configuration

Every setting is listed, with its meaning, in `.env.example`. In
production the API refuses to start without `FLASK_SECRET_KEY`,
`DATABASE_URL`, `SMTP_HOST`, `REDIS_URL`, `FRONTEND_ORIGIN`,
`TURNSTILE_SECRET`, `TURNSTILE_HOSTNAMES` and a separate
`TURNSTILE_CHALLENGE_SECRET`, and with email verification switched off.

Production-specific values:

- `FLASK_ENV=production`
- `SESSION_COOKIE_SAMESITE=None` and `SESSION_COOKIE_SECURE=true`: the
  frontend and API are on different sites, and the session cookie must
  travel between them.
- `TRUSTED_PROXY_HOPS=1` behind Render, `2` with Cloudflare in front
  (plus `TRUSTED_PROXY_SECRET`). Never higher than the real number of
  proxies.
- `CELERY_BROKER_URL` and `CELERY_RESULT_BACKEND`: the internal Redis
  URL.
- `LOG_FORMAT` defaults to `json` in production.
- `SENTRY_DSN` (API and worker) and `VITE_SENTRY_DSN` (frontend build):
  see section 6.
- Frontend: `VITE_API_BASE_URL=https://<api host>/api/v1`, plus the
  Turnstile site keys.

## 3. Deploying

1. Merge to `main`. CI runs the backend and frontend checks; Render and
   Vercel deploy from their own GitHub integrations.
2. **Pre-deploy command** on the API service:
   `flask --app wsgi db upgrade`. It runs once per deploy, before the
   new version takes traffic. If it fails, the deploy stops and the old
   version keeps serving.
3. **Health check path:** `/api/v1/health/ready`. It answers 200 only
   when PostgreSQL and Redis both respond, otherwise 503 naming the
   one that didn't. `/api/v1/health` is the liveness check: 200 as long
   as the process responds.
4. Redeploy the worker and scheduler with the same commit as the API.
   An old worker reading jobs queued by a new API is how payload
   changes break.
5. After the deploy, check: `GET /api/v1/health/ready` answers 200, a
   login works, and the error tracker shows no new issues.

### Migrations

- Each migration is reviewed for being additive (new tables, columns,
  indexes) before merge. A destructive one (drop, rename, type change)
  needs a two-step release: ship code that works with both shapes,
  migrate, then remove the old shape in a later release.
- To check what will run: `flask --app wsgi db upgrade --sql` prints the
  SQL without applying it.

## 4. Rolling back

| What | How |
| --- | --- |
| API, worker, scheduler | Render dashboard → service → Deploys → pick the previous deploy → *Rollback*. Do all three. |
| Frontend | Vercel dashboard → Deployments → previous deployment → *Promote to Production* (instant). |
| A migration | `flask --app wsgi db downgrade -1` (one step) or `db downgrade <revision>`, run from a Render shell **before** rolling the code back. |

- Downgrade only when the newer code can't run on the older schema.
  Code rolled back over an additive migration usually runs fine, and
  leaving the schema alone is safer.
- A downgrade that drops a column or table destroys that data. Take a
  backup first (section 5).
- Downgrades that drop a PostgreSQL enum need the enum dropped
  explicitly; the migrations that create enums do this in their
  `downgrade()`.

## 5. Backups and restore

### What exists

- **Render managed backups** (paid Postgres plans): daily snapshots
  with point-in-time recovery, restorable to a *new* database from the
  dashboard. The free plan has no backups and expires; don't keep
  customer data on it.
- **Manual dumps**: `backend/scripts/backup_db.sh` (gzipped `pg_dump`,
  timestamped) and `backend/scripts/restore_db.sh` (shows the target
  host with the password hidden and asks for `yes` before writing).
  Use them before risky migrations and for off-platform copies.

Recovery targets (how much data may be lost, how long recovery may
take) haven't been decided. They decide the backup plan and frequency,
so set them before launch.

### Restore procedure

Always restore into a **new, empty database**, never over the live
one:

1. Create a new database (Render: *Restore* from a backup creates one;
   for a dump, create an empty Postgres instance).
2. For a dump: `DATABASE_URL=<new database> ./scripts/restore_db.sh backups/flowdesk-<timestamp>.sql.gz`
3. Check it: `flask --app wsgi db current` shows the expected revision,
   and the row counts of `organizations`, `users`, `invoices` and
   `payments` match what you expect.
4. Point the API, worker and scheduler `DATABASE_URL` at the new
   database and redeploy them.
5. Sessions live in Redis and survive. Everyone stays signed in unless
   Redis was lost too.

### Restore drill

Run one before launch and then quarterly: restore the latest backup
into a scratch database, run step 3, and record the date, the backup's
age, the row counts and how long it took. The first local drill is
recorded in `docs/audit/REMEDIATION-LOG.md` (F-06). It was a
schema-level dump and restore, because the development database user
can't create databases. A full restore into a fresh database still has
to be done on staging.

## 6. Logs, request IDs and error tracking

- **Request IDs:** every API response has an `X-Request-ID` header.
  The same ID is on every log line written while the request ran, on
  the gunicorn access line, and on the worker's log lines for any job
  the request queued. When a user reports a problem, ask for the time
  and what they did, find the request in the logs, and follow its ID.
- **Log format:** JSON lines in production (`LOG_FORMAT=json`), with
  `time`, `level`, `logger`, `message`, `request_id` and, for errors,
  `exception`. Logs carry IDs, not email addresses.
- **Error tracking (Sentry):** create one project for the API and
  worker and one for the frontend, then set `SENTRY_DSN` on the API and
  worker and `VITE_SENTRY_DSN` on the frontend build. Without them
  nothing is sent. Reports carry the request ID, the user ID and the
  organization ID. They carry no cookies, request bodies, query
  strings, IP addresses or email addresses (`app/observability.py`,
  `frontend/src/lib/errorTracking.ts`).
- **Alerts to set up** once the accounts exist (not done yet):
  - Sentry: alert on every new issue, and on more than 10 events in 5
    minutes.
  - Render: notify on failed deploys and failed health checks for the
    API, worker and scheduler.
  - Uptime monitor (e.g. Better Stack, UptimeRobot): `GET
    /api/v1/health/ready` every minute, alert after 2 failures.

## 7. Background jobs

- The worker acknowledges a job only after it finishes. If a worker
  dies mid-job, Redis hands the job to another worker after
  `CELERY_VISIBILITY_TIMEOUT_SECONDS` (default 3600). That setting must
  be longer than the longest job; the worker refuses to start
  otherwise. Every job is safe to receive twice: an AI job runs only
  from `queued`, and a weekly report holds a lock per organization and
  week.
- A queued AI job that waits longer than `AI_JOB_MAX_QUEUE_SECONDS` is
  marked expired instead of running late. If users see "The AI request
  waited too long to start", the worker is down or overloaded.
- To see the queue: `redis-cli -u $REDIS_URL llen ai_interactive`
  (and `ai_scheduled`).

## 8. Rotating secrets

| Secret | Effect of rotating | Steps |
| --- | --- | --- |
| `FLASK_SECRET_KEY` | Outstanding verification and reset links stop working (a new one is issued on request). Sign-in throttling counters, and the markers that keep sessions ended in the last hour from coming back, are forgotten: rotate right after a password-related incident has settled, not during it. Sessions themselves are unaffected. | Set the new value on the API and worker, redeploy both. |
| Database password | Connections fail until every service has the new URL. | Rotate in Render, update `DATABASE_URL` on API, worker and scheduler, redeploy. |
| `SMTP_PASSWORD` | Emails fail until updated. | Update, redeploy the API. |
| `ANTHROPIC_API_KEY` | AI requests fail until updated. | Create the new key, update API and worker, redeploy, then revoke the old key. |
| Turnstile secrets | Sign-up and login checks fail until frontend site key and backend secret match. | Rotate in Cloudflare, update both, redeploy both. |
| `SENTRY_DSN` | Reports stop until updated. | Update, redeploy. |

Rotate immediately if a secret may have leaked (committed, pasted,
logged), and revoke the old value at the provider.

## 9. Incident checklist

1. **Confirm and size it:** `GET /api/v1/health/ready`, Sentry, Render
   service status. Which users, which feature, since when?
2. **Find the change:** the most recent deploy, migration or
   configuration change. If the timing matches, roll it back first
   (section 4) and investigate afterwards.
3. **Dependencies:** a 503 from `/health/ready` names the failing one.
   Check its Render status page and metrics (connections, memory,
   disk).
4. **Follow a failing request:** take the `X-Request-ID` from the
   browser's network tab, a Sentry event or a log line, and search
   the logs for it.
5. **Data issue:** stop writes if needed (scale the worker to 0 for AI
   problems). Don't fix data by hand without a backup taken first.
6. **Security issue** (leaked secret, cross-tenant data seen): rotate
   the secret (section 8), revoke sessions if needed by flushing the
   session keys in Redis, and record what was exposed and to whom.
   Tell the owner, who decides on notifying customers.
7. **Afterwards:** write down the timeline, the cause and the follow-up
   in the remediation or incident log.
