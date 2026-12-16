"""Safe projections of private Merrill/Nordnet files for the public dashboard.

Never return position quantities, position dollar values, cash, or transaction ledgers.
Reconstructed performance is based on separately validated CSVs, not current holdings.
"""
import csv
import io
import math
import requests
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from threading import Lock
from public_analytics import SECTORS, _load_history, load_symbol_closes

ETF_TICKERS = frozenset({'VOO', 'IWM'})

PERIODS = {'1D':1,'1W':7,'1M':30,'3M':90,'6M':183,'YTD':None,'SINCE2026':None,'1Y':365,'3Y':1096,'ALL':None}
FIXED_PERFORMANCE_BASELINE = date(2025, 12, 31)
SECTORS.update({'VOO':'ETF / Broad Market','IWM':'ETF / Small Cap','MBGL':'Industrials',
                'NBIS':'Technology','NOVO-B.CO':'Health Care','GOOGL':'Communication Services'})
_CACHE={}
_LOCK=Lock()

def _cached(key, build, duration=180):
    with _LOCK:
        entry=_CACHE.get(key)
        if entry and time.time()-entry[0] < duration: return entry[1]
    result=build()
    with _LOCK:
        if len(_CACHE)>80: _CACHE.clear()
        _CACHE[key]=(time.time(),result)
    return result

def _num(value):
    try:
        v=float(value)
        return v if math.isfinite(v) else None
    except (ValueError,TypeError):return None

def _positions(us,dk,account,include_etfs=True):
    positions=[]
    for key,document in [('us',us),('dk',dk)]:
        if account not in ('combined',key):continue
        for h in document['positions']:
            quantity=_num(h.get('quantity'))
            cost=_num(h.get('average_cost_per_share'))
            ticker=str(h.get('ticker','')).upper().strip()
            if not ticker or quantity is None or quantity<=0:continue
            if not include_etfs and ticker in ETF_TICKERS:continue
            currency=str(h.get('cost_currency','USD' if key=='us' else 'DKK')).upper()
            positions.append({'ticker':ticker,'quantity':quantity,'cost':cost,
                              'currency':currency,'account':key,
                              'sector':SECTORS.get(ticker,'Other / unclassified')})
    return positions

def _calendar_baseline(period, today):
    if period == 'YTD':
        return date(today.year - 1, 12, 31)
    if period == 'SINCE2026':
        return FIXED_PERFORMANCE_BASELINE
    return None


def _market_history(tickers, period, portfolio_start=None):
    today = date.today()
    start = _calendar_baseline(period, today) or (today - timedelta(days=PERIODS.get(period) or 3650))
    if portfolio_start:
        start = min(start, date.fromisoformat(portfolio_start))
    return _load_history(tickers, start - timedelta(days=12), None)


class QuotePrices(dict):
    """Prices with observation dates retained for freshness reporting."""
    def __init__(self):
        super().__init__()
        self.dates = {}
        self.stale = []


def _quote_prices(tickers):
    history = _load_history(set(tickers) | {'DKK=X'}, date.today()-timedelta(days=12), None)
    prices = QuotePrices()
    for ticker, observations in history.items():
        if not observations:
            continue
        day, value = sorted(observations.items())[-1]
        age = (date.today() - date.fromisoformat(day)).days
        if age < 0 or age > 5 or _num(value) is None or value <= 0:
            prices.stale.append(ticker)
            continue
        prices[ticker] = value
        prices.dates[ticker] = day
    return prices, prices.get('DKK=X')


def quote_metadata(prices):
    dates = getattr(prices, 'dates', {})
    return {'quote_dates': dates, 'market_data_through': min(dates.values()) if dates else None,
            'stale_tickers': sorted(getattr(prices, 'stale', []))}


