#!/usr/bin/env bash
# Build command for Linux hosting (Render, Railway, VPS).
set -o errexit

pip install -r requirements.txt
python manage.py collectstatic --noinput
python manage.py migrate --noinput
python manage.py seed_departments

# Creates the admin from ADMIN_EMAIL / ADMIN_PASSWORD (skipped if not set)
python manage.py ensure_admin
