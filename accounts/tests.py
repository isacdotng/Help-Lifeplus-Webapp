from django.contrib.auth import get_user_model
from django.contrib.sites.shortcuts import get_current_site
from django.core import mail
from django.test import RequestFactory
from django.template.loader import render_to_string
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from decimal import Decimal

from members.tests import make_application, make_user
from members.models import Member, MembershipApplication
from savings.models import PaymentAccount, SavingsPlan, SavingsTransaction
from .models import SiteBranding, User as AccountsUser
from .email_context import get_email_branding
from .utils import detectUser, send_verification_email
from audit.services import log_action

User = get_user_model()


class EmailTemplateTests(TestCase):
    @override_settings(
        EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
        BRAND_PRIMARY_COLOR='#123456',
        BRAND_PRIMARY_DARK_COLOR='#102030',
        BRAND_ACCENT_COLOR='#e7b84b',
    )
    def test_account_emails_are_branded_multipart_and_link_to_the_right_action(self):
        user = make_user('email-template@example.com', first_name='Ada')
        request = RequestFactory().get('/')
        site_url = f'https://{get_current_site(request).domain}/'

        for template, route, button in (
            ('accounts/emails/account_verification_email.html', 'activate/', 'Verify email address'),
            ('accounts/emails/reset_password_email.html', 'reset_password_validate/', 'Reset password'),
        ):
            with self.subTest(template=template):
                self.assertTrue(send_verification_email(request, user, 'Account email', template))
                sent = mail.outbox[-1]
                html, mimetype = sent.alternatives[0]
                self.assertEqual(mimetype, 'text/html')
                self.assertIn('Hi Ada', html)
                self.assertIn(button, html)
                self.assertIn(f'{site_url}{route}', html)
                self.assertIn(f'{site_url}{route}', sent.body)
                self.assertNotIn('@media', sent.body)
                self.assertNotIn('<html', sent.body)
                self.assertIn(f'{site_url}static/assets/img/help-lifeplus-logo.jpg', html)
                self.assertIn('#123456', html)
                self.assertIn('#e7b84b', html)
                self.assertIn('max-width:600px', html)
                self.assertIn('max-width: 600px', html)

    def test_admin_review_email_uses_current_brand_and_no_obsolete_copy(self):
        user = make_user('review-template@example.com', first_name='Ada')
        for is_approved, expected in (
            (True, 'Your account is approved'),
            (False, 'We could not approve your'),
        ):
            with self.subTest(is_approved=is_approved):
                html = render_to_string('accounts/emails/admin_approval_email.html', {
                    'user': user,
                    'is_approved': is_approved,
                    **get_email_branding(),
                })
                self.assertIn(expected, html)
                self.assertNotIn('GetVet', html)
                self.assertNotIn('licence', html)

    def test_member_name_is_escaped_in_email_html(self):
        user = make_user('escaped-template@example.com', first_name='<script>alert(1)</script>')
        html = render_to_string('accounts/emails/admin_approval_email.html', {
            'user': user,
            'is_approved': False,
            **get_email_branding(),
        })
        self.assertNotIn('<script>', html)
        self.assertIn('&lt;script&gt;', html)


class DetectUserTests(TestCase):
    """Bug: accounts/utils.py used MembershipApplication without importing
    it -> NameError for any MEMBER-role user with a pending application and
    no Member row yet (the normal state for every new applicant)."""

    def test_pending_applicant_without_member_profile_does_not_crash(self):
        user = make_user('pending_applicant@example.com')
        make_application(user)  # status defaults to PENDING, no Member row

        redirect_url = detectUser(user)

        self.assertEqual(redirect_url, 'members:application_status')


class MemberRegistrationPageTests(TestCase):
    def test_signup_groups_fields_with_accessible_labels(self):
        response = self.client.get(reverse('registerMember'))

        self.assertContains(response, 'Your details')
        self.assertContains(response, 'Secure your account')
        for field_name in (
            'first_name', 'last_name', 'username', 'email', 'password', 'confirm_password',
        ):
            with self.subTest(field=field_name):
                self.assertContains(response, f'for="id_{field_name}"')
                self.assertContains(response, f'id="id_{field_name}"')
        self.assertNotContains(response, 'input-group-text')

    def test_invalid_signup_explains_errors_and_next_steps(self):
        response = self.client.post(reverse('registerMember'), {})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Please correct the highlighted registration details')
        self.assertContains(response, 'Registration alone does not create a Help-LifePlus ledger')
        self.assertContains(response, 'invalid-feedback d-block')


