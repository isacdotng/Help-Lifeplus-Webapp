"""Only connects to an explicitly supplied disposable PostgreSQL test database."""
import os

from django.core.exceptions import ImproperlyConfigured

from .test_settings import *  # noqa: F403,F401

if not os.environ.get('HLP_TEST_PG_PORT'):
    raise ImproperlyConfigured('HLP_TEST_PG_PORT is required for isolated PostgreSQL tests')

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.postgresql',
        'HOST': '127.0.0.1',
        'PORT': int(os.environ['HLP_TEST_PG_PORT']),
        'NAME': 'postgres',
        'USER': os.environ.get('HLP_TEST_PG_USER', ''),
        'TEST': {'NAME': 'test_help_lifeplus'},
        'OPTIONS': {'options': '-c lock_timeout=10000 -c statement_timeout=30000'},
    }
}
