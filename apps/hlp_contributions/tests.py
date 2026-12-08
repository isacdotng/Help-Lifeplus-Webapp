from decimal import Decimal

from django.conf import settings
from django.contrib.auth import get_user_model
from uuid import uuid4
from django.contrib import admin
from django.core.management import call_command
from django.db import IntegrityError, close_old_connections, connection, transaction
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse

from apps.hlp_core.exceptions import MemberIneligible, NoEligibleFIFOTarget
from apps.hlp_ledgers.admin import LedgerAdmin
from apps.hlp_ledgers.models import Ledger, Stage, StageProgress
from apps.hlp_ledgers.services import create_ledger
from apps.hlp_payouts.models import Payout
from apps.hlp_payouts.admin import PayoutAdmin
from apps.hlp_payouts.services import approve_payout, mark_payout_paid, reject_payout
from audit.models import AuditLog
from members.models import Member
from .models import Contribution
from .selectors import find_next_fifo_target
from .services import allocate_contribution

User = get_user_model()
EVENTS = []
TEST_HLP_SETTINGS = {**settings.HELP_LIFEPLUS, "CONTRIBUTION_AMOUNT": "1.00"}


def capture_audit(**payload):
    EVENTS.append(("audit", payload["action"]))


def capture_notification(**payload):
    EVENTS.append(("notification", payload["event"]))


