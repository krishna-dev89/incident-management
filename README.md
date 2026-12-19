# Incident Management

A Django incident-management application for end users, agents, team leads, and administrators.

## Local PostgreSQL setup

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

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
python manage.py seed_support_teams
python manage.py runserver
```

Docker Compose is supported on systems that provide a Compose plugin:

```bash
POSTGRES_PASSWORD=incident_app_password podman compose up -d postgres
```

The local development password is `incident_app_password`. Use strong environment secrets in production.
