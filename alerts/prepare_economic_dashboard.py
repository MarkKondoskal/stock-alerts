"""Fetch scheduled economic readings for the Render dashboard."""
from datetime import datetime, timezone
import os
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'web')]
from alerts.publish_dashboard_data import publish
from economic_calendar import calendar
from sentiment_data import ECONOMIC_SNAPSHOT_PATH, get_sentiment_dashboard


def main():
    if not os.environ.get('FRED_API_KEY', '').strip():
        raise SystemExit('FRED_API_KEY is missing from the workflow environment.')
    data = get_sentiment_dashboard(include_market=False)
    rows = [row for row in data['reports'] if not row.get('stale')]
    required = {'CPIAUCSL', 'CPILFESL', 'PCEPI', 'PCEPILFE', 'PAYEMS', 'UNRATE',
                'ICSA', 'A191RL1Q225SBEA', 'DFEDTARU'}
    missing = required - {row['id'] for row in rows}
    if missing:
        raise SystemExit('FRED readings unavailable for: ' + ', '.join(sorted(missing)))
    schedule = calendar(int(time.time() // 900))
    publish(ECONOMIC_SNAPSHOT_PATH, {
        'schema': 1,
        'generated_at': datetime.now(timezone.utc).isoformat(),
        'reports': rows,
        'calendar': schedule,
    })
    print(f'Published {len(rows)} FRED readings and {len(schedule["events"])} calendar events.')
    if schedule['schedule_warnings']:
        print('Calendar providers unavailable: ' + ', '.join(schedule['schedule_warnings']))


if __name__ == '__main__':
    main()
