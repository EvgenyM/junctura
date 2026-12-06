#!/usr/bin/env bash
set -euo pipefail

: "${DJANGO_ADMIN_USER:?DJANGO_ADMIN_USER must be set (see env/secrets.env)}"
: "${DJANGO_ADMIN_PASSWORD:?DJANGO_ADMIN_PASSWORD must be set (see env/secrets.env)}"
: "${DJANGO_ADMIN_EMAIL:=admin@junctura.local}"

echo "Running Django migrations..."
python manage.py migrate --noinput

echo "Ensuring superuser '${DJANGO_ADMIN_USER}' exists and password is in sync..."
python manage.py shell <<'PY'
import os
from django.contrib.auth import get_user_model

User = get_user_model()
username = os.environ["DJANGO_ADMIN_USER"]
email = os.environ["DJANGO_ADMIN_EMAIL"]
password = os.environ["DJANGO_ADMIN_PASSWORD"]

user, created = User.objects.get_or_create(
    username=username,
    defaults={"email": email, "is_staff": True, "is_superuser": True},
)
changed = created
if not created:
    if user.email != email:
        user.email = email
        changed = True
    if not user.is_staff:
        user.is_staff = True
        changed = True
    if not user.is_superuser:
        user.is_superuser = True
        changed = True
if not user.check_password(password):
    user.set_password(password)
    changed = True
if changed:
    user.save()
    print(f"Superuser {'created' if created else 'updated'}: {username}")
else:
    print(f"Superuser up to date: {username}")
PY

echo "Starting result consumer in background..."
python manage.py consume_results &

echo "Starting gunicorn..."
exec gunicorn junctura.wsgi:application \
    --bind 0.0.0.0:8000 \
    --workers 2 \
    --threads 2 \
    --timeout 120 \
    --access-logfile - \
    --error-logfile -
