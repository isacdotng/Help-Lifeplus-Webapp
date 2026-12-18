from decimal import Decimal

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings

from apps.hlp_ledgers.models import Ledger, StageProgress
from apps.hlp_ledgers.services import create_ledger
from apps.hlp_payouts.models import Payout
from apps.hlp_payouts.services import approve_payout, mark_payout_paid
from members.models import Member

from .models import Contribution, EnrollmentCharge, ReservedCredit
from .services.funding import create_reserved_credits, drain_pending_credits
from .services.liquidity import programme_balances
from .services.exceptions import change_charge_status


@override_settings(HELP_LIFEPLUS={**settings.HELP_LIFEPLUS, "CONTRIBUTION_AMOUNT": "200.00"})
class ReservedFundingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("hlp_seed_stages", verbosity=0)
        cls.operator = get_user_model().objects.create_superuser(
            first_name="Ops", last_name="Admin", username="fund-ops", email="fund-ops@example.test", password="pw"
        )

    def enroll(self, number, *, drain=True):
        user = get_user_model().objects.create_user(
            first_name="Member", last_name=str(number), username=f"fund-{number}", email=f"fund-{number}@example.test", password="pw"
        )
        user.is_active = True
        user.save(update_fields=("is_active",))
        member = Member.objects.create(user=user)
        charge = EnrollmentCharge.objects.create(
            user=user, application_key=f"APP-{number}", reference=f"PAY-{number}", amount=Decimal("2800.00"),
            admin_amount=Decimal("1000.00"), programme_amount=Decimal("1800.00"),
            status=EnrollmentCharge.Status.CONFIRMED,
        )
        ledger = create_ledger(member, funding_charge=charge)
        charge.ledger = ledger
        charge.save(update_fields=("ledger",))
        create_reserved_credits(ledger, charge)
        if drain:
            drain_pending_credits()
        return ledger, charge

    @override_settings(HELP_LIFEPLUS={**settings.HELP_LIFEPLUS, "CONTRIBUTION_AMOUNT": "200.00", "NOTIFICATION_HANDLER": "apps.hlp_contributions.tests.capture_notification"})
    def test_maintenance_allocates_credits_and_advances_stage_once(self):
        ledgers = [self.enroll(number, drain=False)[0] for number in range(1, 6)]
        self.assertEqual(Contribution.objects.count(), 0)
        self.assertEqual(ReservedCredit.objects.filter(status=ReservedCredit.Status.PENDING).count(), 5)

        call_command("hlp_maintenance", verbosity=0)

        first = Ledger.objects.get(pk=ledgers[0].pk)
        manager_progress = first.stage_progress.get(stage__number=2)
        self.assertEqual(first.current_stage.number, 3)
        self.assertEqual((manager_progress.current_count, manager_progress.required_count), (4, 4))
        self.assertEqual(manager_progress.status, StageProgress.Status.COMPLETED)
        self.assertEqual(Contribution.objects.filter(beneficiary_ledger=first, stage__number=2).count(), 4)
        self.assertEqual(Payout.objects.get(ledger=first, stage__number=2).net_amount, Decimal("800.00"))
        self.assertEqual(Contribution.objects.count(), 6)
        self.assertEqual(ReservedCredit.objects.filter(status=ReservedCredit.Status.ALLOCATED).count(), 6)
        self.assertEqual(ReservedCredit.objects.filter(ledger=first, status=ReservedCredit.Status.ALLOCATED).count(), 2)
        before = (Contribution.objects.count(), Payout.objects.count())

        call_command("hlp_maintenance", verbosity=0)

        self.assertEqual((Contribution.objects.count(), Payout.objects.count()), before)
        self.assertGreaterEqual(programme_balances()["surplus"], 0)

    def test_zero_growth_holds_all_funds_and_credits(self):
        ledger, charge = self.enroll(1)
        self.assertEqual(ledger.status, Ledger.Status.ACTIVE)
        self.assertEqual(ReservedCredit.objects.filter(ledger=ledger).count(), 9)
        self.assertEqual(ReservedCredit.objects.filter(ledger=ledger, status=ReservedCredit.Status.PENDING).count(), 1)
        self.assertEqual(Contribution.objects.count(), 0)
        self.assertEqual(drain_pending_credits(), 0)
        self.assertEqual(programme_balances(), {
            "cash": Decimal("1800.00"), "unused_credits": Decimal("1800.00"),
            "unpaid_payouts": Decimal("0.00"), "surplus": Decimal("0.00"),
        })
        with self.assertRaises(ValueError):
            create_ledger(ledger.member, funding_charge=charge)

    def test_member_ui_shows_prepaid_credit_and_stage_progress_separately(self):
        from django.urls import reverse

        ledger, _ = self.enroll(1)
        self.client.force_login(ledger.member.user)
        overview = self.client.get(reverse('hlp_ledgers:dashboard'))
        detail = self.client.get(reverse('hlp_ledgers:ledger_detail', args=[ledger.pk]))
        self.assertContains(overview, '1 released and waiting')
        self.assertContains(overview, '8 reserved')
        self.assertContains(detail, '0 / 4')
        self.assertContains(detail, 'Released, awaiting recipient')
        self.assertContains(detail, 'Prepaid ₦200 credits')

        self.enroll(2)
        activity = self.client.get(reverse('hlp_ledgers:contribution_list'))
        self.assertContains(activity, 'Received')
        self.assertContains(activity, 'My credit sent')
        self.client.force_login(self.operator)
        management = self.client.get(reverse('hlp_ledgers:manage_contributions'))
        self.assertContains(management, 'Prepaid credit 1')

    def test_slow_growth_requires_distinct_people_and_preserves_liquidity(self):
        ledgers = []
        for number in range(1, 5):
            ledger, _ = self.enroll(number)
            ledgers.append(ledger)
            self.assertGreaterEqual(programme_balances()["surplus"], 0)
        first = ledgers[0]
        self.assertEqual(first.stage_progress.get(stage__number=2).current_count, 3)
        self.assertFalse(Payout.objects.filter(ledger=first).exists())
        fifth, _ = self.enroll(5)
        ledgers.append(fifth)
        progress = first.stage_progress.get(stage__number=2)
        self.assertEqual(progress.status, StageProgress.Status.COMPLETED)
        self.assertEqual(progress.current_count, 4)
        sources = list(Contribution.objects.filter(beneficiary_ledger=first, stage__number=2).values_list("source_member_id", flat=True))
        self.assertEqual(len(sources), len(set(sources)))
        payout = Payout.objects.get(ledger=first, stage__number=2)
        self.assertEqual(payout.net_amount, Decimal("800.00"))
        self.assertEqual(drain_pending_credits(), 0)
        before = programme_balances()
        self.assertGreaterEqual(before["surplus"], 0)
        payout = approve_payout(payout, self.operator)
        payout = mark_payout_paid(payout, self.operator, payment_reference="BANK-MANAGER-1")
        after = programme_balances()
        self.assertEqual(after["cash"], before["cash"] - Decimal("800.00"))
        self.assertEqual(after["unpaid_payouts"], before["unpaid_payouts"] - Decimal("800.00"))
        self.assertEqual(after["surplus"], before["surplus"])

    def test_disputed_source_blocks_unbacked_payout(self):
        charges = []
        for number in range(1, 6):
            _, charge = self.enroll(number)
            charges.append(charge)
        payout = Payout.objects.get(stage__number=2)
        charges[1].status = EnrollmentCharge.Status.DISPUTED
        charges[1].save(update_fields=("status",))
        with self.assertRaises(ValueError):
            approve_payout(payout, self.operator)

    def test_dispute_freezes_and_confirmed_reversal_cancels_unused_credits(self):
        ledger, charge = self.enroll(1)
        charge = change_charge_status(charge, status=EnrollmentCharge.Status.DISPUTED, actor=self.operator, evidence_reference="CASE-1")
        ledger.refresh_from_db()
        self.assertEqual(ledger.status, Ledger.Status.SUSPENDED)
        self.assertEqual(drain_pending_credits(), 0)
        charge = change_charge_status(charge, status=EnrollmentCharge.Status.CONFIRMED, actor=self.operator, evidence_reference="CASE-1-WON")
        ledger.refresh_from_db()
        self.assertEqual(ledger.status, Ledger.Status.ACTIVE)
        change_charge_status(charge, status=EnrollmentCharge.Status.REVERSED, actor=self.operator, evidence_reference="REFUND-1")
        ledger.refresh_from_db()
        self.assertEqual(ledger.status, Ledger.Status.SUSPENDED)
        self.assertEqual(ReservedCredit.objects.filter(ledger=ledger, status=ReservedCredit.Status.CANCELLED).count(), 9)
        self.assertEqual(programme_balances()["unused_credits"], 0)

    def test_forty_member_slow_growth_then_stops_without_overdraft(self):
        user_model = get_user_model()
        users = user_model.objects.bulk_create([
            user_model(username=f"cohort-{number}", email=f"cohort-{number}@example.test", first_name="Cohort", last_name=str(number), is_active=True)
            for number in range(1, 41)
        ])
        members = Member.objects.bulk_create([
            Member(user=user, membership_number=f"26{number:04d}")
            for number, user in enumerate(users, 1)
        ])
        charges = EnrollmentCharge.objects.bulk_create([
            EnrollmentCharge(user=user, application_key=f"COHORT-{number}", reference=f"COHORT-PAY-{number}", amount=2800,
                             admin_amount=1000, programme_amount=1800, status=EnrollmentCharge.Status.CONFIRMED)
            for number, user in enumerate(users, 1)
        ])
        for member, charge in zip(members, charges):
            ledger = create_ledger(member, funding_charge=charge)
            charge.ledger = ledger
            charge.save(update_fields=("ledger",))
            create_reserved_credits(ledger, charge)
            drain_pending_credits()
            self.assertGreaterEqual(programme_balances()["surplus"], 0)
        self.assertEqual(EnrollmentCharge.objects.filter(status=EnrollmentCharge.Status.CONFIRMED).count(), 40)
        self.assertEqual(ReservedCredit.objects.count(), 360)
        self.assertFalse(Ledger.objects.filter(status=Ledger.Status.COMPLETED).exists())
        self.assertEqual(drain_pending_credits(limit=None), 0)
        self.assertEqual(ReservedCredit.objects.filter(status=ReservedCredit.Status.ALLOCATED).count(), Contribution.objects.count())
        self.assertGreaterEqual(programme_balances()["surplus"], 0)
