"""Bounded per-worker public read cache; never caches failed reads."""
from copy import deepcopy
from concurrent.futures import Future
from threading import RLock
from time import monotonic

_entries = {}
_pending = {}
_generation = 0
_lock = RLock()


def cached(key, build):
    with _lock:
        entry = _entries.get(key)
        if entry and monotonic() - entry[0] < 30:
            return deepcopy(entry[1])
        generation = _generation
        flight_key = (generation, key)
        future = _pending.get(flight_key)
        owner = future is None
        if owner:
            future = Future()
            _pending[flight_key] = future
    if not owner:
        return deepcopy(future.result())
    try:
        # Network work must not hold the shared cache lock.
        value = build()
        stored = deepcopy(value)
        with _lock:
            if generation == _generation:
                if len(_entries) >= 64:
                    _entries.clear()
                _entries[key] = (monotonic(), stored)
        future.set_result(stored)
        return value
    except BaseException as exc:
        future.set_exception(exc)
        raise
    finally:
        with _lock:
            _pending.pop(flight_key, None)


def clear():
    global _generation
    with _lock:
        _entries.clear()
        # Reads started before an edit cannot repopulate the new cache.
        _generation += 1
