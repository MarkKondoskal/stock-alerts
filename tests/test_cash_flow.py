import sys
import unittest
from pathlib import Path

import pandas as pd

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / 'web')]
import cash_flow

DAYS = [pd.Timestamp('2025-12-31'), pd.Timestamp('2024-12-31')]
INFO = {'currentPrice': 100, 'marketCap': 5000, 'currency': 'USD', 'financialCurrency': 'USD', 'totalCash': 10, 'totalDebt': 20}


def frame(days=DAYS, **rows):
    return pd.DataFrame({name.replace('_', ' '): values for name, values in rows.items()}, index=days).T


YEARLY = frame(Operating_Cash_Flow=[100, 80], Capital_Expenditure=[-40, -30], Free_Cash_Flow=[60, 50], Stock_Based_Compensation=[float('nan'), 5])


class CashFlowTests(unittest.TestCase):
    def build(self, info=None, yearly=YEARLY, latest=None, rate=None):
        return cash_flow.build({**INFO, **(info or {})}, yearly, latest, lambda source, target: rate)

    def test_rows_are_oldest_first_and_gaps_stay_unknown(self):
        result = self.build()
        self.assertEqual([(r['end'], r['fcf'], r['stock_pay']) for r in result['rows']], [('2024-12-31', 50, 5), ('2025-12-31', 60, None)])
        self.assertEqual((result['shares'], result['latest']), (50, None))

    def test_shares_count_every_class(self):
        self.assertEqual(self.build({'sharesOutstanding': 20})['shares'], 50)

    def test_other_currency_is_converted_or_refused(self):
        result = self.build({'financialCurrency': 'TWD'}, rate=0.5)
        self.assertEqual((result['rows'][1]['fcf'], result['debt'], result['currency']), (30, 10, 'USD'))
        self.assertIsNone(self.build({'financialCurrency': 'TWD'}, rate=None))

    def test_pence_prices(self):
        result = self.build({'currency': 'GBp', 'financialCurrency': 'GBP'})
        self.assertEqual((result['shares'], result['unit'], result['currency'], result['rate']), (5000, 100, 'GBP', 1))

    def test_interest_booked_elsewhere_is_moved_in(self):
        yearly = frame(Operating_Cash_Flow=[100, 80], Capital_Expenditure=[-40, -30], Free_Cash_Flow=[60, 50],
                       Interest_Paid_Cff=[-8, -6], Interest_Received_Cfi=[3, 2])
        row = self.build(yearly=yearly)['rows'][1]
        self.assertEqual((row['operating'], row['capex'], row['fcf'], row['interest_moved']), (95, -40, 55, True))

    def test_operating_cash_flow_is_worked_out_when_missing(self):
        self.assertEqual(self.build(yearly=frame(Capital_Expenditure=[-40, -30], Free_Cash_Flow=[60, 50]))['rows'][1]['operating'], 100)

    def test_last_twelve_months_only_when_newer(self):
        same = frame([DAYS[0]], Free_Cash_Flow=[60])
        newer = frame([pd.Timestamp('2026-09-30')], Free_Cash_Flow=[70])
        self.assertIsNone(self.build(latest=same)['latest'])
        self.assertEqual(self.build(latest=newer)['latest']['fcf'], 70)

    def test_groups(self):
        for sector, industry, expected in (('Financial Services', 'Banks - Diversified', 'blocked'), ('Financial Services', 'Insurance - Life', 'blocked'),
                                           ('Financial Services', 'Credit Services', 'check'), ('Real Estate', 'REIT - Retail', 'check'), ('Technology', 'Semiconductors', '')):
            self.assertEqual(cash_flow.group({'sector': sector, 'industry': industry}), expected)

    def test_nothing_usable(self):
        self.assertIsNone(self.build(yearly=pd.DataFrame()))
        self.assertIsNone(self.build({'marketCap': None}))


if __name__ == '__main__':
    unittest.main()
