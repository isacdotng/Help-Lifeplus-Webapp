from decimal import Decimal
from unittest.mock import patch

from django.conf import settings
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import Client, RequestFactory, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.hlp_core.checks import check_configuration
from apps.hlp_core.conf import currency
from apps.hlp_core.exceptions import ConfigurationError, IdempotencyConflict, MemberIneligible
from apps.hlp_ledgers.admin import LedgerAdmin
from apps.hlp_ledgers.models import Ledger, Stage
from apps.hlp_ledgers.services import activate_ledger, create_ledger
from apps.hlp_notifications.delivery import deliver_notification
from apps.hlp_notifications.models import NotificationDelivery
from apps.hlp_payouts.models import Payout
from apps.hlp_payouts.services import approve_payout, mark_payout_paid
from members.models import Member
from .models import Contribution
from .services import allocate_contribution

CONFIG = {**settings.HELP_LIFEPLUS, 'CONTRIBUTION_AMOUNT': '25.00'}


def confirmed_payment(**kwargs):
    return True


def failed_notification(**kwargs):
    raise RuntimeError('provider failure')


def successful_notification(**kwargs):
    pass


@override_settings(HELP_LIFEPLUS=CONFIG, HELP_LIFEPLUS_ENROLLMENT_REQUIRED=False)
class FinancialIntegrityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.operator = User.objects.create_superuser(first_name='Ops', last_name='Admin', username='ops', email='ops@example.test', password='pw')
        cls.stage = Stage.objects.create(number=2, name='Manager', required_contributions=2, gross_amount=50, programme_deduction=5, net_payout=45)
        cls.members = []
        for i in range(3):
            user = User.objects.create_user(first_name='Member', last_name=str(i), username=f'integrity-{i}', email=f'integrity-{i}@example.test', password='pw')
            user.is_active = True
            user.save()
            cls.members.append(Member.objects.create(user=user))
        cls.target, cls.source, cls.other = [create_ledger(member) for member in cls.members]

    def allocate(self, **kwargs):
        args = {'payment_reference': 'BANK-1', 'idempotency_key': 'key-1', 'amount': '25.00', 'actor': self.operator}
        args.update(kwargs)
        return allocate_contribution(args.pop('source', self.source), **args)

    def payout(self):
        return Payout.objects.create(reference='PAYOUT-1', ledger=self.target, stage=self.stage, gross_amount=50, programme_deduction=5, net_amount=45)

    def test_invalid_amounts_and_missing_evidence_have_no_effect(self):
        for value in ('0.01', '24.99', '26.00', 'NaN', 'Infinity', '-1', '25.001', 25.0):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.allocate(amount=value)
        for args in ({'payment_reference': ''}, {'idempotency_key': ''}, {'payment_reference': []}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.allocate(**args)
        self.assertFalse(Contribution.objects.exists())
        self.assertEqual(self.target.stage_progress.get().current_count, 0)

    def test_conflicting_replays_and_duplicate_payment_are_rejected(self):
        first = self.allocate()
        for args in ({'source': self.other}, {'amount': '26'}, {'payment_reference': 'BANK-2'}, {'reference': 'DIFFERENT'}):
            with self.subTest(args=args), self.assertRaises(IdempotencyConflict):
                self.allocate(**args)
        with self.assertRaises(IdempotencyConflict):
            self.allocate(idempotency_key='other-key')
        self.assertEqual(self.allocate().pk, first.pk)
        self.assertEqual(Contribution.objects.count(), 1)

    def test_unrelated_integrity_error_is_not_reported_as_success(self):
        self.allocate(reference='FIXED')
        with self.assertRaises(IntegrityError):
            self.allocate(reference='FIXED', idempotency_key='key-2', payment_reference='BANK-2')
        self.assertEqual(Contribution.objects.count(), 1)

    def test_replay_survives_price_change_and_completed_source(self):
        item = self.allocate()
        Ledger.objects.filter(pk=self.source.pk).update(status=Ledger.Status.COMPLETED)
        with override_settings(HELP_LIFEPLUS={**CONFIG, 'CONTRIBUTION_AMOUNT': '30.00'}):
            self.assertEqual(self.allocate().pk, item.pk)

    def test_manual_confirmation_requires_management_permission(self):
        with self.assertRaises(PermissionError):
            self.allocate(actor=self.members[1].user)
        self.assertFalse(Contribution.objects.exists())

    @override_settings(HELP_LIFEPLUS={**CONFIG, 'CONTRIBUTION_VERIFICATION_HANDLER': __name__ + '.confirmed_payment'})
    def test_verified_integration_can_record_payment_without_staff_actor(self):
        self.assertEqual(self.allocate(actor=None).amount, Decimal('25.00'))

    def test_unconfirmed_integration_does_not_advance(self):
        with patch('apps.hlp_core.services._handler', return_value=lambda **kwargs: False):
            with self.assertRaises(ValueError):
                self.allocate()
        self.assertFalse(Contribution.objects.exists())

    def test_unconfigured_amount_blocks_ledger_creation(self):
        with override_settings(HELP_LIFEPLUS={**CONFIG, 'CONTRIBUTION_AMOUNT': '0.00'}):
            with self.assertRaises(ConfigurationError):
                create_ledger(self.members[0])

    def test_blacklist_applies_to_stale_objects_and_pending_activation(self):
        pending = create_ledger(self.members[1], activate=False)
        Member.objects.filter(pk=self.members[1].pk).update(blacklisted=True)
        with self.assertRaises(MemberIneligible):
            activate_ledger(pending)
        with self.assertRaises(MemberIneligible):
            self.allocate()
        pending.refresh_from_db()
        self.assertEqual(pending.status, Ledger.Status.PENDING)

    def test_ineligible_beneficiary_is_skipped_in_fifo_order(self):
        Member.objects.filter(pk=self.members[0].pk).update(is_active=False)
        self.assertEqual(self.allocate().beneficiary_ledger_id, self.other.pk)

    def test_admin_creates_valid_ledger_and_cannot_reassign_or_delete(self):
        request = RequestFactory().post('/admin/')
        request.user = self.operator
        model_admin = LedgerAdmin(Ledger, admin.site)
        form = model_admin.get_form(request)(data={'member': self.members[0].pk})
        self.assertTrue(form.is_valid(), form.errors)
        ledger = form.save(commit=False)
        model_admin.save_model(request, ledger, form, change=False)
        self.assertTrue(ledger.ledger_number)
        self.assertEqual(ledger.status, Ledger.Status.ACTIVE)
        self.assertEqual(ledger.stage_progress.count(), 1)
        payout = self.payout()
        change_form = model_admin.get_form(request, self.target)(data={'member': self.members[2].pk}, instance=self.target)
        self.assertNotIn('member', change_form.fields)
        self.assertTrue(change_form.is_valid())
        model_admin.save_model(request, change_form.save(commit=False), change_form, change=True)
        payout.refresh_from_db()
        self.assertEqual(payout.ledger.member_id, self.members[0].pk)
        self.assertFalse(model_admin.has_delete_permission(request, ledger))

    def test_manual_payout_requires_reference_and_conflicting_replay_is_rejected(self):
        payout = approve_payout(self.payout(), self.operator)
        for value in ('', '  ', [], 'x' * 101):
            with self.subTest(value=value), self.assertRaises(ValueError):
                mark_payout_paid(payout, self.operator, payment_reference=value)
        payout.refresh_from_db()
        self.assertEqual(payout.status, Payout.Status.APPROVED)
        paid = mark_payout_paid(payout, self.operator, payment_reference='BANK-PAID')
        self.assertEqual(mark_payout_paid(paid, self.operator, payment_reference='BANK-PAID').pk, paid.pk)
        with self.assertRaises(ValueError):
            mark_payout_paid(paid, self.operator, payment_reference='DIFFERENT')

    def test_payment_retry_uses_stable_provider_identity_after_rollback(self):
        payout = approve_payout(self.payout(), self.operator)
        with override_settings(HELP_LIFEPLUS={**CONFIG, 'PAYMENT_HANDLER': 'configured'}):
            with patch('apps.hlp_payouts.services.record_external_payment', return_value='PROVIDER-PAID') as handler:
                with patch('apps.hlp_payouts.services.audit_event', side_effect=RuntimeError('DB audit failure')):
                    with self.assertRaises(RuntimeError):
                        mark_payout_paid(payout, self.operator)
                payout.refresh_from_db()
                self.assertEqual(payout.status, Payout.Status.APPROVED)
                self.assertEqual(mark_payout_paid(payout, self.operator).status, Payout.Status.PAID)
                self.assertEqual([call.kwargs['idempotency_key'] for call in handler.call_args_list], [payout.reference] * 2)

    def test_failed_payment_adapter_leaves_payout_approved(self):
        payout = approve_payout(self.payout(), self.operator)
        with override_settings(HELP_LIFEPLUS={**CONFIG, 'PAYMENT_HANDLER': 'configured'}):
            with patch('apps.hlp_payouts.services.record_external_payment', return_value=None):
                with self.assertRaises(ValueError):
                    mark_payout_paid(payout, self.operator, payment_reference='CLAIMED')
        payout.refresh_from_db()
        self.assertEqual(payout.status, Payout.Status.APPROVED)

    def test_management_api_records_payment_and_rejects_conflicting_replay(self):
        self.client.force_login(self.operator)
        url = reverse('hlp_api:admin_record_contribution')
        body = {'source_ledger_id': self.source.pk, 'payment_reference': 'API-BANK', 'idempotency_key': 'api-key', 'amount': '25.00'}
        first = self.client.post(url, body, content_type='application/json')
        self.assertEqual(first.status_code, 200)
        self.assertEqual(self.client.post(url, body, content_type='application/json').json()['id'], first.json()['id'])
        body['amount'] = '26'
        self.assertEqual(self.client.post(url, body, content_type='application/json').status_code, 409)

    def test_api_rejects_non_object_json_and_member_mutations(self):
        self.client.force_login(self.operator)
        payout = self.payout()
        for url in (reverse('hlp_api:payout_action', args=(payout.pk, 'mark-paid')), reverse('hlp_api:admin_record_contribution'), reverse('hlp_api:admin_create_ledger')):
            self.assertEqual(self.client.post(url, '[]', content_type='application/json').status_code, 400)
        self.client.force_login(self.members[0].user)
        self.assertEqual(self.client.post(reverse('hlp_api:admin_create_ledger'), {'member_id': self.members[0].pk}, content_type='application/json').status_code, 403)

    def test_management_ledger_creation_and_csrf_protection(self):
        self.client.force_login(self.operator)
        url = reverse('hlp_api:admin_create_ledger')
        response = self.client.post(url, {'member_id': self.members[0].pk}, content_type='application/json')
        self.assertEqual(response.status_code, 201)
        ledger = Ledger.objects.get(pk=response.json()['id'])
        self.assertEqual(ledger.stage_progress.count(), 1)
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.operator)
        self.assertEqual(csrf_client.post(url, {'member_id': self.members[0].pk}, content_type='application/json').status_code, 403)

    def test_configuration_check_reports_invalid_handler_and_member_field(self):
        with override_settings(HELP_LIFEPLUS={**CONFIG, 'PAYMENT_HANDLER': 'missing.function', 'MEMBER_USER_FIELD': 'missing'}):
            self.assertEqual({issue.id for issue in check_configuration(None)}, {'hlp.E001', 'hlp.E002'})

    def test_non_naira_currency_blocks_new_ledgers(self):
        with override_settings(HELP_LIFEPLUS={**CONFIG, 'CURRENCY': 'USD'}):
            self.assertEqual({issue.id for issue in check_configuration(None)}, {'hlp.E003'})
            with self.assertRaises(ConfigurationError):
                currency()
            with self.assertRaises(ConfigurationError):
                create_ledger(self.members[0])

    def test_notification_rollback_retry_and_deduplication(self):
        from apps.hlp_core.services import notify_member
        before = NotificationDelivery.objects.count()
        with self.assertRaises(RuntimeError), transaction.atomic():
            notify_member(self.members[0], 'rollback')
            raise RuntimeError('rollback')
        self.assertEqual(NotificationDelivery.objects.count(), before)
        event = notify_member(self.members[0], 'retry')
        with override_settings(HELP_LIFEPLUS={**CONFIG, 'NOTIFICATION_HANDLER': __name__ + '.failed_notification'}):
            self.assertFalse(deliver_notification(event.pk))
        event.refresh_from_db()
        self.assertIsNone(event.sent_at)
        self.assertEqual(event.attempts, 1)
        self.assertEqual(event.last_error, 'RuntimeError')
        NotificationDelivery.objects.filter(pk=event.pk).update(next_attempt_at=timezone.now())
        with override_settings(HELP_LIFEPLUS={**CONFIG, 'NOTIFICATION_HANDLER': __name__ + '.successful_notification'}):
            call_command('hlp_deliver_notifications')
            self.assertFalse(deliver_notification(event.pk))
        event.refresh_from_db()
        self.assertIsNotNone(event.sent_at)
        self.assertEqual(event.attempts, 2)


