# Enterprise Incident Management (IT Service Desk)

A production-ready Django incident-management platform built with PostgreSQL/Supabase support, role-based access control, SLA tracking and escalation rules, controlled file attachments, email notifications, and live aggregation dashboards.

## Key Features

- **Responsive Incident Dashboard & Queue** (`/`): Live KPI strip, 14-day created vs resolved volume bar chart, SLA health donut ring and breakdown, service distribution, status breakdown, recent activity timeline, and full search/filter/sort/paginated operational queue.
- **Performance & SLA Analytics** (`/performance/`): PostgreSQL-aggregated dashboards (`GROUP BY`, `COUNT`, `AVG`, `TruncDate`, duration expressions) over 7/14/30/90-day windows, per-priority SLA compliance, MTTR, acknowledgment time, support-team throughput, and agent workload utilization.
- **Teams & Workload Console** (`/teams/`): Service-based routing matrix, active team backlogs, and per-agent capacity bars.
- **Role-Based Access Control**:
  - **End User**: Sees and manages only their own reported incidents (public comments/attachments only; can reopen resolved tickets with a reason).
  - **Agent**: Works assigned tickets, unassigned tickets in their team, and unrouted triage tickets; cannot view or mutate tickets owned by other teams/agents.
  - **Team Lead**: Manages and reassigns tickets across their support team (or routes to another team) and monitors team workload.
  - **Admin**: Full access to all incidents, performance analytics, and `/admin/` (Django Admin strictly blocks all non-`ADMIN` roles, even if `is_superuser=True`).
- **Complete Incident Lifecycle**:
  - Valid status transitions across `NEW`, `TRIAGED`, `IN_PROGRESS`, `PENDING_USER`, `RESOLVED`, and `CLOSED`.
  - Requires a non-empty resolution note before resolving.
  - Requires `RESOLVED` status before closing (direct `NEW -> CLOSED` is rejected).
  - Supports reopening `RESOLVED` or `CLOSED` tickets with a reason and reopen counter.
  - Plain status updates cannot resolve, close, or reopen a ticket; those always go through their dedicated actions.
  - Auto-assignment skips agents at their `max_active_tickets` limit; if the whole team is full, the ticket waits unassigned in the team queue.
  - Automatic ticket keys (`INC-0001`), timestamps (`created_at`, `assigned_at`, `acknowledged_at`, `resolved_at`, `closed_at`, `reopened_at`), service-based team routing, least-loaded agent assignment, and immutable `AuditLog` entries.
- **SLA & Escalations**: Priority-based `SLAPolicy` targets, live response/resolution deadlines, `ON_TRACK` / `AT_RISK` / `BREACHED` / `MET` / `MISSED` states, idempotent `EscalationRule` engine, manual escalation with optional priority promotion, and `python manage.py check_sla_escalations`.
- **SLA Clock**: The resolution clock pauses in `PENDING_USER` and while a ticket is resolved. A public reply from the reporter returns a pending ticket to `IN_PROGRESS`. Changing the priority of an open ticket recalculates its deadlines from its creation time, excluding paused time.
- **Controlled Attachments**: Allowlisted extensions/MIME types + magic-byte checks (`.svg`, `.html`, `.exe`, etc. blocked), size/count limits, UUID storage outside `static/`, authenticated downloads with `Content-Disposition: attachment` and `X-Content-Type-Options: nosniff`, and internal staff-only attachments.
- **Email Notifications**: Plain-text + HTML emails with `NotificationLog` tracking for creation, assignment, public comments, internal comments (strictly excluding reporters), status changes, resolution, closure, reopening, and escalations.
- **Authentication & Session Security**: Public signup creates only `END_USER` accounts requiring email activation (single-use token), resend activation (non-enumerating), inactive/suspended account handling, `ActiveUserRequiredMiddleware` immediate session revocation, password reset & change flows, confirmed email changes, database-backed sessions (`HttpOnly`, `SameSite=Lax`, `Secure` in prod), CSRF protection, HSTS, proxy SSL trust, and hardened headers.

## Local Setup (SQLite fallback)

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

python manage.py migrate
python manage.py seed_service_desk
python manage.py runserver
```

## Local PostgreSQL Setup

```bash
podman run -d --replace --name incident-postgres \
  -e POSTGRES_DB=incident_management \
  -e POSTGRES_USER=incident_app \
  -e POSTGRES_PASSWORD=incident_app_password \
  -p 5432:5432 \
  -v incident_postgres_data:/var/lib/postgresql/data \
  docker.io/library/postgres:17-alpine

export DB_ENGINE=postgresql
export POSTGRES_DB=incident_management
export POSTGRES_USER=incident_app
export POSTGRES_PASSWORD=incident_app_password
export DB_HOST=127.0.0.1
export DB_PORT=5432

python manage.py migrate
python manage.py seed_service_desk
python manage.py runserver
```

## Production Deployment (Supabase PostgreSQL + Render)

Configured via `render.yaml` and `Procfile`:

- **Build command**: `pip install -r requirements.txt && python manage.py collectstatic --noinput && python manage.py migrate && python manage.py seed_service_desk`
- **Start command**: `gunicorn config.wsgi:application --bind 0.0.0.0:$PORT --workers 2 --threads 4 --timeout 60 --access-logfile - --error-logfile -`
- **Health check**: `/healthz/` (verifies database connectivity with `SELECT 1`, returns JSON 200/503, and is exempt from HTTPS redirects).

Required Render environment variables:

- `DATABASE_URL` — Supabase PostgreSQL connection string (SSL and PgBouncer pooler `DISABLE_SERVER_SIDE_CURSORS=True` / `CONN_MAX_AGE=0` auto-configured on port `6543` / `pooler.supabase.com`).
- `DJANGO_SECRET_KEY` — auto-generated by `render.yaml`.
- `DJANGO_DEBUG=false`
- `DJANGO_ALLOWED_HOSTS` — your custom domain(s) (`RENDER_EXTERNAL_HOSTNAME` is added automatically).
- `DJANGO_CSRF_TRUSTED_ORIGINS` — e.g. `https://your-service.onrender.com` (`RENDER_EXTERNAL_HOSTNAME` is added automatically).
- `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_USE_TLS`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `DEFAULT_FROM_EMAIL` — SMTP credentials for activation, password reset, and incident emails.

Optional scheduled Render Cron Job for automatic SLA breach checks and escalation rules:

```bash
python manage.py check_sla_escalations
```

## Verification Commands

```bash
python manage.py makemigrations --check --dry-run
python manage.py check
python manage.py check --deploy
python manage.py test
python manage.py collectstatic --noinput
python manage.py check_sla_escalations --dry-run
```
