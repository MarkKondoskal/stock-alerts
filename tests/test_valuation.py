import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

WEB = Path(__file__).resolve().parents[1] / 'web'
sys.path.insert(0, str(WEB))
import app as dashboard
import valuation

ENV = {'DASHBOARD_PASSWORD': 'pw', 'GITHUB_TOKEN': 't', 'GITHUB_REPOSITORY': 'o/r',
       'GITHUB_DATA_REPOSITORY': 'o/d', 'VALUATION_PUBLIC_LOOKUP': ''}
AUTH = {'Authorization': 'Bearer pw'}
INFO = {'currentPrice': 173.78, 'trailingEps': 8.13, 'currency': 'USD', 'longName': 'Alphabet Inc.'}
VIEW = {'price': 173.78, 'eps': 8.13, 'growth': 12, 'multiple': 25, 'required': 17, 'note': 'x'}


class ValuationTests(unittest.TestCase):
    def setUp(self):
        valuation.reset()
        self.client = dashboard.app.test_client()
        self.files = {valuation.PATH: {}, valuation.WATCHLIST: {'MU': {'price_targets': [50], 'valuation_targets': {}}}}
        for patcher in (patch.dict(os.environ, ENV),
                        patch.object(dashboard, 'get_file', lambda path, data=False: (__import__('copy').deepcopy(self.files[path]), 'a' * 40)),
                        patch.object(dashboard, 'put_file', lambda path, content, message, sha, data=False: self.files.__setitem__(path, content)),
                        patch.object(valuation, 'fetch_info', lambda symbol: INFO),
                        patch.object(valuation, 'fetch_history', lambda symbol: ([('2025-12-31', 8.0, 200.0), ('2024-12-31', float('nan'), 1.0), ('2023-12-31', 5.0, 100.0)], False, False))):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_public_lookup_is_off_by_default(self):
        self.assertEqual(self.client.get('/api/public/valuation/GOOG').status_code, 403)
        with patch.dict(os.environ, {'VALUATION_PUBLIC_LOOKUP': '1'}):
            self.assertEqual(self.client.get('/api/public/valuation/GOOG').get_json()['eps'], 8.13)

    def test_history_is_oldest_first_and_skips_gaps(self):
        history = self.client.get('/api/private/valuation/GOOG', headers=AUTH).get_json()['history']
        self.assertEqual(history, [{'end': '2023-12-31', 'eps': 5.0, 'pe': 20.0}, {'end': '2025-12-31', 'eps': 8.0, 'pe': 25.0}])

    def test_quote_survives_missing_history(self):
        with patch.object(valuation, 'fetch_history', side_effect=RuntimeError('offline')):
            body = self.client.get('/api/private/valuation/GOOG', headers=AUTH).get_json()
        self.assertEqual((body['eps'], body['history']), (8.13, []))

    def test_estimated_eps_handles_splits_once(self):
        from datetime import date
        y1, y2, y3 = date(2022, 12, 31), date(2023, 12, 31), date(2024, 12, 31)
        income, split = {y1: 100, y2: 200, y3: 300}, [(date(2023, 9, 1), 2.0)]
        for first in (50, 100):  # provider did not / did restate the old count
            self.assertEqual(valuation.estimated_eps(income, {y1: first, y2: 100, y3: 100}, split), {y1: 1, y2: 2, y3: 3})
        self.assertEqual(valuation.estimated_eps({y1: 5, y2: float('nan')}, {y2: 10}, []), {})

    def test_warnings(self):
        self.assertEqual(valuation.history_rows([('2025-12-31', 2, 40)], False)[0]['pe'], None)
        self.assertTrue(valuation.pe_mismatch(100, 5, 30))
        self.assertFalse(valuation.pe_mismatch(100, 5, 20.4))

    def test_private_routes_need_the_password(self):
        self.assertEqual(self.client.get('/api/private/valuation/GOOG').status_code, 401)
        self.assertEqual(self.client.get('/api/private/valuations').status_code, 401)
        self.assertEqual(self.client.post('/api/private/valuations/GOOG', json=VIEW).status_code, 401)

    def test_lookups_are_cached_and_limited(self):
        with patch.object(valuation, 'CLIENT_LIMIT', 1), patch.dict(os.environ, {'VALUATION_PUBLIC_LOOKUP': '1'}):
            self.assertEqual(self.client.get('/api/public/valuation/GOOG').status_code, 200)
            self.assertEqual(self.client.get('/api/public/valuation/GOOG').status_code, 200)
            self.assertEqual(self.client.get('/api/public/valuation/MU').status_code, 429)
            self.assertEqual(self.client.get('/api/private/valuation/MU', headers=AUTH).status_code, 200)

    def test_owner_falls_back_to_the_watchlist_snapshot(self):
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc).isoformat()
        bundle = {'schema': 1, 'generated_at': now, 'watchlist': {'MU': {
            'price': 100, 'price_as_of': None, 'currency': 'USD', 'valuations': {'PE': 20}, 'fetched_at': now}}}
        with patch.object(valuation, 'fetch_info', side_effect=RuntimeError('blocked')), \
                patch.object(dashboard, '_prepared_bundle', lambda: bundle):
            body = self.client.get('/api/private/valuation/MU', headers=AUTH).get_json()
            self.assertEqual((body['price'], body['eps'], body['snapshot']), (100, 5, True))
            self.assertEqual(self.client.get('/api/private/valuation/ZZZ', headers=AUTH).status_code, 404)

    def test_save_without_alert_leaves_the_watchlist(self):
        self.assertEqual(self.client.post('/api/private/valuations/GOOG', json=VIEW, headers=AUTH).status_code, 200)
        self.assertEqual(self.files[valuation.PATH]['GOOG'][0]['entry'], 163.38)
        self.assertNotIn('GOOG', self.files[valuation.WATCHLIST])

    def test_alert_adds_a_target_and_keeps_others(self):
        response = self.client.post('/api/private/valuations/GOOG', json={**VIEW, 'alert': True}, headers=AUTH)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.files[valuation.WATCHLIST]['GOOG']['price_targets'], [163.38])
        self.assertEqual(self.files[valuation.WATCHLIST]['MU']['price_targets'], [50])
        self.assertTrue(self.files[valuation.PATH]['GOOG'][0]['alert'])

    def test_new_alert_replaces_only_the_earlier_valuation_target(self):
        post = lambda **extra: self.client.post('/api/private/valuations/MU', json={**VIEW, 'alert': True, **extra}, headers=AUTH)
        post()
        self.assertIn('replaces 163.38', post(required=20).get_json()['message'])
        self.assertEqual(self.files[valuation.WATCHLIST]['MU']['price_targets'], [50, 143.95])
        self.assertEqual([v['alert'] for v in self.files[valuation.PATH]['MU']], [True, False])

    def test_remove_and_bad_input(self):
        saved = self.client.post('/api/private/valuations/MU', json=VIEW, headers=AUTH).get_json()['saved']
        url = '/api/private/valuations/MU/' + saved['MU'][0]['id']
        self.assertEqual(self.client.delete(url).status_code, 401)
        self.assertEqual(self.client.delete(url, headers=AUTH).get_json()['saved'], {})
        self.assertEqual(self.client.delete(url, headers=AUTH).status_code, 404)
        for bad in ({'growth': 1e300}, {'eps': -1}, {'price': 'x'}, {'bear': {'growth': 1}}):
            self.assertEqual(self.client.post('/api/private/valuations/MU', json={**VIEW, **bad}, headers=AUTH).status_code, 400)

    def test_alert_that_would_fire_at_once_is_refused(self):
        response = self.client.post('/api/private/valuations/GOOG', json={**VIEW, 'required': 5, 'alert': True}, headers=AUTH)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.files[valuation.PATH], {})


if __name__ == '__main__':
    unittest.main()