class PluginMigrationUpgradeTests(TransactionTestCase):
    def test_upgrade_preserves_existing_contributions_without_inventing_evidence(self):
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes()
        previous = [('hlp_contributions', '0003_contribution_hlp_contribution_amount_positive'),
                    ('hlp_ledgers', '0002_stage_hlp_stage_gross_covers_deduction_and_more'),
                    ('hlp_notifications', None)]
        try:
            executor.migrate(previous)
            state = executor.loader.project_state([node for node in previous if node[1]])
            old = state.apps
            user = old.get_model('accounts', 'User').objects.create(username='legacy', email='legacy@example.test')
            member = old.get_model('members', 'Member').objects.create(user_id=user.pk, membership_number='LEGACY')
            stage = old.get_model('hlp_ledgers', 'Stage').objects.create(number=2, name='Legacy', required_contributions=4)
            ledger_model = old.get_model('hlp_ledgers', 'Ledger')
            source = ledger_model.objects.create(member_id=member.pk, ledger_number='LEGACY-S', current_stage_id=stage.pk)
            target = ledger_model.objects.create(member_id=member.pk, ledger_number='LEGACY-T', current_stage_id=stage.pk)
            contribution = old.get_model('hlp_contributions', 'Contribution').objects.create(
                reference='LEGACY-PAYMENT', source_ledger_id=source.pk, beneficiary_ledger_id=target.pk,
                stage_id=stage.pk, amount='25.00', idempotency_key='legacy-key',
            )
            executor = MigrationExecutor(connection)
            executor.migrate(latest)
            migrated = Contribution.objects.get(pk=contribution.pk)
            self.assertEqual(migrated.reference, 'LEGACY-PAYMENT')
            self.assertEqual(migrated.amount, Decimal('25.00'))
            self.assertIsNone(migrated.payment_reference)
            self.assertEqual(Ledger.objects.count(), 2)
        finally:
            MigrationExecutor(connection).migrate(latest)
