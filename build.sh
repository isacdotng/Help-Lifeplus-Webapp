#!/usr/bin/env bash
set -o errexit

# Install dependencies
pip install -r requirements.txt

# Create a local database if DATABASE_URL is not set
# if [ -z "$DATABASE_URL" ]; then
#     echo "No DATABASE_URL set, using SQLite"
# fi



# No need to copy files from app directories since static is in the root

# Collect static files
echo "Collecting static files..."
python manage.py collectstatic --no-input

# Apply the committed migration graph. Migration files are source code and
# must be reviewed and committed before deployment, never generated at build
# time.
echo "Running migrations..."
DATABASE_URL="${DATABASE_URL_DIRECT:-${DATABASE_URL:-}}" python manage.py migrate --noinput

# Sync the django.contrib.sites row (pk=SITE_ID) to this deployment's domain so
# herald builds correct absolute links in reminder emails. Idempotent; override
# the domain with the SITE_DOMAIN env var (see help_lifeplus/settings.py).
echo "Syncing site domain..."
python manage.py shell -c "from django.conf import settings; from django.contrib.sites.models import Site; Site.objects.update_or_create(pk=settings.SITE_ID, defaults={'domain': settings.SITE_DOMAIN, 'name': settings.SITE_NAME})"

# Create superuser if needed (optional)
# if [ -n "$DJANGO_SUPERUSER_USERNAME" ] && [ -n "$DJANGO_SUPERUSER_PASSWORD" ] && [ -n "$DJANGO_SUPERUSER_EMAIL" ]; then
#     echo "Creating superuser..."
#     python manage.py createsuperuser --noinput --first_name "Admin" --last_name "User"
# fi
# echo "Build completed successfully!"
