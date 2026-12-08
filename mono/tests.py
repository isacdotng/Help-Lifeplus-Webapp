from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from django.test import TestCase, override_settings
from django.contrib.auth import get_user_model
from django.utils import timezone
from mono.models import LinkedBankAccount, BankStatementSnapshot, TransactionBankCheck
from mono.matching import normalise_statement, find_matches, deserialize_lines
from mono import services

User = get_user_model()


class ModelTests(TestCase):
    def test_linked_account_defaults_and_str(self):
        acc = LinkedBankAccount.objects.create(
            label="Ordinary savings", purpose="savings_deposit",
            mono_account_id="mono-123", institution_name="GTBank",
            account_name="Help-LifePlus Cooperative", account_number_masked="****6789",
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


from unittest.mock import patch, MagicMock  # noqa: E402

import requests  # noqa: E402

from mono.client import MonoClient, MonoAPIError  # noqa: E402


def _resp(status, json_body):
    r = MagicMock()
    r.status_code = status
    r.json.return_value = json_body
    return r


class MonoClientTests(TestCase):
    @patch("mono.client.requests.request")
    def test_get_statement_ok(self, mock_req):
        mock_req.return_value = _resp(200, {"data": [{"amount": 1}]})
        out = MonoClient(secret_key="s").get_statement("acc", "1month")
        self.assertEqual(out, {"data": [{"amount": 1}]})
        self.assertEqual(mock_req.call_args.args[0], "GET")
        self.assertIn("acc/statement", mock_req.call_args.args[1])
        self.assertEqual(mock_req.call_args.kwargs["headers"]["mono-sec-key"], "s")

    @patch("mono.client.time.sleep", lambda *a, **k: None)
    @patch("mono.client.requests.request")
    def test_retries_once_on_500_then_raises(self, mock_req):
        mock_req.side_effect = [_resp(500, {}), _resp(503, {"message": "down"})]
        with self.assertRaises(MonoAPIError) as ctx:
            MonoClient(secret_key="s").get_statement("acc", "1month")
        self.assertEqual(mock_req.call_count, 2)
        self.assertEqual(ctx.exception.status, 503)

    @patch("mono.client.requests.request")
    def test_400_raises_without_leaking_secret(self, mock_req):
        mock_req.return_value = _resp(400, {"message": "bad", "code": "INVALID"})
        with self.assertRaises(MonoAPIError) as ctx:
            MonoClient(secret_key="supersecret").get_statement("acc", "1month")
        self.assertNotIn("supersecret", str(ctx.exception))
        self.assertEqual(ctx.exception.code, "INVALID")

    @patch("mono.client.requests.request")
    def test_exchange_code(self, mock_req):
        mock_req.return_value = _resp(200, {"id": "acc-9"})
        self.assertEqual(
            MonoClient(secret_key="s").exchange_code("code123"), "acc-9"
        )
        self.assertEqual(mock_req.call_args.args[0], "POST")

    @patch("mono.client.requests.request")
    def test_get_account(self, mock_req):
        mock_req.return_value = _resp(200, {"id": "acc"})
        MonoClient(secret_key="s").get_account("acc")
        self.assertEqual(mock_req.call_args.args[0], "GET")
        self.assertTrue(mock_req.call_args.args[1].endswith("/accounts/acc"))

    @patch("mono.client.requests.request")
    def test_transport_error_raises_without_leaking_secret_or_host(self, mock_req):
        mock_req.side_effect = requests.ConnectionError(
            "HTTPSConnectionPool(host='api.withmono.com'): "
            "url: /accounts/acc?mono-sec-key=supersecret"
        )
        with self.assertRaises(MonoAPIError) as ctx:
            MonoClient(secret_key="supersecret").get_account("acc")
        exc = ctx.exception
        self.assertNotIn("supersecret", str(exc))
        self.assertNotIn("api.withmono.com", str(exc))
        self.assertEqual(exc.status, 0)
        self.assertEqual(exc.code, "transport")
        self.assertIsNone(exc.__cause__)


class VerificationPropertyTests(TestCase):
    def test_latest_check_is_exposed(self):
        from django.contrib.contenttypes.models import ContentType
        # Build a minimal SavingsTransaction; reuse loans/tests or savings helpers if present.
        from savings.models import PaymentAccount, SavingsPlan, SavingsTransaction
        acct = PaymentAccount.objects.create(plan_type="Ordinary", account_name="c",
                                             account_number="1", bank_name="b")
        u = User.objects.create_user(first_name="A", last_name="B", username="m", email="m@e.com", password="p")
        plan = SavingsPlan.objects.create(user=u, plan_type="Ordinary",
                                          payment_account=acct, amount=0, status="active")
        txn = SavingsTransaction.objects.create(savings_plan=plan, transaction_type="deposit",
                                                amount=100, reference_number="SV-1")
        self.assertIsNone(txn.mono_verification)
        acc = LinkedBankAccount.objects.create(label="L", purpose="savings_deposit",
              mono_account_id="m", institution_name="x", account_name="y",
              account_number_masked="z")
        snap = BankStatementSnapshot.objects.create(linked_account=acc, transactions=[], raw={})
        TransactionBankCheck.objects.create(target=txn, snapshot=snap, result="no_match",
                                            matched_lines=[], run_by=u)
        latest = TransactionBankCheck.objects.create(target=txn, snapshot=snap,
                                            result="matched", matched_lines=[{"x": 1}], run_by=u)
        txn.refresh_from_db()
        self.assertEqual(txn.mono_verification.pk, latest.pk)
        self.assertEqual(txn.mono_verification.result, "matched")


class RefreshSnapshotTests(TestCase):
    def setUp(self):
        self.acc = LinkedBankAccount.objects.create(
            label="L", purpose="savings_deposit", mono_account_id="acc-1",
            institution_name="x", account_name="y", account_number_masked="z")

    @patch("mono.services.MonoClient")
    def test_fetches_normalises_and_stores(self, MockClient):
        MockClient.return_value.get_statement.return_value = {
            "data": [{"date": "2026-08-03", "type": "credit", "amount": 15000,
                      "balance": 20000, "narration": "TRF", "_id": "x1"}]}
        snap = services.refresh_snapshot(self.acc, force=True)
        self.assertEqual(snap.status, "ready")
        self.assertEqual(len(snap.transactions), 1)
        self.acc.refresh_from_db()
        self.assertIsNotNone(self.acc.last_refreshed_at)

    @patch("mono.services.MonoClient")
    def test_uses_cache_within_max_age(self, MockClient):
        MockClient.return_value.get_statement.return_value = {"data": []}
        first = services.refresh_snapshot(self.acc, force=True)
        again = services.refresh_snapshot(self.acc, force=False)
        self.assertEqual(first.pk, again.pk)
        self.assertEqual(MockClient.return_value.get_statement.call_count, 1)

    @patch("mono.services.MonoClient")
    def test_auth_error_marks_reauth(self, MockClient):
        MockClient.return_value.get_statement.side_effect = MonoAPIError(401, "unauth", "expired")
        snap = services.refresh_snapshot(self.acc, force=True)
        self.assertEqual(snap.status, "failed")
        self.acc.refresh_from_db()
        self.assertEqual(self.acc.token_status, "reauth_required")


class RefreshSnapshotParseFailureTests(TestCase):
    """BLOCKING 2: a Mono payload that violates the (unverified) statement
    contract must NOT escape refresh_snapshot as a 500. It writes a `failed`
    snapshot (or safely drops the bad rows) -- never raises."""

    def setUp(self):
        self.acc = LinkedBankAccount.objects.create(
            label="L", purpose="savings_deposit", mono_account_id="acc-1",
            institution_name="x", account_name="y", account_number_masked="z")

    @patch("mono.services.MonoClient")
    def test_rows_list_of_non_dicts_fails_cleanly(self, MockClient):
        MockClient.return_value.get_statement.return_value = {"data": ["garbage"]}
        snap = services.refresh_snapshot(self.acc, force=True)
        self.assertEqual(snap.status, "failed")
        self.assertEqual(snap.transactions, [])
        self.assertEqual(snap.raw, {})

    @patch("mono.services.MonoClient")
    def test_data_not_a_list_is_treated_as_no_rows(self, MockClient):
        MockClient.return_value.get_statement.return_value = {"data": "garbage"}
        snap = services.refresh_snapshot(self.acc, force=True)
        self.assertEqual(snap.status, "ready")
        self.assertEqual(len(snap.transactions), 0)

    @patch("mono.services.MonoClient")
    def test_nan_amount_row_is_dropped_not_500(self, MockClient):
        MockClient.return_value.get_statement.return_value = {"data": [{
            "date": "2026-08-03", "type": "credit", "amount": "NaN",
            "balance": 1, "narration": "x", "_id": "z"}]}
        snap = services.refresh_snapshot(self.acc, force=True)
        self.assertEqual(snap.status, "ready")
        self.assertEqual(len(snap.transactions), 0)

    @patch("mono.services.MonoClient")
    def test_failed_error_is_class_name_only_no_digits(self, MockClient):
        MockClient.return_value.get_statement.return_value = {"data": [12345]}
        snap = services.refresh_snapshot(self.acc, force=True)
        self.assertEqual(snap.status, "failed")
        self.assertFalse(any(c.isdigit() for c in snap.error))
        self.assertEqual(snap.error, "could not parse statement: AttributeError")
        self.acc.refresh_from_db()
        self.assertNotEqual(self.acc.token_status, "reauth_required")


class DeserializeLinesTests(TestCase):
    def test_round_trips_one_line(self):
        acc = LinkedBankAccount.objects.create(
            label="L", purpose="savings_deposit", mono_account_id="acc-1",
            institution_name="x", account_name="y", account_number_masked="z")
        line = {"date": date(2026, 8, 3), "type": "credit",
                "amount": Decimal("15000.00"), "narration": "TRF",
                "balance": Decimal("20000.00"), "mono_ref": "x1"}
        snap = BankStatementSnapshot.objects.create(
            linked_account=acc,
            transactions=[{**line, "date": line["date"].isoformat(),
                           "amount": str(line["amount"]),
                           "balance": str(line["balance"])}],
            raw={}, status="ready")
        out = deserialize_lines(snap)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0], line)