@override_settings(HELP_LIFEPLUS=TEST_HLP_SETTINGS, HELP_LIFEPLUS_ENROLLMENT_REQUIRED=False)
class HELPDomainTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.operator = User.objects.create_superuser(first_name="Ops", last_name="Admin", username="hlp-ops", email="hlp-ops@example.com", password="pw")
        cls.manager = Stage.objects.create(number=2, name="Manager", required_contributions=4, gross_amount=Decimal("100"), programme_deduction=Decimal("10"), net_payout=Decimal("90"))
        cls.pearl = Stage.objects.create(number=3, name="Pearl", required_contributions=16, gross_amount=Decimal("200"), programme_deduction=Decimal("20"), net_payout=Decimal("180"))

    def make_member(self, suffix, **kwargs):
        user = User.objects.create_user(first_name="Test", last_name=suffix, username=f"user{suffix}", email=f"{suffix}@example.com", password="pw")
        user.is_active = True
        user.role = User.MEMBER
        user.save()
        return Member.objects.create(user=user, **kwargs)

    def allocate(self, source, **kwargs):
        key = kwargs.setdefault("idempotency_key", str(uuid4()))
        kwargs.setdefault("payment_reference", key)
        kwargs.setdefault("actor", self.operator)
        return allocate_contribution(source, **kwargs)

    def test_eligibility_multiple_ledgers_and_history_progression(self):
        member = self.make_member("eligible")
        first = create_ledger(member)
        second = create_ledger(member)
        self.assertNotEqual(first.pk, second.pk)
        self.assertEqual(member.help_lifeplus_ledgers.count(), 2)
        self.assertEqual(find_next_fifo_target().ledger, first)
        for index in range(4):
            source = create_ledger(self.make_member(f"manager-source-{index}"))
            self.allocate(source, amount="1.00", idempotency_key=f"manager-{index}")
        first.refresh_from_db()
        manager_progress = first.stage_progress.get(stage=self.manager)
        self.assertEqual(manager_progress.current_count, 4)
        self.assertEqual(manager_progress.status, StageProgress.Status.COMPLETED)
        self.assertEqual(Contribution.objects.filter(beneficiary_ledger=first, stage=self.manager).count(), 4)
        self.assertEqual(Payout.objects.filter(ledger=first, stage=self.manager).count(), 1)
        pearl_progress = first.stage_progress.get(stage=self.pearl)
        self.assertEqual(pearl_progress.current_count, 0)
        self.assertEqual(first.stage_progress.count(), 2)

    def test_ineligible_member_is_rejected(self):
        member = self.make_member("blocked", blacklisted=True, blacklist_reason="test")
        with self.assertRaises(MemberIneligible):
            create_ledger(member)

    def test_fifo_is_deterministic_and_idempotency_prevents_double_increment(self):
        beneficiary = create_ledger(self.make_member("beneficiary"))
        source = create_ledger(self.make_member("source"))
        target = find_next_fifo_target()
        self.assertEqual(target.ledger, beneficiary)
        first = self.allocate(source, amount="1.00", idempotency_key="event-1")
        duplicate = self.allocate(source, amount="1.00", idempotency_key="event-1")
        self.assertEqual(first.pk, duplicate.pk)
        target.refresh_from_db()
        self.assertEqual(target.current_count, 1)

    def test_source_ledger_cannot_fund_itself_and_does_not_block_fifo(self):
        source = create_ledger(self.make_member("self-source"))
        with self.assertRaises(NoEligibleFIFOTarget):
            self.allocate(source, amount="1.00")

        beneficiary = create_ledger(self.make_member("self-beneficiary"))
        contribution = self.allocate(source, amount="1.00", idempotency_key="not-self")
        self.assertEqual(contribution.beneficiary_ledger, beneficiary)
        self.assertNotEqual(contribution.source_ledger, contribution.beneficiary_ledger)

    def test_zero_and_negative_contribution_amounts_are_rejected(self):
        create_ledger(self.make_member("amount-beneficiary"))
        source = create_ledger(self.make_member("amount-source"))
        for amount in ("0", "-1.00"):
            with self.subTest(amount=amount), self.assertRaises(ValueError):
                self.allocate(source, amount=amount)

    @override_settings(HELP_LIFEPLUS={
        "MEMBER_MODEL": "members.Member", "MEMBER_USER_FIELD": "user",
        "MEMBER_ELIGIBILITY_HANDLER": None,
        "AUDIT_HANDLER": "apps.hlp_contributions.tests.capture_audit",
        "NOTIFICATION_HANDLER": "apps.hlp_contributions.tests.capture_notification",
        "PAYMENT_HANDLER": None, "MANAGEMENT_PERMISSION_HANDLER": None,
        "CONTRIBUTION_AMOUNT": "1.00",
    })
    def test_audit_and_notification_handlers_are_called(self):
        EVENTS.clear()
        with self.captureOnCommitCallbacks(execute=True):
            create_ledger(self.make_member("events"))
        self.assertIn(("audit", "ledger_created"), EVENTS)
        self.assertIn(("notification", "ledger_activated"), EVENTS)

    @override_settings(HELP_LIFEPLUS={
        "MEMBER_MODEL": "members.Member", "MEMBER_USER_FIELD": "user",
        "MEMBER_ELIGIBILITY_HANDLER": None, "AUDIT_HANDLER": None,
        "NOTIFICATION_HANDLER": None, "PAYMENT_HANDLER": None,
        "MANAGEMENT_PERMISSION_HANDLER": None, "CONTRIBUTION_AMOUNT": "1.00",
    })
    def test_optional_handlers_are_not_required(self):
        self.assertEqual(create_ledger(self.make_member("fallback")).status, Ledger.Status.ACTIVE)

    def test_default_host_audit_bridge_records_events(self):
        ledger = create_ledger(self.make_member("host-audit"))
        self.assertTrue(AuditLog.objects.filter(action="ledger_created", object_id=ledger.pk).exists())
        self.assertTrue(AuditLog.objects.filter(action="ledger_activated", object_id=ledger.pk).exists())

    def test_automatic_completion_events_are_attributed_to_the_system(self):
        beneficiary = create_ledger(self.make_member("audit-beneficiary"))
        for index in range(4):
            source = create_ledger(self.make_member(f"audit-source-{index}"))
            self.allocate(
                source,
                amount="1.00",
                idempotency_key=f"audit-cascade-{index}",
                actor=self.operator,
            )
        completion = AuditLog.objects.get(
            action="stage_completed",
            object_id=beneficiary.stage_progress.get(stage=self.manager).pk,
        )
        self.assertIsNone(completion.actor)

    def test_admin_state_fields_are_read_only(self):
        ledger_admin = LedgerAdmin(Ledger, admin.site)
        payout_admin = PayoutAdmin(Payout, admin.site)
        self.assertIn("status", ledger_admin.readonly_fields)
        self.assertIn("current_stage", ledger_admin.readonly_fields)
        self.assertIn("status", payout_admin.readonly_fields)

    def test_payout_database_constraints_reject_invalid_arithmetic(self):
        ledger = create_ledger(self.make_member("invalid-payout"))
        with self.assertRaises(IntegrityError), transaction.atomic():
            Payout.objects.create(
                reference="INVALID-PAYOUT",
                ledger=ledger,
                stage=ledger.current_stage,
                gross_amount=Decimal("100"),
                programme_deduction=Decimal("10"),
                net_amount=Decimal("100"),
            )

    def test_payout_requires_management_permission_and_explicit_approval(self):
        member = self.make_member("payout-member")
        beneficiary = create_ledger(member)
        for index in range(4):
            source = create_ledger(self.make_member(f"payout-source-{index}"))
            self.allocate(source, amount="1.00", idempotency_key=f"payout-{index}")
        payout = Payout.objects.get(ledger=beneficiary, stage=self.manager)
        self.assertEqual(payout.status, Payout.Status.PENDING)
        with self.assertRaises(PermissionError):
            approve_payout(payout, member.user)
        admin = User.objects.create_user(first_name="Admin", last_name="User", username="payout-admin", email="payout-admin@example.com", password="pw")
        admin.is_staff = True
        admin.save()
        payout = approve_payout(payout, admin)
        self.assertEqual(payout.status, Payout.Status.APPROVED)
        payout = mark_payout_paid(payout, admin, payment_reference="BANK-123")
        self.assertEqual(payout.status, Payout.Status.PAID)
        self.assertEqual(payout.payment_reference, "BANK-123")
        with self.assertRaises(ValueError):
            reject_payout(payout, admin)


