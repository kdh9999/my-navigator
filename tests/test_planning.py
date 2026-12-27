import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import planning  # noqa: E402


class TaxTest(unittest.TestCase):
    def test_known_example(self):
        # 총급여 5,000만원, 소득공제 500만원, 표준세액공제 13만원이면 결정세액은 286만 2,500원
        self.assertAlmostEqual(planning.income_tax(5000, 500, 13), 286.25)

    def test_tax_brackets_are_continuous(self):
        for limit, _, _ in planning.TAX_BRACKETS[:-1]:
            self.assertAlmostEqual(planning._progressive_tax(limit), planning._progressive_tax(limit + 1e-6), places=3)

    def test_pension_credit_limit(self):
        self.assertAlmostEqual(planning.pension_credit(5000, 1000, 500), 900 * .15)
        self.assertAlmostEqual(planning.pension_credit(8000, 600, 0), 600 * .12)

    def test_card_deduction_starts_over_quarter_of_salary(self):
        self.assertEqual(planning.card_deduction(4000, 1000, 0, 0), 0)
        self.assertAlmostEqual(planning.card_deduction(4000, 1000, 500, 0), 150)
        self.assertEqual(planning.card_deduction(4000, 0, 9000, 2), 400)


class RetirementTest(unittest.TestCase):
    def plan(self, **changes):
        values = dict(age=40, retire_age=60, end_age=90, monthly_cost=300, national_pension=100, financial_assets=5000,
                      monthly_saving=50, annual_return=4, inflation=2)
        return planning.plan_retirement(**{**values, **changes})

    def test_extra_saving_fills_the_gap(self):
        first = self.plan()
        self.assertGreater(first['gap'], 0)
        self.assertIsNotNone(first['depleted_age'])
        second = self.plan(monthly_saving=50 + first['extra_monthly'])
        self.assertEqual(second['gap'], 0)
        self.assertIsNone(second['depleted_age'])

    def test_already_retired(self):
        result = self.plan(age=70)
        self.assertFalse(result['can_still_save'])
        self.assertEqual(result['ready'], 5000)

    def test_national_pension(self):
        self.assertEqual(planning.estimate_national_pension(55, 5000, 0, 2026), 0)  # 10년을 채우지 못함
        # 2026년부터 20년, A값과 같은 소득이면 1.29 x 2A / 12
        income = planning.NPS_A_VALUE * 12
        self.assertAlmostEqual(planning.estimate_national_pension(40, income, 0, 2026), round(1.29 * 2 * planning.NPS_A_VALUE / 12, 1))


class LoanSpendingPortfolioTest(unittest.TestCase):
    def test_loan(self):
        # 1억원, 연 4%, 30년 원리금균등상환은 월 47.7만원
        self.assertEqual(planning.plan_loan(10000, 4, 360)['payment'], 47.7)
        self.assertEqual(planning.plan_loan(1200, 0, 12)['payment'], 100)
        self.assertGreater(planning.plan_loan(10000, 4, 360, 20)['saved_months'], 0)

    def test_spending_cuts_overspending_first(self):
        details = {'식비': {'user': 80, 'average': 60}, '주거비': {'user': 50, 'average': 45}, '기타': {'user': 30, 'average': 40}}
        plan = planning.plan_spending(22, details)
        self.assertEqual({i['name']: i['cut'] for i in plan['items']}, {'식비': 20, '주거비': 2})
        self.assertGreater(planning.plan_spending(500, details)['left'], 0)

    def test_shift_weight_keeps_total(self):
        for weights in ({'예금': 50, '국내주식': 50}, {'국내채권': 10}):
            for change in (-100, 10, 200):
                self.assertAlmostEqual(sum(planning.shift_weight(weights, '국내채권', change).values()), 100)

    def test_diversification_lowers_volatility(self):
        history = planning.load_history()
        returns = dict.fromkeys(planning.CLASSES, 5)
        alone = planning.portfolio_metrics({'국내주식': 100}, returns, history)['volatility']
        mixed = planning.portfolio_metrics({'국내주식': 50, '금': 50}, returns, history)['volatility']
        self.assertLess(mixed, alone)


if __name__ == '__main__':
    unittest.main()