@override_settings(MONO_RECONCILIATION_ENABLED=True)
class RunBankCheckTests(TestCase):
    def _savings_txn(self, amount, ref, first="Ada", last="Lovelace"):
        from savings.models import PaymentAccount, SavingsPlan, SavingsTransaction
        pa = PaymentAccount.objects.create(plan_type="Ordinary", account_name="c",
                                           account_number="1", bank_name="b")
        u = User.objects.create_user(username=ref, email=f"{ref}@e.com", password="p",
                                     first_name=first, last_name=last)
        plan = SavingsPlan.objects.create(user=u, plan_type="Ordinary",
                                          payment_account=pa, amount=0, status="active")
        return SavingsTransaction.objects.create(savings_plan=plan,
                transaction_type="deposit", amount=amount, reference_number=ref)

    def test_unavailable_when_no_linked_account(self):
        from mono.services import run_bank_check
        txn = self._savings_txn(Decimal("15000"), "SV-1")
        chk = run_bank_check(txn, actor=txn.savings_plan.user)
        self.assertEqual(chk.result, "unavailable")

    @patch("mono.services.MonoClient")
    def test_matched_when_credit_line_present(self, MockClient):
        from mono.services import run_bank_check
        MockClient.return_value.get_statement.return_value = {"data": [{
            "date": timezone.now().date().isoformat(), "type": "credit", "amount": 15000,
            "balance": 1, "narration": "TRF FROM ADA LOVELACE SV-2", "_id": "x"}]}
        LinkedBankAccount.objects.create(label="Ord", purpose="savings_deposit",
            mono_account_id="acc", institution_name="i", account_name="n",
            account_number_masked="m")
        txn = self._savings_txn(Decimal("15000"), "SV-2")
        chk = run_bank_check(txn, actor=txn.savings_plan.user)
        self.assertEqual(chk.result, "matched")
        self.assertEqual(len(chk.matched_lines), 1)

    @patch("mono.services.MonoClient")
    def test_no_match_when_amount_wrong(self, MockClient):
        from mono.services import run_bank_check
        MockClient.return_value.get_statement.return_value = {"data": [{
            "date": timezone.now().date().isoformat(), "type": "credit", "amount": 999,
            "balance": 1, "narration": "x", "_id": "y"}]}
        LinkedBankAccount.objects.create(label="Ord", purpose="savings_deposit",
            mono_account_id="acc", institution_name="i", account_name="n",
            account_number_masked="m")
        txn = self._savings_txn(Decimal("15000"), "SV-3")
        chk = run_bank_check(txn, actor=txn.savings_plan.user)
        self.assertEqual(chk.result, "no_match")

    @patch("mono.services.MonoClient")
    def test_matched_line_carries_narration_verbatim(self, MockClient):
        """BLOCKING 1: the server must not mangle/strip bank narration -- the
        matched line reaches the client (and its innerHTML-free renderer)
        with any markup intact. Escaping is the client's job."""
        from mono.services import run_bank_check
        payload = "TRF FROM ADA LOVELACE SV-9 <img src=x onerror=alert(1)>"
        MockClient.return_value.get_statement.return_value = {"data": [{
            "date": timezone.now().date().isoformat(), "type": "credit",
            "amount": 15000, "balance": 1, "narration": payload, "_id": "x"}]}
        LinkedBankAccount.objects.create(label="Ord", purpose="savings_deposit",
            mono_account_id="acc", institution_name="i", account_name="n",
            account_number_masked="m")
        txn = self._savings_txn(Decimal("15000"), "SV-9")
        chk = run_bank_check(txn, actor=txn.savings_plan.user)
        self.assertEqual(chk.result, "matched")
        self.assertEqual(chk.matched_lines[0]["narration"], payload)


