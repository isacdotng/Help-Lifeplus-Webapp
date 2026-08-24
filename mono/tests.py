from decimal import Decimal

from django.test import SimpleTestCase

from .utils import MonoStatementAPI


class MonoStatementAnalysisTests(SimpleTestCase):
    def test_analysis_handles_salary_and_expenses(self):
        result = MonoStatementAPI('secret').analyze_statement({
            'data': [
                {'type': 'credit', 'amount': 1000, 'balance': 1000,
                 'narration': 'Monthly salary'},
                {'type': 'debit', 'amount': 200, 'balance': 800,
                 'narration': 'Rent'},
            ]
        })

        self.assertEqual(result['total_credits'], Decimal('1000.00'))
        self.assertEqual(result['total_debits'], Decimal('200.00'))
        self.assertEqual(result['average_balance'], Decimal('900'))
        self.assertEqual(result['monthly_income'], Decimal('1000'))
