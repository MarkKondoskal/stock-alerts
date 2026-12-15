"""Check the existing private checkout before requesting a backup refresh."""
from datetime import datetime, timezone
import json
from pathlib import Path
import zlib

from web.prepared import PATH, select, unpack


def snapshot_due(checkout, now):
    if now.weekday() >= 5:
        return False
    try:
        bundle = unpack(json.loads((checkout / PATH).read_bytes()))
        us = json.loads((checkout / 'portfolio/merrill_portfolio.json').read_bytes())
        dk = json.loads((checkout / 'portfolio/nordnet_portfolio.json').read_bytes())
        snapshot = select(bundle, 'public', 'combined:USD:0', us, dk, now)
        return not snapshot or not snapshot.get('holdings')
    except (OSError, ValueError, TypeError, KeyError, AttributeError, EOFError, zlib.error):
        # A missing or unreadable snapshot needs rebuilding. Never log its contents.
        return True


if __name__ == '__main__':
    due = snapshot_due(Path('_private'), datetime.now(timezone.utc))
    print('due=true' if due else 'due=false')
