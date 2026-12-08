"""Fresh-process checks catch optional-app imports hidden by Django's app cache."""
import os
import subprocess
import sys

from django.conf import settings
from django.test import SimpleTestCase


class PluginInstallationTests(SimpleTestCase):
    def test_environment_overrides_host_and_plugin_settings(self):
        env = {
            **os.environ,
            'DATABASE_URL': '',
            'DJANGO_DEBUG': 'True',
            'ALLOWED_HOSTS': 'example.test,localhost',
            'CSRF_TRUSTED_ORIGINS': 'https://example.test,https://www.example.test',
            'HELP_LIFEPLUS_CONTRIBUTION_AMOUNT': '25.00',
            'HELP_LIFEPLUS_CURRENCY': 'NGN',
            'HELP_LIFEPLUS_NOTIFICATION_HANDLER': 'example.notify',
            'HELP_LIFEPLUS_PAYMENT_HANDLER': '',
            'HELP_LIFEPLUS_CONTRIBUTION_VERIFICATION_HANDLER': '',
        }
        code = '''
from help_lifeplus.settings import ALLOWED_HOSTS, CSRF_TRUSTED_ORIGINS, HELP_LIFEPLUS
assert ALLOWED_HOSTS == ['example.test', 'localhost']
assert CSRF_TRUSTED_ORIGINS == ['https://example.test', 'https://www.example.test']
assert HELP_LIFEPLUS['CONTRIBUTION_AMOUNT'] == '25.00'
assert HELP_LIFEPLUS['CURRENCY'] == 'NGN'
assert HELP_LIFEPLUS['NOTIFICATION_HANDLER'] == 'example.notify'
assert HELP_LIFEPLUS['PAYMENT_HANDLER'] is None
assert HELP_LIFEPLUS['CONTRIBUTION_VERIFICATION_HANDLER'] is None
'''
        result = subprocess.run(
            [sys.executable, '-c', code], cwd=settings.BASE_DIR,
            env=env, text=True, capture_output=True, timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_database_url_port_is_used(self):
        code = 'from help_lifeplus.settings import DATABASES; print(DATABASES["default"]["PORT"])'
        for url, expected_port in (
            ('postgresql://user:password@localhost:55439/example', '55439'),
            ('postgresql://user:password@localhost/example', '5432'),
        ):
            with self.subTest(url=url):
                env = {**os.environ, 'DATABASE_URL': url, 'DJANGO_DEBUG': 'True'}
                result = subprocess.run([sys.executable, '-c', code], cwd=settings.BASE_DIR,
                                        env=env, text=True, capture_output=True, timeout=60)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.strip(), expected_port)

    def test_debug_postgres_uses_committed_static_assets(self):
        env = {**os.environ, 'DATABASE_URL': 'postgresql://user@localhost/example', 'DJANGO_DEBUG': 'True'}
        code = 'from help_lifeplus.settings import BASE_DIR, STATICFILES_DIRS; assert str(BASE_DIR / "staticfiles") in STATICFILES_DIRS'
        result = subprocess.run([sys.executable, '-c', code], cwd=settings.BASE_DIR,
                                env=env, text=True, capture_output=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)

    def run_isolated(self, code, *, enabled):
        env = {**os.environ, 'DATABASE_URL': '', 'DJANGO_DEBUG': 'True',
               'DJANGO_SETTINGS_MODULE': 'help_lifeplus.settings',
               'HELP_LIFEPLUS_ENABLED': str(enabled),
               'HELP_LIFEPLUS_CONTRIBUTION_AMOUNT': '25.00'}
        isolated_code = (
            "from django.conf import settings\n"
            "settings.DATABASES['default']['NAME'] = ':memory:'\n"
            + code
        )
        result = subprocess.run([sys.executable, '-c', isolated_code], cwd=settings.BASE_DIR,
                                env=env, text=True, capture_output=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_host_runs_with_plugin_imports_unavailable(self):
        self.run_isolated('''
import sys
from importlib.abc import MetaPathFinder
class BlockPlugin(MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.startswith('apps.hlp_'):
            raise ModuleNotFoundError(fullname)
sys.meta_path.insert(0, BlockPlugin())
import django
django.setup()
from django.core.management import call_command
from django.urls import resolve, Resolver404, reverse
from django.test import Client
from accounts.views import get_help_lifeplus_dashboard_data, get_help_lifeplus_management_data
call_command('check', verbosity=0)
call_command('migrate', interactive=False, verbosity=0)
assert get_help_lifeplus_dashboard_data(None) is None
assert get_help_lifeplus_management_data() is None
for path in ('/help-lifeplus/', '/api/v1/help-lifeplus/ledgers/', '/help-lifeplus/reports/ledgers/'):
    try:
        resolve(path)
    except Resolver404:
        pass
    else:
        raise AssertionError(path)
response = Client().get(reverse('login'), HTTP_HOST='localhost')
assert response.status_code == 200, response.status_code
''', enabled=False)

    def test_fresh_install_applies_committed_host_and_plugin_migrations(self):
        self.run_isolated('''
import django
django.setup()
from django.core.management import call_command
from django.db import connection
call_command('migrate', interactive=False, verbosity=0)
call_command('makemigrations', check=True, dry_run=True, verbosity=0)
expected = {'accounts_user', 'members_member', 'audit_auditlog', 'hlp_stage', 'hlp_ledger',
            'hlp_contribution', 'hlp_payout', 'hlp_workflow_lock', 'hlp_notification_delivery'}
assert expected.issubset(set(connection.introspection.table_names()))
''', enabled=True)