@override_settings(MONO_RECONCILIATION_ENABLED=True)
class ConnectViewsTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            first_name="Ad", last_name="Min", username="ad", email="ad@e.com", password="p")
        self.admin.role = 2
        self.admin.is_staff = True
        self.admin.is_active = True
        self.admin.save()
        self.member = User.objects.create_user(
            first_name="Mem", last_name="Ber", username="mb", email="mb@e.com", password="p")
        self.member.role = 1
        self.member.is_active = True
        self.member.save()

    def test_list_is_staff_only(self):
        self.client.force_login(self.member)
        self.assertNotEqual(self.client.get("/mono/accounts/").status_code, 200)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get("/mono/accounts/").status_code, 200)

    @patch("mono.views.MonoClient")
    def test_connect_stores_linked_account(self, MockClient):
        inst = MockClient.return_value
        inst.exchange_code.return_value = "acc-1"
        inst.get_account.return_value = {"account": {
            "institution": {"name": "GTBank"}, "name": "COOP OPS",
            "accountNumber": "0123456789"}}
        self.client.force_login(self.admin)
        resp = self.client.post("/mono/accounts/connect/", {
            "code": "c", "label": "Ordinary savings", "purpose": "savings_deposit"})
        self.assertIn(resp.status_code, (200, 302))
        acc = LinkedBankAccount.objects.get()
        self.assertEqual(acc.mono_account_id, "acc-1")
        self.assertEqual(acc.institution_name, "GTBank")
        self.assertEqual(acc.account_number_masked, "******6789")
        self.assertEqual(acc.connected_by, self.admin)

    def test_remove_deactivates_and_drops_snapshots(self):
        acc = LinkedBankAccount.objects.create(
            label="L", purpose="savings_deposit", mono_account_id="m",
            institution_name="x", account_name="y", account_number_masked="z")
        BankStatementSnapshot.objects.create(linked_account=acc, transactions=[], raw={})
        self.client.force_login(self.admin)
        self.client.post(f"/mono/accounts/{acc.pk}/remove/")
        acc.refresh_from_db()
        self.assertFalse(acc.is_active)
        self.assertEqual(acc.snapshots.count(), 0)