class AdminDashboardPendingCountTests(TestCase):
    """Bug: adminDashboard filtered MembershipApplication by status='pending'
    (lowercase), but STATUS_CHOICES/all writers use 'PENDING' -> the pending
    applications count on the admin dashboard was always 0."""

    def test_pending_applications_count_reflects_real_pending_applications(self):
        admin = make_user('dash_admin@example.com', role=AccountsUser.ADMIN, is_staff=True)
        applicant = make_user('dash_applicant@example.com')
        make_application(applicant)  # status defaults to 'PENDING'

        self.client.force_login(admin)
        response = self.client.get(reverse('members:adminDashboard'))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['pending_applications'], 1)


class UserConvenienceMethodTests(TestCase):
    """Bug: User extends AbstractBaseUser (not AbstractUser), so it never
    had get_full_name() -- 14+ templates across the app assumed it did and
    were silently rendering blank names. A couple of templates also assumed
    phone_number lives on User directly; it's actually on UserProfile."""

    def test_get_full_name_combines_first_and_last_name(self):
        user = make_user('fullname@example.com', first_name='Ada', last_name='Lovelace')
        self.assertEqual(user.get_full_name(), 'Ada Lovelace')

    def test_phone_number_proxies_to_user_profile_when_it_exists(self):
        user = make_user('withprofile@example.com')
        user.userprofile.phone_number = '+2348012345678'
        user.userprofile.save()
        self.assertEqual(user.phone_number, '+2348012345678')

    def test_phone_number_is_blank_by_default(self):
        user = make_user('defaultprofile@example.com')
        self.assertEqual(user.phone_number, '')

    def test_phone_number_is_blank_if_profile_is_missing_entirely(self):
        user = make_user('noprofile@example.com')
        user.userprofile.delete()
        self.assertEqual(user.phone_number, '')


class DjangoAdminLogoutTests(TestCase):
    def test_super_admin_logout_button_clears_session(self):
        admin = User.objects.create_superuser(
            first_name='Super', last_name='Admin', username='super-admin',
            email='super-admin@example.com', password='pw12345',
        )
        admin.role = User.ADMIN
        admin.save(update_fields=['role'])
        client = Client(enforce_csrf_checks=True)
        client.force_login(admin)

        response = client.get(reverse('admin:index'))

        self.assertContains(response, f'<form method="post" action="{reverse("admin:logout")}">')
        self.assertContains(response, 'name="csrfmiddlewaretoken"')

        logout_response = client.post(
            reverse('admin:logout'),
            {'csrfmiddlewaretoken': client.cookies['csrftoken'].value},
        )

        self.assertEqual(logout_response.status_code, 200)
        self.assertNotIn('_auth_user_id', client.session)


