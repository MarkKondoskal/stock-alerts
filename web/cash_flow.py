"""Free cash flow figures for the Valuation tab, in the currency the share trades in."""
import math

# Some exchanges quote shares in a hundredth of the currency.
MINOR = {'GBp': 'GBP', 'GBX': 'GBP', 'ZAc': 'ZAR', 'ILA': 'ILS'}


def finite(value):
    try:
        value = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return value if math.isfinite(value) else None


def cell(frame, column, name):
    return finite(frame.loc[name, column]) if name in frame.index else None


def flows(frame, rate):
    """One row per period, oldest first. Money that leaves the company is negative."""
    rows = []
    if frame is None or not len(frame.columns):
        return rows
    for column in sorted(frame.columns):
        fcf, capex = cell(frame, column, 'Free Cash Flow'), cell(frame, column, 'Capital Expenditure')
        operating = cell(frame, column, 'Operating Cash Flow')
        if fcf is None and None not in (operating, capex):
            fcf = operating + capex
        if fcf is None:
            continue
        # Some IFRS companies book interest outside operating cash flow. Move it
        # in, so free cash flow is after interest for every company.
        interest = sum(cell(frame, column, name) or 0 for name in ('Interest Paid Cff', 'Interest Received Cfi')) \
            if cell(frame, column, 'Interest Paid Cff') is not None else 0
        stock_pay = cell(frame, column, 'Stock Based Compensation')
        if operating is None and capex is not None:
            operating = fcf - capex
        money = lambda value: None if value is None else round(value * rate)
        rows.append({'end': column.date().isoformat(), 'operating': money(None if operating is None else operating + interest),
                     'capex': money(capex), 'fcf': money(fcf + interest),
                     'stock_pay': money(stock_pay), 'interest_moved': bool(interest)})
    return rows


def group(info):
    """'blocked' where free cash flow says little, 'check' where it depends on the company."""
    industry = str(info.get('industry') or '')
    if industry.startswith(('Banks', 'Insurance')) and industry != 'Insurance Brokers':
        return 'blocked'
    return 'check' if info.get('sector') == 'Financial Services' or industry.startswith('REIT') else ''


def build(info, yearly, last_year, exchange_rate):
    """exchange_rate(from, to) returns a number or None. None when nothing is usable."""
    price = finite(info.get('currentPrice')) or finite(info.get('regularMarketPrice'))
    value = finite(info.get('marketCap'))
    quoted = str(info.get('currency') or '')
    major, unit = MINOR.get(quoted, quoted), 100 if quoted in MINOR else 1
    reported = str(info.get('financialCurrency') or major)
    if not price or price <= 0 or not value or value <= 0:
        return None
    rate = 1 if reported == major else finite(exchange_rate(reported, major))
    if not rate or rate <= 0:
        return None
    rows, latest = flows(yearly, rate), flows(last_year, rate)
    if not rows and not latest:
        return None
    latest = latest[-1] if latest else None
    if latest and rows and latest['end'] <= rows[-1]['end']:
        latest = None  # The last full year is also the last 12 months.
    balance = lambda name: None if finite(info.get(name)) is None else round(finite(info.get(name)) * rate)
    # Market value / price counts every share class and matches depositary receipts.
    return {'rows': rows, 'latest': latest, 'shares': round(value * unit / price), 'currency': major, 'unit': unit,
            'group': group(info), 'cash': balance('totalCash'), 'debt': balance('totalDebt'),
            'reports_in': reported, 'rate': rate}


def fetch(symbol, info):
    import yfinance
    company = yfinance.Ticker(symbol)

    def exchange_rate(source, target):
        return yfinance.Ticker(f'{source}{target}=X').info.get('regularMarketPrice')
    return build(info, company.cash_flow, company.ttm_cash_flow, exchange_rate)
