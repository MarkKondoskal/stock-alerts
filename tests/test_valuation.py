import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

import requests

WEB = Path(__file__).resolve().parents[1] / 'web'
sys.path[:0] = [str(WEB), str(WEB.parent)]
import app as dashboard
import cash_flow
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
        self.files[valuation.MODELS] = {}
        for patcher in (patch.dict(os.environ, ENV),
                        patch.object(cash_flow, 'fetch', lambda symbol, info: {'rows': []}),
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

    def test_quote_survives_missing_cash_flow(self):
        with patch.object(cash_flow, 'fetch', side_effect=RuntimeError('offline')):
            body = self.get('GOOG').get_json()
        self.assertEqual((body['eps'], body['cash_flow']), (8.13, None))

    def test_preferred_model_is_remembered_per_company(self):
        url = '/api/private/valuation-models'
        self.assertEqual(self.client.get(url).status_code, 401)
        self.assertEqual(self.client.post(url + '/GOOG', json={'model': 'cash'}).status_code, 401)
        self.client.post(url + '/GOOG', json={'model': 'cash'}, headers=AUTH)
        self.client.post(url + '/MU', json={'model': 'pe'}, headers=AUTH)
        self.assertEqual(self.client.get(url, headers=AUTH).get_json(), {'GOOG': 'cash', 'MU': 'pe'})
        for symbol, body in (('GOOG', {'model': 'dcf'}), ('GOOG', ['cash']), ('G G', {'model': 'pe'})):
            self.assertEqual(self.client.post(f'{url}/{symbol}', json=body, headers=AUTH).status_code, 400)
        self.assertEqual(self.files[valuation.PATH], {})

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

    def blocked(self, status=204):
        """Yahoo refuses this server; GitHub answers workflow dispatches with `status`."""
        reply = requests.Response()
        reply.status_code = status
        post = Mock(return_value=reply)
        for patcher in (patch.object(valuation, 'fetch_info', side_effect=RuntimeError('blocked')),
                        patch.object(valuation.requests, 'post', post),
                        patch.object(dashboard, '_prepared_bundle', lambda: self.bundle)):
            patcher.start()
            self.addCleanup(patcher.stop)
        now = datetime.now(timezone.utc).isoformat()
        self.bundle = {'schema': 1, 'generated_at': now, 'watchlist': {'MU': {
            'price': 100, 'price_as_of': None, 'currency': 'USD', 'valuations': {'PE': 20}, 'fetched_at': now}}}
        self.files[valuation.QUOTES] = {}
        return post

    def get(self, symbol, **query):
        return self.client.get(f'/api/private/valuation/{symbol}', headers=AUTH, query_string=query)

    def test_blocked_lookup_goes_through_actions(self):
        post = self.blocked()
        first = self.get('GOOGL')
        self.assertEqual(first.status_code, 202)
        since = first.get_json()['since']
        self.assertEqual(post.call_args.kwargs['json'], {'ref': 'main', 'inputs': {'ticker': 'GOOGL'}})
        self.assertTrue(post.call_args.args[0].endswith('/o/r/actions/workflows/valuation_lookup.yml/dispatches'))
        self.assertEqual(self.get('GOOGL').get_json()['since'], since)
        self.assertEqual(post.call_count, 1)  # a second click does not start a second run
        self.assertTrue(self.get('GOOGL', since=since).get_json()['pending'])
        entry = {'ticker': 'GOOGL', 'price': 290, 'eps': 19, 'fetched_at': datetime.now(timezone.utc).isoformat()}
        self.files[valuation.QUOTES] = {'GOOGL': entry}
        self.assertEqual(self.get('GOOGL', since=since).get_json(), entry)
        self.assertEqual(self.get('GOOGL').get_json(), entry)  # reused within the hour
        self.assertEqual(post.call_count, 1)

    def test_old_and_unknown_stored_lookups(self):
        self.blocked()
        old = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
        self.files[valuation.QUOTES] = {'GOOGL': {'price': 1, 'fetched_at': old}}
        body = self.get('GOOGL').get_json()
        self.assertTrue(body['pending'] and body['fallback']['old'])
        since = self.get('ZZZ').get_json()['since']
        self.files[valuation.QUOTES] = {'ZZZ': {'no_data': True, 'fetched_at': datetime.now(timezone.utc).isoformat()}}
        self.assertEqual(self.get('ZZZ', since=since).status_code, 404)
        self.assertEqual(self.get('ZZZ', since='yesterday').status_code, 400)

    def test_snapshot_is_used_when_actions_cannot_start(self):
        self.blocked(status=403)
        body = self.get('MU').get_json()
        self.assertEqual((body['price'], body['eps'], body['snapshot']), (100, 5, True))
        self.assertEqual(self.get('ZZZ').status_code, 502)

    def test_visitors_cannot_start_workflows(self):
        post = self.blocked()
        with patch.dict(os.environ, {'VALUATION_PUBLIC_LOOKUP': '1'}):
            self.assertEqual(self.client.get('/api/public/valuation/GOOG').status_code, 404)
        self.assertEqual(self.client.get('/api/private/valuation/GOOG').status_code, 401)
        self.assertEqual(self.client.get('/api/private/valuation/GOOG?since=x').status_code, 401)
        post.assert_not_called()

    def test_stored_lookups_are_merged_and_bounded(self):
        from alerts.fetch_valuation import KEEP, merge
        quotes = {f'T{i}': {'fetched_at': f'2026-01-01T00:00:00.{i:06}+00:00'} for i in range(KEEP)}
        merged = merge(quotes, 'GOOG', {'fetched_at': '2026-12-25T00:00:00+00:00'})
        self.assertEqual((len(merged), 'GOOG' in merged, 'T0' in merged, 'T1' in merged), (KEEP, True, False, True))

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
