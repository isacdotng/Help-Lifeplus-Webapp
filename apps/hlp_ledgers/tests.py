from decimal import Decimal

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.template.loader import render_to_string
from django.urls import reverse

from apps.hlp_contributions.models import Contribution
from apps.hlp_ledgers.models import Ledger, Stage, StageProgress
from apps.hlp_ledgers.services import create_ledger
from apps.hlp_payouts.models import Payout
from members.models import Member


def view_only_permission(*, user, action=None, obj=None):
    return bool(user and user.is_authenticated and action == "view_management")


@override_settings(HELP_LIFEPLUS={**settings.HELP_LIFEPLUS, "CONTRIBUTION_AMOUNT": "1.00"}, HELP_LIFEPLUS_ENROLLMENT_REQUIRED=False)
class HelpLifePlusPagesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.operator = user_model.objects.create_superuser(
            first_name="Ops", last_name="Admin", username="hlp-ui-ops", email="hlp-ui-ops@example.com", password="pw"
        )
        cls.first_user = user_model.objects.create_user(
            first_name="First", last_name="Member", username="hlp-ui-first", email="hlp-ui-first@example.com", password="pw"
        )
        cls.second_user = user_model.objects.create_user(
            first_name="Second", last_name="Member", username="hlp-ui-second", email="hlp-ui-second@example.com", password="pw"
        )
        cls.third_user = user_model.objects.create_user(
            first_name="Third", last_name="Member", username="hlp-ui-third", email="hlp-ui-third@example.com", password="pw"
        )
        for user in (cls.first_user, cls.second_user, cls.third_user):
            user.role = user_model.MEMBER
            user.is_active = True
            user.save(update_fields=("role", "is_active"))
        cls.first_member = Member.objects.create(user=cls.first_user)
        cls.second_member = Member.objects.create(user=cls.second_user)
        cls.third_member = Member.objects.create(user=cls.third_user)
        cls.stage = Stage.objects.create(
            number=1, name="Emerald", required_contributions=1,
            gross_amount=Decimal("10.00"), programme_deduction=Decimal("1.00"), net_payout=Decimal("9.00"),
        )
        cls.first_ledger = create_ledger(cls.first_member, actor=cls.operator)
        cls.second_ledger = create_ledger(cls.second_member, actor=cls.operator)

    def test_member_pages_use_host_navigation_and_hide_other_ledgers(self):
        self.client.force_login(self.first_user)
        for name in ("dashboard", "ledger_list", "contribution_list", "payout_list"):
            with self.subTest(page=name):
                response = self.client.get(reverse(f"hlp_ledgers:{name}"))
                self.assertEqual(response.status_code, 200, response.headers.get("Location"))
                self.assertContains(response, reverse("members:memberDashboard"))
                self.assertContains(response, "HELP-LIFEPLUS")
        self.assertContains(self.client.get(reverse("hlp_ledgers:ledger_list")), self.first_ledger.ledger_number)
        self.assertNotContains(self.client.get(reverse("hlp_ledgers:ledger_list")), self.second_ledger.ledger_number)
        self.assertEqual(self.client.get(reverse("hlp_ledgers:ledger_detail", args=[self.second_ledger.pk])).status_code, 404)

    @override_settings(LEGACY_FINANCE_NAV_ENABLED=False)
    def test_host_dashboards_focus_on_membership_and_help_lifeplus(self):
        self.client.force_login(self.first_user)
        member_dashboard = self.client.get(reverse("members:memberDashboard"))
        self.assertEqual(member_dashboard.status_code, 200)
        self.assertContains(member_dashboard, "View my Help-LifePlus")
        self.assertNotContains(member_dashboard, "Total Savings")

        self.operator.role = get_user_model().ADMIN
        self.operator.save(update_fields=("role",))
        self.client.force_login(self.operator)
        admin_dashboard = self.client.get(reverse("members:adminDashboard"))
        self.assertEqual(admin_dashboard.status_code, 200)
        self.assertContains(admin_dashboard, "Total Members")
        self.assertNotContains(admin_dashboard, "Total Savings")

    def test_management_pages_and_mutations_require_management_permission(self):
        self.client.force_login(self.first_user)
        for name in ("manage_dashboard", "manage_queue", "manage_ledgers", "manage_contributions", "manage_payouts", "manage_ledger_create", "manage_contribution_record"):
            with self.subTest(page=name):
                self.assertEqual(self.client.get(reverse(f"hlp_ledgers:{name}")).status_code, 403)
        self.assertEqual(self.client.get(reverse("hlp_ledgers:manage_ledger_detail", args=[self.second_ledger.pk])).status_code, 403)
        self.assertEqual(self.client.post(reverse("hlp_ledgers:manage_ledger_create"), {"member": self.third_member.pk}).status_code, 403)
        self.assertEqual(self.client.post(reverse("hlp_ledgers:manage_contribution_record"), {
            "source_ledger": self.second_ledger.pk, "payment_reference": "UI-TEST-1",
        }).status_code, 403)

    def test_management_pages_render_and_create_ledger_through_service(self):
        self.client.force_login(self.operator)
        for name in ("manage_dashboard", "manage_queue", "manage_ledgers", "manage_contributions", "manage_payouts"):
            with self.subTest(page=name):
                response = self.client.get(reverse(f"hlp_ledgers:{name}"))
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, reverse("members:adminDashboard"))
        response = self.client.post(reverse("hlp_ledgers:manage_ledger_create"), {"member": self.third_member.pk})
        self.assertEqual(response.status_code, 302)
        ledger = Ledger.objects.get(member=self.third_member)
        self.assertEqual(ledger.status, Ledger.Status.ACTIVE)
        self.assertEqual(ledger.stage_progress.get().stage, self.stage)
        self.assertEqual(response.url, reverse("hlp_ledgers:manage_ledger_detail", args=[ledger.pk]))
        self.assertContains(self.client.get(response.url), self.third_member.membership_number)

    def test_csv_reports_identify_naira_amounts(self):
        self.client.force_login(self.operator)
        contributions = self.client.get(reverse("hlp_reports:contributions_csv"))
        payouts = self.client.get(reverse("hlp_reports:payouts_csv"))
        self.assertEqual(contributions.status_code, 200)
        self.assertEqual(payouts.status_code, 200)
        self.assertIn("Amount (NGN)", contributions.content.decode())
        self.assertIn("Gross (NGN),Deduction (NGN),Net (NGN)", payouts.content.decode())

    @override_settings(HELP_LIFEPLUS={
        **settings.HELP_LIFEPLUS,
        "CONTRIBUTION_AMOUNT": "1.00",
        "MANAGEMENT_PERMISSION_HANDLER": "apps.hlp_ledgers.tests.view_only_permission",
    })
    def test_view_only_manager_cannot_create_ledger(self):
        self.client.force_login(self.operator)
        url = reverse("hlp_ledgers:manage_ledger_create")
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.client.post(url, {"member": self.third_member.pk}).status_code, 403)
        self.assertFalse(Ledger.objects.filter(member=self.third_member).exists())

    def test_queue_uses_entry_timestamp_then_record_id(self):
        first = StageProgress.objects.get(ledger=self.first_ledger)
        second = StageProgress.objects.get(ledger=self.second_ledger)
        StageProgress.objects.filter(pk__in=[first.pk, second.pk]).update(entered_at=first.entered_at)
        self.client.force_login(self.operator)
        response = self.client.get(reverse("hlp_ledgers:manage_queue"))
        self.assertEqual([progress.pk for progress in response.context["queue"]], [first.pk, second.pk])

    def test_contribution_form_uses_fifo_and_retries_are_idempotent(self):
        self.client.force_login(self.operator)
        url = reverse("hlp_ledgers:manage_contribution_record")
        data = {"source_ledger": self.second_ledger.pk, "payment_reference": "UI-TEST-PAYMENT-1"}
        self.assertEqual(self.client.post(url, data).status_code, 302)
        contribution = Contribution.objects.get(payment_reference=data["payment_reference"])
        self.assertEqual(contribution.beneficiary_ledger, self.first_ledger)
        self.assertEqual(contribution.idempotency_key, data["payment_reference"])
        self.assertEqual(self.client.post(url, data).status_code, 302)
        self.assertEqual(Contribution.objects.count(), 1)

    def test_payout_actions_require_post_and_valid_payment_reference(self):
        self.client.force_login(self.operator)
        self.client.post(reverse("hlp_ledgers:manage_contribution_record"), {
            "source_ledger": self.second_ledger.pk, "payment_reference": "UI-TEST-PAYMENT-2",
        })
        payout = Payout.objects.get(ledger=self.first_ledger)
        approve_url = reverse("hlp_ledgers:manage_payout_approve", args=[payout.pk])
        paid_url = reverse("hlp_ledgers:manage_payout_paid", args=[payout.pk])
        self.assertEqual(self.client.get(approve_url).status_code, 405)
        self.assertEqual(self.client.post(approve_url).status_code, 302)
        payout.refresh_from_db()
        self.assertEqual(payout.status, Payout.Status.APPROVED)
        self.assertEqual(self.client.post(paid_url).status_code, 302)
        payout.refresh_from_db()
        self.assertEqual(payout.status, Payout.Status.APPROVED)
        self.assertEqual(self.client.post(paid_url, {"payment_reference": "UI-PAYOUT-1"}).status_code, 302)
        payout.refresh_from_db()
        self.assertEqual(payout.status, Payout.Status.PAID)
        self.assertEqual(payout.payment_reference, "UI-PAYOUT-1")

    def test_member_cannot_mutate_payout_or_view_unrelated_activity(self):
        self.client.force_login(self.operator)
        self.client.post(reverse("hlp_ledgers:manage_contribution_record"), {
            "source_ledger": self.second_ledger.pk, "payment_reference": "UI-TEST-PAYMENT-3",
        })
        payout = Payout.objects.get(ledger=self.first_ledger)
        self.client.force_login(self.third_user)
        self.assertEqual(self.client.post(reverse("hlp_ledgers:manage_payout_approve", args=[payout.pk])).status_code, 403)
        self.assertNotContains(self.client.get(reverse("hlp_ledgers:contribution_list")), "UI-TEST-PAYMENT-3")
        self.assertNotContains(self.client.get(reverse("hlp_ledgers:payout_list")), payout.reference)

    def test_mutation_forms_enforce_csrf(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.operator)
        url = reverse("hlp_ledgers:manage_ledger_create")
        self.assertEqual(client.get(url).status_code, 200)
        self.assertEqual(client.post(url, {"member": self.third_member.pk}).status_code, 403)
        self.assertFalse(Ledger.objects.filter(member=self.third_member).exists())
        response = client.post(
            url, {"member": self.third_member.pk}, HTTP_X_CSRFTOKEN=client.cookies["csrftoken"].value,
        )
        self.assertEqual(response.status_code, 302)

    @override_settings(HELP_LIFEPLUS_ENABLED=False)
    def test_navigation_hides_links_when_plugin_is_disabled(self):
        from accounts.context_processors import get_branding_values

        self.assertFalse(get_branding_values()["HELP_LIFEPLUS_ENABLED"])
        for template, user in (("includes/member_nav.html", self.first_user), ("includes/admin_nav.html", self.operator)):
            with self.subTest(template=template):
                html = render_to_string(template, {"user": user, "HELP_LIFEPLUS_ENABLED": False})
                self.assertNotIn("/help-lifeplus/", html)
