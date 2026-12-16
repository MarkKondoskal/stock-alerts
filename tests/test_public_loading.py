"""Offline checks for overlapping reads and edit-safe caching."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from threading import Event, Barrier
from unittest.mock import patch
import sys
import unittest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'web'))
import public_cache as cache
import app
from prepared import PATH, digest

class PublicLoading(unittest.TestCase):
    def setUp(self): cache.clear()
    def tearDown(self): cache.clear()

    def test_slow_key_does_not_block_other_keys(self):
        started, release = Event(), Event()
        def slow():
            started.set()
            self.assertTrue(release.wait(3))
            return 'slow'
        with ThreadPoolExecutor(max_workers=2) as pool:
            job = pool.submit(cache.cached, 'slow', slow)
            self.assertTrue(started.wait(1))
            try:
                self.assertEqual(pool.submit(cache.cached, 'fast', lambda: 'fast').result(1), 'fast')
            finally: release.set()
            self.assertEqual(job.result(), 'slow')

    def test_same_key_reuses_one_build_and_returns_independent_values(self):
        started, release = Event(), Event()
        calls = []
        def build():
            calls.append(1)
            started.set()
            self.assertTrue(release.wait(3))
            return {'items': [1]}
        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs = [pool.submit(cache.cached, 'same', build) for _ in range(4)]
            self.assertTrue(started.wait(1))
            release.set()
            values = [j.result(2) for j in jobs]
        self.assertEqual(len(calls), 1)
        values[0]['items'].append(2)
        self.assertEqual(values[1], {'items': [1]})
        self.assertEqual(cache.cached('same', build), {'items': [1]})

    def test_clear_during_fetch_does_not_restore_old_value(self):
        started, release = Event(), Event()
        def old():
            started.set()
            self.assertTrue(release.wait(3))
            return 'before edit'
        with ThreadPoolExecutor(max_workers=1) as pool:
            job = pool.submit(cache.cached, 'key', old)
            self.assertTrue(started.wait(1))
            try:
                cache.clear()
                self.assertEqual(cache.cached('key', lambda: 'after edit'), 'after edit')
            finally: release.set()
            job.result(2)
        self.assertEqual(cache.cached('key', lambda: 'wrong'), 'after edit')

    def test_failure_is_not_cached_and_expiry_still_applies(self):
        with self.assertRaises(ValueError):
            cache.cached('bad', lambda: (_ for _ in ()).throw(ValueError()))
        self.assertEqual(cache.cached('bad', lambda: 'retry'), 'retry')
        with patch.object(cache, 'monotonic', return_value=100):
            self.assertEqual(cache.cached('expiry', lambda: 1), 1)
        with patch.object(cache, 'monotonic', return_value=131):
            self.assertEqual(cache.cached('expiry', lambda: 2), 2)

    def test_accounts_overlap_and_preserve_order(self):
        barrier = Barrier(2)
        def read(path, data=False):
            barrier.wait(timeout=2)
            return {'source': path}, 'sha'
        with app.app.test_request_context('/api/public/analytics/snapshot'), patch.object(app, 'get_file', side_effect=read):
            us, dk = app._account_documents()
        self.assertIn('merrill', us['source'])
        self.assertIn('nordnet', dk['source'])

    def test_public_analytics_reads_bundle_and_accounts_together(self):
        us, dk = {'positions': [], 'account': 'us'}, {'positions': [], 'account': 'dk'}
        snapshot = {'holdings': []}
        ytd = {'period': 'YTD', 'drivers': [{'ticker': 'TEST'}], 'performance_through': '2026-12-15'}
        fixed = {**ytd, 'period': 'SINCE2026'}
        documents = {
            'portfolio/merrill_portfolio.json': us,
            'portfolio/nordnet_portfolio.json': dk,
            PATH: {
                'schema': 1,
                'generated_at': datetime.now(timezone.utc).isoformat(),
                'accounts': [digest(us), digest(dk)],
                'public': {'combined:USD:0': snapshot},
                'analytics': {'combined:USD:0:YTD': ytd, 'combined:USD:0:SINCE2026': fixed},
            },
        }
        client = app.app.test_client()
        for path, expected in (
            ('/api/public/analytics/snapshot', snapshot),
            ('/api/public/analytics?period=YTD', ytd),
            ('/api/public/analytics?period=ALL', {**fixed, 'period': 'ALL'}),
            ('/api/public/analytics?period=3Y', {**fixed, 'period': '3Y'}),
        ):
            with self.subTest(path=path):
                cache.clear()
                barrier = Barrier(3)

                def read(path, data=False):
                    self.assertTrue(data)
                    barrier.wait(timeout=3)
                    return documents[path], 'sha'

                with patch.object(app, 'get_file', side_effect=read) as mock_read:
                    for _ in range(2):
                        response = client.get(path)
                        self.assertEqual(response.status_code, 200)
                        self.assertEqual(response.json, expected)
                        self.assertEqual(response.headers['Cache-Control'], 'public, max-age=60')
                    self.assertEqual(mock_read.call_count, 3)

    def test_public_max_and_private_all_use_different_history(self):
        us, dk = {'positions': []}, {'positions': []}
        old = {'date': '2025-02-21', 'value': 0}
        opening = {'date': '2025-12-31', 'value': 0}
        latest = {'date': '2026-12-15', 'value': 10}
        fixed = {'performance': [opening, latest], 'spy': [opening, latest],
                 'performance_through': latest['date'], 'drivers': [{'ticker': 'TEST'}]}
        full = {**fixed, 'performance': [old, latest], 'spy': [old, latest]}
        bundle = {
            'schema': 1,
            'generated_at': datetime.now(timezone.utc).isoformat(),
            'accounts': [digest(us), digest(dk)],
            'analytics': {'dk:DKK:0:ALL': full, 'dk:DKK:0:SINCE2026': fixed},
        }
        client = app.app.test_client()
        with patch.object(app, '_public_analytics_inputs', return_value=(us, dk, bundle)), \
             patch.object(app, '_account_documents', return_value=(us, dk)), \
             patch.object(app, '_prepared_bundle', return_value=bundle), \
             patch.object(app, 'require_auth', return_value=None):
            public = client.get('/api/public/analytics?account=dk&currency=DKK&period=ALL')
            private = client.get('/api/private/holdings/analytics?account=dk&currency=DKK&period=ALL')
        self.assertEqual(public.status_code, 200)
        self.assertEqual(private.status_code, 200)
        self.assertEqual(public.json['performance'][0], opening)
        self.assertEqual(private.json['performance'][0], old)


if __name__ == '__main__': unittest.main()