@override_settings(HELP_LIFEPLUS=TEST_HLP_SETTINGS, HELP_LIFEPLUS_ENROLLMENT_REQUIRED=False)
class HELPAPIOwnershipTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        Stage.objects.create(number=2, name="Manager", required_contributions=4)
        cls.user_a = User.objects.create_user(first_name="A", last_name="User", username="api-a", email="api-a@example.com", password="pw")
        cls.user_b = User.objects.create_user(first_name="B", last_name="User", username="api-b", email="api-b@example.com", password="pw")
        cls.user_a.is_active = cls.user_b.is_active = True
        cls.user_a.save(); cls.user_b.save()
        cls.member_a = Member.objects.create(user=cls.user_a)
        cls.member_b = Member.objects.create(user=cls.user_b)
        cls.ledger_a = create_ledger(cls.member_a)
        cls.ledger_b = create_ledger(cls.member_b)

    def test_member_only_retrieves_own_ledgers(self):
        self.client.force_login(self.user_a)
        response = self.client.get(reverse("hlp_api:ledgers"), secure=True)
        self.assertEqual(response.status_code, 200)
        ids = {item["id"] for item in response.json()["results"]}
        self.assertEqual(ids, {self.ledger_a.pk})
        self.assertEqual(response.json()["results"][0]["current_stage"]["currency"], "NGN")
        self.assertEqual(self.client.get(reverse("hlp_api:ledger_detail", args=(self.ledger_b.pk,)), secure=True).status_code, 404)

    def test_unauthenticated_api_request_returns_json_401(self):
        response = self.client.get(reverse("hlp_api:ledgers"), secure=True)
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json(), {"detail": "Authentication required"})

    def test_member_only_retrieves_own_payouts(self):
        payout = Payout.objects.create(reference="OTHER-PAYOUT", ledger=self.ledger_b, stage=self.ledger_b.current_stage, gross_amount=0, programme_deduction=0, net_amount=0)
        self.client.force_login(self.user_a)
        self.assertEqual(self.client.get(reverse("hlp_api:payout_detail", args=(payout.pk,)), secure=True).status_code, 404)

    def test_member_cannot_invoke_management_payout_action(self):
        payout = Payout.objects.create(reference="ACTION-PAYOUT", ledger=self.ledger_b, stage=self.ledger_b.current_stage, gross_amount=0, programme_deduction=0, net_amount=0)
        self.client.force_login(self.user_a)
        response = self.client.post(
            reverse("hlp_api:payout_action", args=(payout.pk, "approve")),
            data="{}",
            content_type="application/json",
            secure=True,
        )
        self.assertEqual(response.status_code, 403)
        payout.refresh_from_db()
        self.assertEqual(payout.status, Payout.Status.PENDING)


