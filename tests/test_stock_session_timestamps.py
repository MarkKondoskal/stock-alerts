from datetime import datetime, timezone
import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace

import pandas as pd
from alerts import stock_alert


def mock_ticker(zone, start, end, last_day='2026-12-03', raw=False):
    ticker = Mock()
    local = lambda value: pd.Timestamp(value, tz=zone)
    ticker.history.return_value = pd.DataFrame({'Close': [100.0], 'Low': [90.0]},
                                                index=[local(last_day)])
    start, end = local(start), local(end)
    ticker.get_history_metadata.return_value = {'currentTradingPeriod': {'regular': {
        'start': start.timestamp() if raw else start,
        'end': end.timestamp() if raw else end}}}
    return ticker


class SessionTimestamps(unittest.TestCase):
    def test_premarket_us_and_nordic_exchanges_preserve_targets(self):
        for zone, start, end in [('America/New_York', '09:30', '16:00'),
                                  ('Europe/Oslo', '09:00', '16:20'),
                                  ('Europe/Stockholm', '09:00', '17:30')]:
            ticker = mock_ticker(zone, f'2026-12-04 {start}', f'2026-12-04 {end}')
            now = datetime(2026, 12, 4, 6, 58, tzinfo=timezone.utc)
            with self.subTest(zone=zone):
                self.assertEqual(stock_alert.session_prices(ticker, now), (None, None))

    def test_after_hours_nordic_next_local_day(self):
        ticker = mock_ticker('Europe/Oslo', '2026-12-04 09:00', '2026-12-04 16:20', '2026-12-04')
        now = datetime(2026, 12, 4, 23, 0, tzinfo=timezone.utc)
        self.assertEqual(stock_alert.session_prices(ticker, now), (None, None))

    def test_missing_bar_in_open_session_is_still_failure(self):
        for raw in (False, True):
            ticker = mock_ticker('America/New_York', '2026-12-04 09:30', '2026-12-04 16:00', raw=raw)
            with self.assertRaises(ValueError):
                stock_alert.session_prices(ticker, datetime(2026, 12, 4, 15, 30, tzinfo=timezone.utc))

    def test_valid_today_bar_still_triggers_price_check(self):
        ticker = mock_ticker('America/New_York', '2026-12-04 09:30', '2026-12-04 16:00', '2026-12-04')
        self.assertEqual(stock_alert.session_prices(ticker, datetime(2026, 12, 4, 15, 30, tzinfo=timezone.utc)), (100, 90))

    def test_invalid_missing_or_naive_session_boundaries_fail(self):
        now = datetime(2026, 12, 4, 6, 58, tzinfo=timezone.utc)
        for invalid in (None, pd.NaT, pd.Timestamp('2026-12-04 09:00'), float('nan'), True):
            ticker = mock_ticker('Europe/Oslo', '2026-12-04 09:00', '2026-12-04 16:20')
            ticker.get_history_metadata.return_value['currentTradingPeriod']['regular']['start'] = invalid
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                stock_alert.session_prices(ticker, now)

    def test_check_prices_passes_closed_market_without_sending_or_removing(self):
        ticker = mock_ticker('Europe/Oslo', '2026-12-04 09:00', '2026-12-04 16:20')
        now = datetime(2026, 12, 4, 6, 58, tzinfo=timezone.utc)
        watch = {'AUTO.OL': {'price_targets': [95], 'valuation_targets': {}}}
        with patch.object(stock_alert, 'datetime') as clock, \
             patch.object(stock_alert, 'load_watchlist', return_value=watch), \
             patch.object(stock_alert.yf, 'Tickers', return_value=SimpleNamespace(tickers={'AUTO.OL': ticker}), create=True), \
             patch.object(stock_alert, 'send_discord_alert') as send, \
             patch.object(stock_alert, 'save_watchlist') as save:
            clock.now.return_value = now
            self.assertTrue(stock_alert.check_prices())
            send.assert_not_called()
            save.assert_not_called()

if __name__ == '__main__':
    unittest.main()
