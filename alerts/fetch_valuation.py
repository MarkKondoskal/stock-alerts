"""Fetch one company for the Valuation tab and store it in the private repository.

The ticker comes from the event file, so the public run log does not show it.
"""
import base64
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT/'web')]
import valuation
from alerts.publish_watchlist import request_with_retry
from watchlist_rules import ticker_symbol

KEEP = 100


def merge(quotes, symbol, entry):
    """Add this company, keeping the most recently fetched ones."""
    merged = {**quotes, symbol: entry}
    newest = sorted(merged, key=lambda name: merged[name]['fetched_at'], reverse=True)[:KEEP]
    return {name: merged[name] for name in sorted(newest)}


def publish(symbol, entry):
    repo = os.environ['STOCKALERTS_DATA_REPOSITORY']
    branch = os.environ.get('STOCKALERTS_DATA_BRANCH') or 'main'
    url = f'https://api.github.com/repos/{repo}/contents/{valuation.QUOTES}'
    headers = {'Authorization': 'Bearer '+os.environ['STOCKALERTS_DATA_TOKEN'],
               'Accept': 'application/vnd.github+json'}
    for _ in range(5):
        response = request_with_retry('get', url, params={'ref': branch}, headers=headers, timeout=20)
        quotes, sha = {}, None
        if response.status_code != 404:
            response.raise_for_status()
            quotes, sha = json.loads(base64.b64decode(response.json()['content'])), response.json()['sha']
        raw = json.dumps(merge(quotes, symbol, entry), indent=1, ensure_ascii=False, allow_nan=False) + '\n'
        payload = {'message': 'Store valuation lookup', 'branch': branch,
                   'content': base64.b64encode(raw.encode()).decode()}
        if sha:
            payload['sha'] = sha
        result = request_with_retry('put', url, headers=headers, json=payload, timeout=25)
        # Another lookup saved first: read its version and add this one to it.
        if result.status_code == 409 or (result.status_code == 422 and sha is None):
            continue
        result.raise_for_status()
        return
    raise RuntimeError('Could not store the lookup')


if __name__ == '__main__':
    event = json.loads(Path(os.environ['GITHUB_EVENT_PATH']).read_text(encoding='utf-8'))
    symbol = ticker_symbol(event['inputs']['ticker'])
    print(f'::add-mask::{symbol}')
    # A stored "no data" answer lets the dashboard stop waiting.
    result = valuation.lookup(symbol) or {'ticker': symbol, 'no_data': True,
                                          'fetched_at': datetime.now(timezone.utc).isoformat()}
    publish(symbol, result)
    print('No data found.' if result.get('no_data') else 'Stored.')
