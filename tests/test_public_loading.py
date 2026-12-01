"""Offline checks for overlapping reads and edit-safe caching."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event, Barrier
from unittest.mock import patch
import sys
import unittest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'web'))
import public_cache as cache
import app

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

if __name__ == '__main__': unittest.main()