class HELPCommandTests(TestCase):
    def test_seed_command_preserves_existing_configuration(self):
        Stage.objects.create(number=2, name="Custom Manager", required_contributions=7)
        call_command("hlp_seed_stages", verbosity=0)
        stage = Stage.objects.get(number=2)
        self.assertEqual((stage.name, stage.required_contributions), ("Custom Manager", 7))
        self.assertEqual(Stage.objects.count(), 10)


@override_settings(HELP_LIFEPLUS=TEST_HLP_SETTINGS, HELP_LIFEPLUS_ENROLLMENT_REQUIRED=False)
class PostgreSQLFIFOConcurrencyTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL row-locking test")
        self.operator = User.objects.create_superuser(first_name="Ops", last_name="Admin", username="pg-ops", email="pg-ops@example.com", password="pw")
        self.stage = Stage.objects.create(number=2, name="Manager", required_contributions=2)
        self.members = []
        for index in range(3):
            user = User.objects.create_user(first_name="Concurrent", last_name=str(index), username=f"concurrent-{index}", email=f"concurrent-{index}@example.com", password="pw")
            user.is_active = True
            user.save()
            self.members.append(Member.objects.create(user=user))
        self.beneficiary = create_ledger(self.members[0])
        self.sources = [create_ledger(member) for member in self.members[1:]]

    def test_simultaneous_allocations_do_not_overfill_fifo_target(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        barrier = Barrier(2)

        def allocate(source_pk, key):
            close_old_connections()
            barrier.wait()
            try:
                return allocate_contribution(Ledger.objects.get(pk=source_pk), amount="1.00", idempotency_key=key, payment_reference=key, actor=self.operator).pk
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda args: allocate(*args), [(self.sources[0].pk, "parallel-1"), (self.sources[1].pk, "parallel-2")]))
        progress = StageProgress.objects.get(ledger=self.beneficiary, stage=self.stage)
        self.assertEqual(len(set(results)), 2)
        self.assertEqual(progress.current_count, 2)
        self.assertEqual(Contribution.objects.filter(beneficiary_ledger=self.beneficiary).count(), 2)

    def parallel(self, requests):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        barrier = Barrier(len(requests))

        def record(args):
            source_id, key = args
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                item = allocate_contribution(
                    Ledger.objects.get(pk=source_id), amount='1.00', idempotency_key=key,
                    payment_reference=key, actor=self.operator,
                )
                return ('ok', item.pk)
            except NoEligibleFIFOTarget:
                return ('empty', None)
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=len(requests)) as executor:
            return list(executor.map(record, requests))

    def test_simultaneous_duplicate_returns_same_receipt_after_queue_exhaustion(self):
        self.stage.required_contributions = 1
        self.stage.save()
        self.beneficiary.stage_progress.update(required_count=1)
        self.sources[1].status = Ledger.Status.SUSPENDED
        self.sources[1].save()
        results = self.parallel([(self.sources[0].pk, 'same')] * 2)
        self.assertEqual(results[0], results[1])
        self.assertEqual(results[0][0], 'ok')
        self.assertEqual(Contribution.objects.count(), 1)
        self.assertEqual(Payout.objects.count(), 1)

    def test_reciprocal_stage_completions_do_not_deadlock(self):
        Stage.objects.create(number=3, name='Next', required_contributions=4)
        self.beneficiary.status = Ledger.Status.SUSPENDED
        self.beneficiary.save()
        for source in self.sources:
            source.stage_progress.update(required_count=1)
        results = self.parallel([(self.sources[0].pk, 'a-to-b'), (self.sources[1].pk, 'b-to-a')])
        self.assertEqual([result[0] for result in results], ['ok', 'ok'])
        self.assertEqual(Payout.objects.count(), 2)
        self.assertEqual(Contribution.objects.count(), 2)

    def test_two_payments_for_last_slot_record_only_one(self):
        self.beneficiary.stage_progress.update(required_count=1)
        self.sources[1].status = Ledger.Status.SUSPENDED
        self.sources[1].save()
        results = self.parallel([(self.sources[0].pk, 'last-1'), (self.sources[0].pk, 'last-2')])
        self.assertEqual(sorted(result[0] for result in results), ['empty', 'ok'])
        self.assertEqual(Contribution.objects.count(), 1)
        self.assertEqual(Payout.objects.count(), 1)