def snapshot(us,dk,account,currency="USD",include_etfs=False):
    positions=_positions(us,dk,account,include_etfs)
    def build():
        prices,fx=_quote_prices({p['ticker'] for p in positions})
        holdings={}; missing=set(); sector_values=defaultdict(float)
        for p in positions:
            ticker=p['ticker']; price=prices.get(ticker)
            if price is None:
                missing.add(ticker)
                continue
            quote_currency='DKK' if ticker.endswith('.CO') else 'USD'
            if fx is None:
                raise ValueError('USD/DKK exchange rate unavailable; cannot compute combined allocations')
            multiplier=(1 if quote_currency=='USD' else 1/fx) if currency=='USD' else (fx if quote_currency=='USD' else 1)
            if multiplier is None:raise ValueError('USD/DKK exchange rate unavailable')
            amount=p['quantity']*price*multiplier
            row=holdings.setdefault(ticker,{'ticker':ticker,'sector':p['sector'],'market_value_private':0,
                                            'currency':currency, 'cost_basis_private':0, 'cost_known':True, 'quantity_private':0})
            row['market_value_private']+=amount
            row['quantity_private'] += p['quantity']
            if p['cost'] is None or p['cost'] <= 0:
                row['cost_known'] = False
            else:
                rate = 1 if p['currency'] == currency else fx if currency == 'DKK' else 1/fx
                row['cost_basis_private'] += p['quantity'] * p['cost'] * rate
            sector_values[p['sector']]+=amount
        total=sum(row['market_value_private'] for row in holdings.values())
        result=[]
        for row in holdings.values():
            result.append({'ticker':row['ticker'],'sector':row['sector'],
                           'currency':row['currency'],
                           'current_price':round(row['market_value_private']/row['quantity_private'],4),
                           'cost_per_share':round(row['cost_basis_private']/row['quantity_private'],4)
                               if row['cost_known'] and row['quantity_private'] > 0 else None,
                           'return_since_cost_pct':round(100*(row['market_value_private']/row['cost_basis_private']-1),2)
                               if row['cost_known'] and row['cost_basis_private'] > 0 else None,
                           'allocation_pct':round(100*row['market_value_private']/total,2) if total else None})
        for ticker in sorted(missing):
            if ticker not in holdings:
                item = next(p for p in positions if p['ticker']==ticker)
                result.append({'ticker':ticker,'sector':item['sector'],'currency':currency,'allocation_pct':None,'return_since_cost_pct':None,'cost_per_share':None,'current_price':None})
        result.sort(key=lambda x: (x['allocation_pct'] is None,-(x['allocation_pct'] or 0)))
        return {'holdings':result,'sectors':[{'sector':s,'allocation_pct':round(100*v/total,2)} for s,v in sorted(sector_values.items(),key=lambda x:-x[1])] if total else [],
                'basis':'latest market value','missing_tickers':sorted(missing),
                **quote_metadata(prices),
                'as_of':datetime.now(timezone.utc).isoformat(),
                # Snapshot dates are public metadata only; no raw trades/quantities.
                'positions_as_of':{
                    key:doc.get('positions_as_of') for key,doc in (('us',us),('dk',dk))
                    if account in ('combined',key)
                },
                'account':account,'currency':currency,'include_etfs':include_etfs}
    return _cached(('snapshot',account,currency,include_etfs,tuple(sorted((p['ticker'],p['quantity'],p['cost']) for p in positions))),build)

def _series(csv_text, portfolio_col, spy_col):
    result=[]
    for row in csv.DictReader(io.StringIO(csv_text)):
        p=_num(row.get(portfolio_col));s=_num(row.get(spy_col)); day=row.get('date')
        if day and p is not None and s is not None:result.append((day,p,s))
    return sorted(result)

def _period_baseline(period, last, today):
    start = _calendar_baseline(period, today)
    if start is not None:
        return start
    days = PERIODS[period]
    return last - timedelta(days=days) if days is not None else date.min


def public_period(period, latest, today=None):
    """Reuse the fixed window whenever a public selection reaches its opening date."""
    if period == 'ALL':
        return 'SINCE2026'
    if latest and _period_baseline(period, date.fromisoformat(latest), today or date.today()) <= FIXED_PERFORMANCE_BASELINE:
        return 'SINCE2026'
    return period


def _select_period(rows, period, today=None):
    if not rows:return []
    start = _period_baseline(period, date.fromisoformat(rows[-1][0]), today or date.today())
    # A valid chart must have an observation at or before the start boundary.
    initial=[i for i,row in enumerate(rows) if date.fromisoformat(row[0])<=start]
    if period!='ALL' and not initial: return []
    begin=initial[-1] if initial else 0
    if period == 'SINCE2026' and rows[begin][0] != FIXED_PERFORMANCE_BASELINE.isoformat():
        return []
    selected=rows[begin:]
    if len(selected)<2:return []
    basep,bases=selected[0][1],selected[0][2]
    if 1+basep/100<=0 or 1+bases/100<=0:return []
    return [{'date':day,'portfolio':round(((1+p/100)/(1+basep/100)-1)*100,3),
             'spy':round(((1+s/100)/(1+bases/100)-1)*100,3)} for day,p,s in selected]