@override_settings(MONO_RECONCILIATION_ENABLED=True)
class CheckEndpointTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(username="ad2", email="ad2@e.com",
                                              password="p", first_name="A", last_name="B")
        self.admin.role = 2; self.admin.is_staff = True; self.admin.is_active = True
        self.admin.save()

    def _txn(self):
        from savings.models import PaymentAccount, SavingsPlan, SavingsTransaction
        pa = PaymentAccount.objects.create(plan_type="Ordinary", account_name="c",
              account_number="1", bank_name="b")
        u = User.objects.create_user(username="mm", email="mm@e.com", password="p",
              first_name="A", last_name="B")
        u.is_active = True
        u.save()
        plan = SavingsPlan.objects.create(user=u, plan_type="Ordinary",
              payment_account=pa, amount=0, status="active")
        return SavingsTransaction.objects.create(savings_plan=plan,
              transaction_type="deposit", amount=100, reference_number="SVX")

    def test_staff_only_and_returns_result(self):
        txn = self._txn()
        r = self.client.post(f"/mono/check/savings/{txn.pk}/")
        self.assertIn(r.status_code, (302, 403))       # not logged in / not staff
        self.client.force_login(self.admin)
        r = self.client.post(f"/mono/check/savings/{txn.pk}/")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["result"], "unavailable")  # no linked account
        from mono.models import TransactionBankCheck
        self.assertEqual(TransactionBankCheck.objects.count(), 1)


