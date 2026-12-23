"""The earnings report must read current holdings and never pass silently on none."""
from datetime import date
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from portfolio import earnings_report as report


class FixedDatetime(report.datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 1, 15, 3, 0, tzinfo=tz)


class EarningsReport(unittest.TestCase):
    def accounts(self, us, dk=()):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for name, rows in zip(report.ACCOUNT_FILES, (us, dk)):
            positions = [{'ticker': ticker, 'quantity': quantity} for ticker, quantity in rows]
            (Path(folder.name) / name).write_text(json.dumps({'positions': positions}))
        return patch.object(report, 'ACCOUNT_DIR', folder.name)

    def test_loads_fixture_holdings_from_both_accounts(self):
        with patch.object(report, 'ACCOUNT_DIR', str(ROOT / 'tests/fixtures')):
            self.assertEqual(report.load_portfolio(), ['AMZN', 'NVO'])

    def test_skips_closed_positions_and_reports_each_company_once(self):
        with self.accounts([('GOOG', 1), ('MA', 0), ('VOO', 2)], [('GOOGL', 1), ('MU', 1)]):
            self.assertEqual(report.load_portfolio(), ['GOOGL', 'MU'])

    def test_zero_holdings_fails_the_run(self):
        with self.accounts([('MA', 0)]), self.assertRaises(ValueError):
            report.main()

    def test_missing_account_file_or_setting_fails_the_run(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(report, 'ACCOUNT_DIR', folder):
            with self.assertRaises(FileNotFoundError):
                report.main()
        with patch.object(report, 'ACCOUNT_DIR', None), self.assertRaises(RuntimeError):
            report.main()

    def run_scheduled(self, earnings_date, state):
        with self.accounts([('MU', 1)]), \
             patch.dict(report.os.environ, {'REPORT_MODE': 'today'}), \
             patch.object(report, 'datetime', FixedDatetime), \
             patch.object(report, 'get_earnings_data',
                          return_value={'ticker': 'MU', 'earnings_date': earnings_date}), \
             patch.object(report, 'load_state', return_value=state), \
             patch.object(report, 'save_state') as save, \
             patch.object(report, 'post_to_discord', return_value=True) as post:
            report.main()
        return post, save

    def test_late_us_report_is_posted_once(self):
        yesterday = date(2026, 1, 14)
        post, save = self.run_scheduled(yesterday, {})
        post.assert_called_once()
        save.assert_called_once_with({'MU': '2026-01-14'})
        post, _ = self.run_scheduled(yesterday, {'MU': '2026-01-14'})
        post.assert_not_called()

    def test_old_report_is_not_posted(self):
        post, _ = self.run_scheduled(date(2026, 1, 13), {})
        post.assert_not_called()


if __name__ == '__main__':
    unittest.main()
