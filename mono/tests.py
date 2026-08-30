from datetime import date
from decimal import Decimal
from django.test import TestCase
from django.contrib.auth import get_user_model
from mono.models import LinkedBankAccount, BankStatementSnapshot, TransactionBankCheck
from mono.matching import normalise_statement, find_matches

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


def _line(d, kind, amt, narr="", bal="0", ref="r"):
    from datetime import date as _date
    from decimal import Decimal as _D
    return {"date": _date(2026, 8, d), "type": kind, "amount": _D(str(amt)),
            "narration": narr, "balance": _D(bal), "mono_ref": ref}


class FindMatchesTests(TestCase):
    def setUp(self):
        from datetime import date
        self.window = dict(on_or_after=date(2026, 8, 1), on_or_before=date(2026, 8, 6))

    def test_exact_amount_and_window_credit_only(self):
        lines = [
            _line(3, "credit", 15000, "TRF ADA REF SV-9001", ref="a"),
            _line(3, "debit", 15000, "should be ignored", ref="b"),
            _line(9, "credit", 15000, "out of window", ref="c"),
            _line(3, "credit", 15001, "wrong amount", ref="d"),
        ]
        res = find_matches(lines, direction="credit", amount=Decimal("15000"),
                           narration_terms=["SV-9001", "ADA"], **self.window)
        self.assertEqual([r["line"]["mono_ref"] for r in res], ["a"])
        self.assertEqual(res[0]["strength"], "strong")

    def test_amount_tolerance(self):
        lines = [_line(3, "credit", 14990, "bank fee took 10", ref="a")]
        none_ = find_matches(lines, direction="credit", amount=Decimal("15000"),
                             narration_terms=[], **self.window)
        self.assertEqual(none_, [])
        some = find_matches(lines, direction="credit", amount=Decimal("15000"),
                            narration_terms=[], amount_tolerance=Decimal("20"), **self.window)
        self.assertEqual(len(some), 1)
        self.assertEqual(some[0]["strength"], "weak")

    def test_multiple_candidates_sorted_strong_first(self):
        lines = [
            _line(2, "credit", 5000, "random", ref="weak"),
            _line(4, "credit", 5000, "TRF FROM MUSA 08031234567", ref="strong"),
        ]
        res = find_matches(lines, direction="credit", amount=Decimal("5000"),
                           narration_terms=["MUSA", "08031234567"], **self.window)
        self.assertEqual([r["line"]["mono_ref"] for r in res], ["strong", "weak"])

    def test_debit_direction_for_payouts(self):
        lines = [_line(3, "debit", 20000, "DISBURSEMENT LN-77", ref="a")]
        res = find_matches(lines, direction="debit", amount=Decimal("20000"),
                           narration_terms=["LN-77"], **self.window)
        self.assertEqual(len(res), 1)

    def test_no_lines(self):
        self.assertEqual(
            find_matches([], direction="credit", amount=Decimal("1"),
                        narration_terms=[], **self.window), [])