class FlagOffTests(TestCase):
    """BLOCKING 3: with MONO_RECONCILIATION_ENABLED off (the default for every
    current deployment) the whole feature is inert -- every route 404s (not
    403: it must not advertise its existence) and no bank check is recorded."""

    def setUp(self):
        self.admin = User.objects.create_user(
            username="adoff", email="adoff@e.com", password="p",
            first_name="A", last_name="B")
        self.admin.role = 2
        self.admin.is_staff = True
        self.admin.is_active = True
        self.admin.save()

    def test_flag_default_is_false(self):
        from django.conf import settings
        self.assertFalse(settings.MONO_RECONCILIATION_ENABLED)

    def test_list_route_404s_for_admin(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get("/mono/accounts/").status_code, 404)

    def test_connect_route_404s_for_admin(self):
        self.client.force_login(self.admin)
        self.assertEqual(
            self.client.post("/mono/accounts/connect/", {
                "code": "c", "label": "L", "purpose": "savings_deposit"}).status_code,
            404)

    def test_check_route_404s_and_records_nothing(self):
        from savings.models import PaymentAccount, SavingsPlan, SavingsTransaction
        pa = PaymentAccount.objects.create(plan_type="Ordinary", account_name="c",
              account_number="1", bank_name="b")
        u = User.objects.create_user(username="mmoff", email="mmoff@e.com",
              password="p", first_name="A", last_name="B")
        plan = SavingsPlan.objects.create(user=u, plan_type="Ordinary",
              payment_account=pa, amount=0, status="active")
        txn = SavingsTransaction.objects.create(savings_plan=plan,
              transaction_type="deposit", amount=100, reference_number="SVOFF")
        self.client.force_login(self.admin)
        r = self.client.post(f"/mono/check/savings/{txn.pk}/")
        self.assertEqual(r.status_code, 404)
        self.assertEqual(TransactionBankCheck.objects.count(), 0)


class MonoSettingsTests(TestCase):
    def test_amount_tolerance_is_decimal(self):
        from django.conf import settings
        self.assertIsInstance(settings.MONO_MATCH_AMOUNT_TOLERANCE, Decimal)


