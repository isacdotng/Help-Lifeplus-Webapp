from datetime import date
from decimal import Decimal
from django.test import TestCase
from django.contrib.auth import get_user_model
from mono.models import LinkedBankAccount, BankStatementSnapshot, TransactionBankCheck
from mono.matching import normalise_statement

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


class NormaliseTests(TestCase):
    RAW = {"data": [
        {"date": "2026-08-03T00:00:00.000Z", "type": "credit", "amount": 15000,
         "balance": 42000, "narration": "TRF FROM ADA LOVELACE REF SV-9001", "_id": "a1"},
        {"date": "2026-08-04", "type": "debit", "amount": "2500.50",
         "narration": "POS PURCHASE"},
        {"type": "credit", "amount": None, "narration": "junk"},  # dropped
    ]}

    def test_maps_and_filters(self):
        lines = normalise_statement(self.RAW)
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0]["date"], date(2026, 8, 3))
        self.assertEqual(lines[0]["type"], "credit")
        self.assertEqual(lines[0]["amount"], Decimal("15000"))
        self.assertEqual(lines[0]["balance"], Decimal("42000"))
        self.assertEqual(lines[0]["mono_ref"], "a1")
        self.assertEqual(lines[1]["amount"], Decimal("2500.50"))
        self.assertEqual(lines[1]["balance"], Decimal("0"))

    def test_empty_or_missing_data(self):
        self.assertEqual(normalise_statement({}), [])
        self.assertEqual(normalise_statement({"data": None}), [])