def _recent_close(quotes, target, max_age_days):
    latest = target.isoformat()
    earliest = (target - timedelta(days=max_age_days)).isoformat()
    return max((day for day in quotes if earliest <= day <= latest), default=None)


def _gainers(positions, period, *, history=None, window=None):
    tickers = {p['ticker'] for p in positions}
    if history is None:
        history = _market_history(tickers, period)
    if window:
        start, end = date.fromisoformat(window[0]), window[1]
    else:
        end = max(history.get('SPY', {}) or {day for values in history.values() for day in values}, default=None)
        if end is None:
            return []
        start = _period_baseline(period, date.fromisoformat(end), date.today())
    results = []
    through = date.fromisoformat(end)
    for ticker in tickers:
        quotes = history.get(ticker, {})
        last = _recent_close(quotes, through, 3 if window else 0)
        if last is None or quotes[last] <= 0:
            continue
        if not window and period == 'ALL':
            first = min(quotes)
        else:
            first = _recent_close(quotes, start, 5)
        if first is None or first >= last or quotes[first] <= 0:
            continue
        results.append({'ticker': ticker, 'return_pct': round((quotes[last] / quotes[first] - 1) * 100, 2),
                        'from': first, 'through': last})
    return sorted(results, key=lambda row: (-row['return_pct'], row['ticker']))


def _recover_ranking_closes(tickers, history, window):
    start = date.fromisoformat(window[0]) - timedelta(days=5)
    through = date.fromisoformat(window[1])

    def retry(ticker):
        recovered = _cached(('ranking-symbol-closes', ticker, start, through),
                            lambda: load_symbol_closes(ticker, start, through), 300)
        return ticker, {**history.get(ticker, {}), **recovered}

    with ThreadPoolExecutor(max_workers=4) as pool:
        return dict(pool.map(retry, sorted(tickers)))


def _holdings_comparison(positions, period, rows, performance):
    """Match the stock ranking and attribution to a recent, well-covered close."""
    tickers = tuple(sorted({p['ticker'] for p in positions}))
    start = performance[0]['date'] if performance else None
    history = _cached(('ranking-market-history', tickers, period, start),
                      lambda: _market_history(tickers, period, start), 600)
    if not performance:
        return _gainers(positions, period, history=history), [], None

    earliest = date.fromisoformat(performance[-1]['date']) - timedelta(days=5)
    candidates = [day for day, _, _ in rows if date.fromisoformat(day) >= earliest]
    end = max(candidates, key=lambda day: (sum(day in history.get(ticker, {}) for ticker in tickers), day))

    points = _select_period([row for row in rows if row[0] <= end], period)
    if not points:
        return [], performance, None
    window = (points[0]['date'], points[-1]['date'])
    gainers = _gainers(positions, period, history=history, window=window)
    missing = set(tickers) - {row['ticker'] for row in gainers}
    if missing:
        recovered = _recover_ranking_closes(missing, history, window)
        gainers = _gainers(positions, period, history={**history, **recovered}, window=window)
    if not gainers:
        return [], performance, None
    return gainers, points, {'from': window[0], 'through': window[1]}

def _fx_levels(nordnet_text):
    """Relative USD/DKK from the validated Nordnet USD and DKK SPY series.

    Uses existing daily benchmark observations instead of a fresh live FX quote.
    Both SPY series share the same price history and starting date.
    """
    levels={}
    for r in csv.DictReader(io.StringIO(nordnet_text)):
        usd=_num(r.get('spy_usd_pct')); dkk=_num(r.get('spy_dkk_pct'))
        if usd is not None and dkk is not None and 1+usd/100>0:
            levels[r['date']]=(1+dkk/100)/(1+usd/100)
    return levels


def _convert_series(rows, from_currency, to_currency, fx):
    if from_currency==to_currency: return rows
    base_day=next((day for day,_,_ in rows if day in fx),None)
    if base_day is None: return []
    base_fx=fx[base_day]
    out=[]
    for day,portfolio,benchmark in rows:
        if day not in fx: continue
        factor=fx[day]/base_fx
        factor=factor if from_currency=='USD' else 1/factor
        # Only portfolio is converted; benchmark is supplied separately below.
        out.append((day, ((1+portfolio/100)*factor-1)*100, benchmark))
    return out


