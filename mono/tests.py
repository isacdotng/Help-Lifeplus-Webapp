from datetime import date
from django.test import TestCase
from django.contrib.auth import get_user_model
from mono.models import LinkedBankAccount, BankStatementSnapshot, TransactionBankCheck

User = get_user_model()


class ModelTests(TestCase):
    def test_linked_account_defaults_and_str(self):
        acc = LinkedBankAccount.objects.create(
            label="Ordinary savings", purpose="savings_deposit",
            mono_account_id="mono-123", institution_name="GTBank",
            account_name="HELP LIFEPLUS COOP", account_number_masked="****6789",
        )
        self.assertEqual(acc.token_status, "ok")
        self.assertTrue(acc.is_active)
        self.assertIn("Ordinary savings", str(acc))

    def test_snapshot_and_check_link_to_a_transaction(self):
        acc = LinkedBankAccount.objects.create(
            label="L", purpose="loan_repayment", mono_account_id="m",
            institution_name="x", account_name="y", account_number_masked="z",
        )
        snap = BankStatementSnapshot.objects.create(
            linked_account=acc, from_date=date(2026, 8, 1), to_date=date(2026, 8, 31),
            transactions=[], raw={}, status="ready",
        )
        user = User.objects.create_user(first_name="A", last_name="B", username="a", email="a@e.com", password="p")
        chk = TransactionBankCheck.objects.create(
            target=acc, snapshot=snap, result="no_match", matched_lines=[], run_by=user,
        )  # target can be any model; using acc here just to exercise the GFK
        self.assertEqual(chk.result, "no_match")
