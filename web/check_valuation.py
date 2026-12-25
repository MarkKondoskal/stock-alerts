"""Print what the Valuation tab would load, to compare with a second source.

Run from the repository root: python web/check_valuation.py GOOG MU NOVO-B.CO JPM RIVN
"""
import sys
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parents[1])]
import valuation

for symbol in sys.argv[1:] or ['GOOG', 'MU', 'NOVO-B.CO', 'JPM', 'RIVN']:
    data = valuation.lookup(symbol.upper())
    if not data:
        print(f'{symbol}: no data\n')
        continue
    print(f"{symbol}: {data['name']} | price {data['price']} {data['currency']} | EPS {data['eps']} | P/E {data['pe']}")
    print('  warnings:', [key for key in ('currency_warning', 'pe_warning', 'split_warning') if data.get(key)] or 'none')
    print('  EPS history:', 'estimated from net income and shares' if data.get('estimated') else 'as reported')
    for row in data['history']:
        print(f"  {row['end']}  EPS {row['eps']}  P/E {row['pe']}")
    print()