def analytics(us,dk,account,period,read_csv,currency='USD',include_etfs=False, *, public_only=False):
    if period not in PERIODS or currency not in ('USD','DKK'):
        raise ValueError('Invalid analytics period or currency')
    positions=_positions(us,dk,account,include_etfs)
    nordnet_text=read_csv('portfolio/performance/nordnet_all_available_provisional.csv')
    nordnet=list(csv.DictReader(io.StringIO(nordnet_text)))
    benchmark={r['date']:_num(r.get('spy_usd_pct' if currency=='USD' else 'spy_dkk_pct')) for r in nordnet}
    fx=_fx_levels(nordnet_text)
    note=''
    if account=='combined':
        # Daily combined weights must be calculated from dated securities positions,
        # never averaged from two portfolio return percentages.
        try:
            combined_text=read_csv('portfolio/performance/combined_history_provisional.csv' if include_etfs else 'portfolio/performance/combined_no_etf_history_provisional.csv')
            key='portfolio_usd_pct' if currency=='USD' else 'portfolio_dkk_pct'
            rows=[(r['date'],_num(r.get(key)),benchmark.get(r['date']))
                  for r in csv.DictReader(io.StringIO(combined_text))]
            rows=[r for r in rows if r[1] is not None and r[2] is not None]
            note='Provisional combined invested-securities return, weighted by each account’s historical market value, in '+currency+'. Excludes idle cash, ADBE and unrecorded dividends.'
        except (ValueError,KeyError,RuntimeError,OSError,requests.RequestException):
            rows=[]
            note='This performance mode requires its private calculation workflow. Run Daily Portfolio Performance in the private repository. Older combined periods are not yet supported.'
    elif account=='us':
        try:
            text=read_csv('portfolio/performance/merrill_history_provisional.csv' if include_etfs else 'portfolio/performance/merrill_no_etf_history_provisional.csv')
            raw=[(r['date'],_num(r.get('portfolio_pct')),benchmark.get(r['date']))
                 for r in csv.DictReader(io.StringIO(text))]
            raw=[r for r in raw if r[1] is not None and r[2] is not None]
            rows=_convert_series(raw,'USD',currency,fx)
            note=f'Provisional Merrill invested-securities return in {currency}, SPY in {currency}. Excludes ADBE, idle cash and dividends.'
        except (ValueError,KeyError,RuntimeError,OSError,requests.RequestException):
            rows=[]
            note='ETF-excluded historical returns are not published yet. Run Daily Portfolio Performance in the private repository.'
    else:
        if not include_etfs and any(t.get('ticker') in ETF_TICKERS for t in dk.get('transactions', [])):
            try:
                nordnet = list(csv.DictReader(io.StringIO(read_csv(
                    'portfolio/performance/nordnet_no_etf_all_available_provisional.csv'))))
            except (ValueError, KeyError, RuntimeError, OSError, requests.RequestException):
                nordnet = []
        raw=[(r['date'],_num(r.get('portfolio_pct')),benchmark.get(r['date'])) for r in nordnet]
        raw=[r for r in raw if r[1] is not None and r[2] is not None]
        rows=_convert_series(raw,'DKK',currency,fx)
        note=f'Provisional Nordnet invested-securities return in {currency}, SPY in {currency}. Excludes idle cash and dividends.'
    note += ' ETFs included.' if include_etfs else ' ETFs excluded.'
    rows.sort()
    effective_period = period
    if public_only:
        baseline = FIXED_PERFORMANCE_BASELINE.isoformat()
        rows = [row for row in rows if row[0] >= baseline]
        effective_period = public_period(period, rows[-1][0] if rows else None)
    performance = _select_period(rows, effective_period)
    if effective_period == 'SINCE2026' and not performance:
        note += ' This window requires a matched portfolio and SPY closing value on 31 December 2025 and a later observation.'
    gainers, driver_points, gainers_window = _holdings_comparison(positions, effective_period, rows, performance)
    from performance_drivers import drivers
    contribution = drivers([{'date': p['date'], 'value': p['portfolio']} for p in driver_points], account, currency, include_etfs, read_csv)
    return {**contribution, 'period':period,'account':account,'currency':currency,'include_etfs':include_etfs,
            'performance':[{'date':p['date'],'value':p['portfolio']} for p in performance],
            'spy':[{'date':p['date'],'value':p['spy']} for p in performance],
            'gainers':gainers,'gainers_window':gainers_window,'performance_note':note,
            'available_from':performance[0]['date'] if performance else None,
            'performance_through':performance[-1]['date'] if performance else None,
            'missing_tickers':sorted(set(p['ticker'] for p in positions)-set(g['ticker'] for g in gainers)),
            'spy_selected_period':None}
