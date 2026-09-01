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

# Create initial migrations for apps without migrations
echo "Creating initial migrations for apps..."
python manage.py makemigrations accounts
python manage.py makemigrations members
python manage.py makemigrations savings
python manage.py makemigrations loans
python manage.py makemigrations mono
python manage.py makemigrations audit
python manage.py makemigrations reminders

# Run migrations with more verbose output and in a specific order
echo "Running migrations..."
python manage.py migrate auth --noinput
python manage.py migrate contenttypes --noinput
python manage.py migrate admin --noinput
python manage.py migrate sessions --noinput
python manage.py migrate sites --noinput
python manage.py migrate --noinput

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