class LegacyFinanceNavigationTests(TestCase):
    def setUp(self):
        self.member = make_user('nav-member@example.com')
        Member.objects.create(user=self.member)
        self.admin = make_user('nav-admin@example.com', role=User.ADMIN, is_staff=True)

    def render_navigation(self, template, user):
        from .context_processors import get_branding_values

        return render_to_string(template, {'user': user, **get_branding_values()})

    @override_settings(LEGACY_FINANCE_NAV_ENABLED=False, MONO_RECONCILIATION_ENABLED=True)
    def test_legacy_links_are_hidden_without_hiding_membership_or_help_lifeplus(self):
        member_nav = self.render_navigation('includes/member_nav.html', self.member)
        admin_nav = self.render_navigation('includes/admin_nav.html', self.admin)

        self.assertNotIn(reverse('savings:plans_list'), member_nav)
        self.assertNotIn(reverse('loans:plans_list'), member_nav)
        self.assertNotIn(reverse('savings:admin_transaction_list'), admin_nav)
        self.assertNotIn(reverse('loans:admin_loan_list'), admin_nav)
        self.assertNotIn(reverse('mono:accounts'), admin_nav)
        self.assertIn(reverse('hlp_ledgers:dashboard'), member_nav)
        self.assertIn(reverse('hlp_ledgers:manage_dashboard'), admin_nav)
        self.assertIn(reverse('members:profile'), member_nav)
        self.assertIn(reverse('members:admin_member_list'), admin_nav)

    @override_settings(LEGACY_FINANCE_NAV_ENABLED=True, MONO_RECONCILIATION_ENABLED=True)
    def test_legacy_links_can_be_restored(self):
        member_nav = self.render_navigation('includes/member_nav.html', self.member)
        admin_nav = self.render_navigation('includes/admin_nav.html', self.admin)

        self.assertIn(reverse('savings:plans_list'), member_nav)
        self.assertIn(reverse('loans:plans_list'), member_nav)
        self.assertIn(reverse('savings:admin_transaction_list'), admin_nav)
        self.assertIn(reverse('loans:admin_loan_list'), admin_nav)
        self.assertIn(reverse('mono:accounts'), admin_nav)


class AdminDashboardRecentActivityTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            first_name='Admin', last_name='User', username='dashboard_admin',
            email='dashboard_admin@example.com', password='pw12345',
        )
        self.admin.role = User.ADMIN
        self.admin.is_active = True
        self.admin.is_staff = True
        self.admin.save()
        log_action(self.admin, 'guarantor_verified', self.admin, description='seed entry')
        self.client.force_login(self.admin)

    def test_dashboard_context_includes_recent_activity(self):
        response = self.client.get(reverse('members:adminDashboard'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context['recent_activity']), 1)
        self.assertContains(response, 'Recent activity')

    def test_dashboard_renders_with_no_activity_yet(self):
        from audit.models import AuditLog
        AuditLog.objects.all().delete()
        response = self.client.get(reverse('members:adminDashboard'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'No activity recorded yet')


class AdminDashboardSavingsDistributionTests(TestCase):
    """Bug: the Savings Distribution chart queried plan types
    'Regular'/'Investment'/'Children', but SavingsPlan.PLAN_CHOICES is
    actually 'Ordinary'/'Special' -- the chart was always empty regardless
    of real data."""

    def setUp(self):
        self.admin = make_user('dist_admin@example.com', role=AccountsUser.ADMIN, is_staff=True)
        member = make_user('dist_member@example.com')
        account = PaymentAccount.objects.create(
            plan_type='Ordinary', account_name='Help-LifePlus',
            account_number='0122223333', bank_name='Test Bank'
        )
        plan = SavingsPlan.objects.create(user=member, plan_type='Ordinary', payment_account=account)
        SavingsTransaction.objects.create(
            savings_plan=plan, transaction_type='deposit',
            amount=Decimal('5000.00'), reference_number='DIST-DEP-1', status='approved',
        )
        self.client.force_login(self.admin)

    def test_savings_types_use_real_plan_choices(self):
        import json
        response = self.client.get(reverse('members:adminDashboard'))
        self.assertEqual(json.loads(response.context['savings_types']), ['Ordinary', 'Special'])

    def test_ordinary_deposit_is_reflected_in_chart_amounts(self):
        import json
        response = self.client.get(reverse('members:adminDashboard'))
        amounts = json.loads(response.context['savings_amounts'])
        self.assertEqual(amounts[0], 5000.0)


class PageTitleBlockTests(TestCase):
    """Bug: base.html hardcoded <title>Help-LifePlus - Home Page</title>
    instead of wrapping it in {% block title %}...{% endblock %} -- every
    child template's own {% block title %} was silently ignored, so every
    page in the app showed the identical browser-tab title."""

    def test_admin_login_page_has_its_own_title(self):
        response = self.client.get(reverse('admin_login'))
        self.assertContains(response, '<title>Admin Login</title>', html=False)


class BrandingTests(TestCase):
    """The site name and brand palette are configurable per-deployment
    (settings.SITE_NAME / BRAND_PRIMARY_COLOR / etc.) so a different
    cooperative organisation can relabel and recolor the app without code
    changes. These tests confirm the values actually reach rendered pages,
    and that pages across the app render cleanly after the site-wide
    Help-LifePlus -> {{ site_name }} template substitution."""

    def test_site_name_appears_on_public_home_page(self):
        from django.conf import settings
        response = self.client.get(reverse('home'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, settings.SITE_NAME)

    def test_brand_colors_are_injected_as_css_variables(self):
        from django.conf import settings
        response = self.client.get(reverse('home'))
        self.assertContains(response, f'--brand-primary: {settings.BRAND_PRIMARY_COLOR}')
        self.assertContains(response, f'--brand-accent: {settings.BRAND_ACCENT_COLOR}')

    def test_public_pages_render_cleanly_after_brand_name_templating(self):
        for name in ['home', 'about', 'features', 'faq', 'contact', 'terms']:
            with self.subTest(page=name):
                response = self.client.get(reverse(name))
                self.assertEqual(response.status_code, 200)

    def test_public_navigation_and_calls_to_action_match_authentication(self):
        anonymous_response = self.client.get(reverse('home'))
        self.assertContains(anonymous_response, 'Register Now')
        self.assertContains(anonymous_response, 'Pay ₦2,800 through Paystack')

        user = make_user('public_nav_member@example.com')
        self.client.force_login(user)
        for name in ('home', 'about', 'features'):
            with self.subTest(page=name):
                response = self.client.get(reverse(name))
                self.assertContains(response, reverse('myAccount'))
                self.assertContains(response, 'Sign out')
                self.assertNotContains(response, 'Register Now')

    def test_pending_member_dashboard_has_no_nonfunctional_notifications(self):
        user = make_user('pending_dashboard_member@example.com')
        self.client.force_login(user)

        response = self.client.get(reverse('members:memberDashboard'))

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'notificationDropdown')
        self.assertNotContains(response, '/ws/notification/')
        self.assertNotContains(response, 'nav-heading">Programme')

    def test_admin_login_page_renders_with_site_name_in_portal_heading(self):
        from django.conf import settings
        response = self.client.get(reverse('admin_login'))
        self.assertContains(response, f'{settings.SITE_NAME} Portal')

    def test_default_logo_is_used_across_public_and_auth_pages(self):
        for name in ('home', 'login', 'admin_login', 'registerMember'):
            with self.subTest(page=name):
                response = self.client.get(reverse(name))
                self.assertContains(response, '/static/assets/img/help-lifeplus-logo.jpg')
                self.assertContains(response, '/static/assets/img/favicon/favicon-32x32.png')
                self.assertContains(response, '/static/assets/img/favicon/favicon-16x16.png')
                self.assertContains(response, '/static/assets/img/favicon/apple-touch-icon.png')
                self.assertContains(response, '/static/assets/img/favicon/site.webmanifest')

        from django.contrib.staticfiles import finders
        self.assertIsNotNone(finders.find('assets/img/help-lifeplus-logo.jpg'))
        for filename in ('favicon-16x16.png', 'favicon-32x32.png', 'apple-touch-icon.png', 'android-chrome-192x192.png', 'android-chrome-512x512.png'):
            with self.subTest(asset=filename):
                self.assertIsNotNone(finders.find(f'assets/img/favicon/{filename}'))
        admin_login_response = self.client.get(reverse('admin:login'))
        self.assertContains(admin_login_response, '/static/assets/img/help-lifeplus-logo.jpg')
        self.assertContains(admin_login_response, '/static/assets/img/favicon/favicon-32x32.png')

    def test_admin_uploaded_logo_and_favicon_replace_static_fallbacks(self):
        branding = SiteBranding.objects.create()
        branding.primary_logo.name = 'branding/logos/primary.png'
        branding.inverse_logo.name = 'branding/logos/inverse.png'
        branding.favicon.name = 'branding/favicons/favicon.png'
        branding.save()

        response = self.client.get(reverse('home'))

        self.assertContains(response, '/media/branding/logos/primary.png')
        self.assertContains(response, '/media/branding/favicons/favicon.png')
        self.assertNotContains(response, '/static/assets/img/favicon/favicon-32x32.png')
        self.assertNotContains(response, '/static/assets/img/favicon/site.webmanifest')

    def test_favicon_assets_match_their_declared_sizes(self):
        from django.contrib.staticfiles import finders
        from PIL import Image

        for filename, size in (
            ('favicon-16x16.png', 16),
            ('favicon-32x32.png', 32),
            ('apple-touch-icon.png', 180),
            ('android-chrome-192x192.png', 192),
            ('android-chrome-512x512.png', 512),
        ):
            with self.subTest(asset=filename):
                path = finders.find(f'assets/img/favicon/{filename}')
                self.assertIsNotNone(path)
                with Image.open(path) as image:
                    self.assertEqual(image.size, (size, size))

    def test_authenticated_django_admin_uses_the_site_favicon(self):
        admin_user = make_user('favicon_admin@example.com', role=User.ADMIN, is_staff=True)
        self.client.force_login(admin_user)

        response = self.client.get(reverse('admin:index'))

        self.assertContains(response, '/static/assets/img/favicon/favicon-32x32.png')

    def test_site_branding_is_a_singleton(self):
        SiteBranding.objects.create()
        SiteBranding.objects.create()
        self.assertEqual(SiteBranding.objects.count(), 1)

    def test_admin_contact_details_and_social_links_render_publicly(self):
        SiteBranding.objects.create(
            contact_phone='+234 800 123 4567',
            contact_address='12 Community Road\nLagos, Nigeria',
            facebook_url='https://facebook.com/help-lifeplus',
            instagram_url='https://instagram.com/help-lifeplus',
            twitter_url='https://x.com/help-lifeplus',
            linkedin_url='https://linkedin.com/company/help-lifeplus',
            youtube_url='https://youtube.com/@help-lifeplus',
            whatsapp_url='https://wa.me/2348001234567',
        )

        for route_name in ('home', 'contact'):
            with self.subTest(route=route_name):
                response = self.client.get(reverse(route_name))
                self.assertContains(response, '+234 800 123 4567')
                self.assertContains(response, '12 Community Road')
                self.assertContains(response, 'https://facebook.com/help-lifeplus')
                self.assertContains(response, 'https://instagram.com/help-lifeplus')
                self.assertContains(response, 'https://x.com/help-lifeplus')
                self.assertContains(response, 'https://linkedin.com/company/help-lifeplus')
                self.assertContains(response, 'https://youtube.com/@help-lifeplus')
                self.assertContains(response, 'https://wa.me/2348001234567')

    def test_empty_contact_and_social_fields_do_not_render_dead_links(self):
        SiteBranding.objects.create()

        response = self.client.get(reverse('contact'))

        self.assertNotContains(response, 'aria-label="Facebook"')
        self.assertNotContains(response, 'href="tel:"')

    def test_site_branding_is_manageable_in_django_admin(self):
        admin = User.objects.create_user(
            first_name='Brand', last_name='Admin', username='brand-admin',
            email='brand-admin@example.com', password='p',
        )
        admin.is_active = True
        admin.is_admin = True
        admin.is_staff = True
        admin.is_superuser = True
        admin.save()
        self.client.force_login(admin)

        response = self.client.get(reverse('admin:accounts_sitebranding_changelist'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Site branding')

    def test_django_admin_shell_uses_uploaded_logo(self):
        branding = SiteBranding.objects.create()
        branding.primary_logo.name = 'branding/logos/admin-primary.png'
        branding.save()
        admin = User.objects.create_user(
            first_name='Shell', last_name='Admin', username='shell-admin',
            email='shell-admin@example.com', password='p',
        )
        admin.is_active = admin.is_admin = admin.is_staff = admin.is_superuser = True
        admin.save()
        self.client.force_login(admin)

        response = self.client.get(reverse('admin:index'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '/media/branding/logos/admin-primary.png')

        self.client.logout()
        login_response = self.client.get(reverse('admin:login'))
        self.assertEqual(login_response.status_code, 200)
        self.assertContains(login_response, '/media/branding/logos/admin-primary.png')
