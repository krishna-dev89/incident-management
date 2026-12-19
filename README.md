<h1 align="center">IT Service Desk · Incident Management</h1>

<p align="center">
  An enterprise incident-management platform with role-based access, SLA tracking and escalation,<br>
  live analytics, and private attachment storage. Built with Django 6 and PostgreSQL.
</p>

<p align="center">
  <img alt="Python" src="https://img.shields.io/badge/python-3.12%2B-3776AB?logo=python&logoColor=white">
  <img alt="Django" src="https://img.shields.io/badge/django-6.1-092E20?logo=django&logoColor=white">
  <img alt="PostgreSQL" src="https://img.shields.io/badge/postgresql-17-4169E1?logo=postgresql&logoColor=white">
  <img alt="Tests" src="https://img.shields.io/badge/tests-47%20passing-2ea44f">
  <img alt="Deploy" src="https://img.shields.io/badge/deploy-Render%20%2B%20Supabase-46E3B7">
</p>

<p align="center">
  <img src="docs/screenshots/dashboard.png" alt="Incident dashboard with KPI strip, volume chart, SLA health ring, and service distribution" width="900">
</p>

> Screenshots show demo data generated for this README.

---

## Contents

- [Features](#features)
- [Tour](#tour)
- [Roles and permissions](#roles-and-permissions)
- [Incident lifecycle](#incident-lifecycle)
- [SLA and escalations](#sla-and-escalations)
- [Quick start](#quick-start)
- [Configuration](#configuration)
- [Attachment storage](#attachment-storage)
- [Deployment](#deployment)
- [Testing and verification](#testing-and-verification)
- [Project layout](#project-layout)

## Features

| | |
|---|---|
| **Live dashboard** | KPI strip, 14-day created-vs-resolved chart, SLA health ring, service and status breakdowns, recent activity, and a searchable, filterable, sortable queue. |
| **SLA engine** | Priority-based response and resolution targets with `On track`, `At risk`, `Breached`, `Met` and `Missed` states. The clock pauses while the ticket waits on the user. |
| **Escalation rules** | Idempotent rules (at-risk, response breach, resolution breach, unassigned too long) plus manual escalation with optional priority bump. |
| **Smart routing** | Services map to support teams. New tickets go to the least-loaded agent and skip anyone at their `max_active_tickets` cap. |
| **RBAC** | End user, agent, team lead and admin, each limited to the tickets they should see. Django Admin is admin-role only, even for superusers. |
| **Analytics** | PostgreSQL-aggregated MTTR, acknowledgment time, per-priority compliance, team throughput and agent utilization over 7/14/30/90 days. |
| **Secure attachments** | Extension, MIME and magic-byte checks. Files go to a private S3-compatible bucket and download only through an authenticated view. |
| **Notifications** | HTML and plain-text emails with a `NotificationLog`. Internal notes never reach the reporter. |
| **Audit trail** | Every status, assignment, comment and escalation is recorded in an immutable `AuditLog`. |
| **Hardened auth** | Email activation, non-enumerating resend, confirmed email changes, instant session revocation for deactivated users, CSRF, HSTS and secure cookies. |

## Tour

### Operational queue

Filter by status, priority, service, team, assignee or SLA state. Each row shows its live SLA countdown, and paused clocks are labelled.

<p align="center">
  <img src="docs/screenshots/queue.png" alt="Operational queue with filters and live SLA countdowns" width="900">
</p>

### Incident detail

Everything for one ticket on one page: dual SLA clocks, attachments, public replies and internal notes, workflow actions, routing, escalation and the full audit trail.

<p align="center">
  <img src="docs/screenshots/incident-detail.png" alt="Incident detail page with SLA clocks, comments, workflow actions and audit trail" width="900">
</p>

### Performance and SLA analytics

Aggregation runs in the database (`GROUP BY`, `COUNT`, `AVG`, `TruncDate`), so the dashboard stays fast as history grows.

<p align="center">
  <img src="docs/screenshots/performance.png" alt="Performance dashboard with volume trend, priority SLA compliance, team and agent tables" width="900">
</p>

### Teams and workload

See each team's backlog and every agent's capacity, plus the service-to-team routing matrix that drives auto-assignment.

<p align="center">
  <img src="docs/screenshots/teams.png" alt="Teams and agent workload console with service routing matrix" width="900">
</p>

### Responsive and secure sign-in

<table>
  <tr>
    <td align="center" width="62%"><img src="docs/screenshots/login.png" alt="Sign in page"></td>
    <td align="center" width="38%"><img src="docs/screenshots/mobile.png" alt="Dashboard on a phone-sized screen"></td>
  </tr>
</table>

## Roles and permissions

| Role | Can see | Can do |
|---|---|---|
| **End user** | Own incidents only | Report, comment and attach publicly, reopen a resolved ticket with a reason |
| **Agent** | Assigned tickets, unassigned tickets in their team, unrouted triage | Work, comment (incl. internal), resolve; cannot touch other teams' tickets |
| **Team lead** | Their team's tickets and workload | Everything an agent can, plus reassign and route across teams |
| **Admin** | All incidents and analytics | Full access, including `/admin/` |

## Incident lifecycle

```text
NEW ──▶ TRIAGED ──▶ IN_PROGRESS ◀──▶ PENDING_USER      (status updates)
 └─────────────────────▲                                 NEW can skip TRIAGED

TRIAGED / IN_PROGRESS / PENDING_USER ──▶ RESOLVED        (Resolve action, note required)
RESOLVED ──▶ CLOSED                                      (Close action)
RESOLVED / CLOSED ──▶ reopened                           (Reopen action, reason required)
```

- Resolving requires a non-empty resolution note.
- Closing requires `RESOLVED` first, so `NEW → CLOSED` is rejected.
- Plain status updates can't resolve, close or reopen. Those go through their own actions.
- Reopening records a reason and bumps a reopen counter.
- Tickets get keys like `INC-0042` and timestamps for assignment, acknowledgment, resolution, closure and reopening.

## SLA and escalations

Default targets, editable in Django Admin:

| Priority | Response | Resolution |
|---|---|---|
| Critical | 15 min | 4 h |
| High | 1 h | 8 h |
| Medium | 4 h | 24 h |
| Low | 8 h | 72 h |

- The resolution clock **pauses** in `PENDING_USER` and while a ticket is resolved. A reply from the reporter returns the ticket to `IN_PROGRESS`.
- Changing the priority of an open ticket recalculates deadlines from its creation time, excluding paused time.
- Escalation rules run via `python manage.py check_sla_escalations` and are safe to run repeatedly. A GitHub Actions workflow (`.github/workflows/sla-escalations.yml`) runs it every 15 minutes and can be triggered manually with a dry-run option.

## Quick start

Requires Python 3.12+. With no configuration the app uses SQLite.

```bash
git clone https://github.com/krishna-dev89/incident-management.git
cd incident-management

python -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt   # requirements.txt is enough if you won't run tests

python manage.py migrate
python manage.py seed_service_desk    # teams, services, SLA policies, escalation rules
```

Create your first admin. `createsuperuser` makes an `END_USER` by default, so promote it to the `ADMIN` role afterwards:

```bash
python manage.py createsuperuser
python manage.py shell -c "from accounts.models import User; u = User.objects.get(username='YOUR_USERNAME'); u.role = 'ADMIN'; u.save()"

python manage.py runserver
```

Open <http://127.0.0.1:8000>, sign in, then create agents and team leads in `/admin/` and assign them to a support team.

Emails print to the console until `EMAIL_HOST` is set.

### Using PostgreSQL locally

```bash
docker compose up -d        # or: podman compose up -d

export DB_ENGINE=postgresql
export POSTGRES_DB=incident_management POSTGRES_USER=incident_app
export POSTGRES_PASSWORD=incident_app_password DB_HOST=127.0.0.1 DB_PORT=5432

python manage.py migrate && python manage.py seed_service_desk
```

## Configuration

Copy `.env.example` and adjust. The important settings:

| Variable | Purpose |
|---|---|
| `DJANGO_SECRET_KEY` | Required in production. |
| `DJANGO_DEBUG` | `false` in production. |
| `DJANGO_ALLOWED_HOSTS`, `DJANGO_CSRF_TRUSTED_ORIGINS` | Your domain(s). |
| `DATABASE_URL` | Hosted PostgreSQL such as Supabase. The pooler on port `6543` is detected and configured automatically. |
| `REQUIRE_ACCOUNT_ACTIVATION` | Require email activation on signup (default `true`). |
| `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `DEFAULT_FROM_EMAIL` | SMTP for activation, reset and incident emails. |
| `MAX_ATTACHMENT_SIZE_MB`, `MAX_ATTACHMENTS_PER_INCIDENT` | Upload limits (default 5 MB and 10). |
| `ATTACHMENT_S3_*` | Private bucket for attachments, see below. |

## Attachment storage

Locally, attachments are saved under `private_media/`. **In production use a bucket.** Render's filesystem is wiped on every deploy, and `python manage.py check --deploy` warns (`incidents.W001`) while local disk is in use.

Any private S3-compatible bucket works (Supabase Storage, AWS S3, Cloudflare R2, MinIO). For Supabase:

1. Create a **private** bucket in **Storage**, for example `incident-attachments`.
2. Under **Storage → Settings → S3 Connection**, note the endpoint and region and create an access key pair.
3. Set the variables:

| Variable | Value |
|---|---|
| `ATTACHMENT_S3_BUCKET` | Bucket name |
| `ATTACHMENT_S3_ENDPOINT_URL` | `https://<project-ref>.storage.supabase.co/storage/v1/s3` |
| `ATTACHMENT_S3_REGION` | Region from step 2 |
| `ATTACHMENT_S3_ACCESS_KEY_ID` / `ATTACHMENT_S3_SECRET_ACCESS_KEY` | Key pair from step 2 |

The app refuses to start if a bucket is set without both keys. Files are never reachable by URL. They stream through the authenticated download view, which keeps the per-incident and internal-attachment permission checks and sends `Content-Disposition: attachment` and `X-Content-Type-Options: nosniff`.

> Switching storage does not migrate existing files. Files already in `private_media/` become unreachable once a bucket is configured.

Blocked on purpose: `.svg`, `.html`, `.exe` and anything whose magic bytes don't match its extension.

## Deployment

`render.yaml` and `Procfile` configure a Render web service backed by Supabase PostgreSQL.

- **Build:** `pip install -r requirements.txt && python manage.py collectstatic --noinput && python manage.py migrate && python manage.py seed_service_desk`
- **Start:** `gunicorn config.wsgi:application --bind 0.0.0.0:$PORT --workers 2 --threads 4 --timeout 60`
- **Health check:** `/healthz/` runs `SELECT 1` and returns JSON `200` or `503`. It is exempt from HTTPS redirects.

Set `DATABASE_URL`, `DJANGO_ALLOWED_HOSTS`, `DJANGO_CSRF_TRUSTED_ORIGINS`, the SMTP variables and the `ATTACHMENT_S3_*` variables in the Render dashboard. `DJANGO_SECRET_KEY` is generated for you.

For automatic SLA checks, use the included GitHub Actions workflow (add a `DATABASE_URL` repository secret) or a Render Cron Job running `python manage.py check_sla_escalations`.

## Testing and verification

```bash
python manage.py test                              # 47 tests
python manage.py check
python manage.py check --deploy                    # reports incidents.W001 until a bucket is set
python manage.py makemigrations --check --dry-run
python manage.py check_sla_escalations --dry-run   # preview escalations without saving or emailing
```

Storage tests run against a mocked S3 bucket (`moto`), so no cloud credentials are needed.

## Project layout

```text
accounts/    custom user model, roles, support teams, signup, activation, email change
incidents/   models, lifecycle service layer, SLA engine, permissions, analytics, notifications, attachments
config/      settings, URLs, admin site, S3 storage backend
templates/   server-rendered UI and email templates
static/      CSS and JS (no build step)
```