class TemplateTests(TestCase):
    """The admin transaction pages must carry the shared 'Check against bank'
    panel and must not reference the removed verify-with-mono endpoint/attrs."""

    TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"

    def _read(self, relpath):
        return (self.TEMPLATES_DIR / relpath).read_text()

    def test_shared_panel_exists_and_uses_live_endpoints(self):
        panel = self._read("mono/_check_panel.html")
        self.assertIn("Check against bank", panel)
        self.assertIn("mono:check_savings", panel)
        self.assertIn("mono:check_loan", panel)
        self.assertNotIn("/api/mono/verify-transaction/", panel)

    def test_loan_txn_detail_has_panel_not_dead_refs(self):
        src = self._read("loans/admin/loan_transaction_detail.html")
        self.assertIn("mono/_check_panel.html", src)
        self.assertNotIn("/api/mono/verify-transaction/", src)
        self.assertNotIn("verify-mono", src)
        self.assertNotIn("mono_account", src)

    def test_loan_txn_form_has_panel_not_dead_refs(self):
        src = self._read("loans/admin/loan_transaction_form.html")
        self.assertIn("mono/_check_panel.html", src)
        self.assertNotIn("/api/mono/verify-transaction/", src)
        self.assertNotIn("verify-mono", src)
        self.assertNotIn("mono_account", src)

    def test_loan_txn_form_template_compiles(self):
        # The form template pulls in the panel include and uses `intcomma`,
        # so it must `{% load humanize %}` -- otherwise every render 500s and
        # the panel is unreachable. get_template() does a full parse.
        from django.template.loader import get_template

        get_template("loans/admin/loan_transaction_form.html")

    def test_savings_txn_detail_has_panel(self):
        src = self._read("savings/admin/transaction_detail.html")
        self.assertIn("mono/_check_panel.html", src)

    def test_loan_application_detail_drops_monoaccount(self):
        src = self._read("loans/admin/loan_application_detail.html")
        self.assertNotIn("monoaccount", src)
        self.assertNotIn("mono_account", src)

    def test_check_panel_script_has_no_innerhtml(self):
        """BLOCKING 1: bank narration is attacker-controlled. The result
        renderer must build DOM with createElement/textContent -- no
        `innerHTML` assignment anywhere in the panel."""
        panel = self._read("mono/_check_panel.html")
        self.assertNotIn("innerHTML", panel)
        self.assertIn("createElement", panel)
        self.assertIn("textContent", panel)

    def test_nav_bank_data_link_is_flag_guarded(self):
        """BLOCKING 3: Bank Data requires both legacy navigation and Mono."""
        src = self._read("includes/admin_nav.html")
        i = src.index("mono:accounts")
        guard = src.rindex("{% if LEGACY_FINANCE_NAV_ENABLED and MONO_RECONCILIATION_ENABLED %}", 0, i)
        endif = src.index("{% endif %}", i)
        self.assertLess(guard, i)
        self.assertLess(i, endif)

    def test_three_panel_includes_are_flag_guarded(self):
        """BLOCKING 3: each _check_panel.html include sits inside an
        {% if MONO_RECONCILIATION_ENABLED %} guard."""
        for relpath in ("loans/admin/loan_transaction_detail.html",
                        "loans/admin/loan_transaction_form.html",
                        "savings/admin/transaction_detail.html"):
            src = self._read(relpath)
            i = src.index("mono/_check_panel.html")
            guard = src.rindex("{% if MONO_RECONCILIATION_ENABLED %}", 0, i)
            endif = src.index("{% endif %}", i)
            self.assertLess(guard, i, relpath)
            self.assertLess(i, endif, relpath)


class PurgeCommandTests(TestCase):
    def test_purges_old_raw_and_extra_snapshots(self):
        from django.core.management import call_command
        acc = LinkedBankAccount.objects.create(label="L", purpose="savings_deposit",
              mono_account_id="m", institution_name="x", account_name="y",
              account_number_masked="z")
        old = BankStatementSnapshot.objects.create(linked_account=acc, transactions=[],
              raw={"big": "blob"}, status="ready")
        BankStatementSnapshot.objects.filter(pk=old.pk).update(
            fetched_at=timezone.now() - timedelta(days=120))
        newer = BankStatementSnapshot.objects.create(linked_account=acc, transactions=[],
              raw={"x": 1}, status="ready")
        call_command("mono_purge_snapshots")
        self.assertFalse(BankStatementSnapshot.objects.filter(pk=old.pk).exists())
        newer.refresh_from_db()
        self.assertEqual(newer.raw, {"x": 1})   # latest, recent -> kept intact

    def test_keeps_latest_ready_when_newest_row_is_failed(self):
        """FOLD-IN A: a recent `failed` row (Mono outage) must not cause the
        last good `ready` statement to be purged, even if that ready one is
        past the retention cutoff."""
        from django.core.management import call_command
        acc = LinkedBankAccount.objects.create(label="L", purpose="savings_deposit",
              mono_account_id="m", institution_name="x", account_name="y",
              account_number_masked="z")
        ready_old = BankStatementSnapshot.objects.create(linked_account=acc,
              transactions=[], raw={"good": "blob"}, status="ready")
        BankStatementSnapshot.objects.filter(pk=ready_old.pk).update(
            fetched_at=timezone.now() - timedelta(days=120))
        failed_new = BankStatementSnapshot.objects.create(linked_account=acc,
              transactions=[], raw={}, status="failed", error="x")
        call_command("mono_purge_snapshots")
        self.assertTrue(BankStatementSnapshot.objects.filter(pk=ready_old.pk).exists())
        self.assertTrue(BankStatementSnapshot.objects.filter(pk=failed_new.pk).exists())
        ready_old.refresh_from_db()
        self.assertEqual(ready_old.raw, {})   # kept, but stale raw blob cleared
