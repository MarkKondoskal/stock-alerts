"""Valuation tab: company lookup, private saved views and price alerts."""
import logging
import math
import os
from collections import deque
from datetime import datetime, timezone
from threading import RLock
from time import monotonic
from uuid import uuid4

import requests
from flask import jsonify, request

import cash_flow
from watchlist_rules import ticker_symbol, validate_watchlist

PATH = 'valuation/valuations.json'
WATCHLIST = 'alerts/watchlist.json'
MODELS = 'valuation/models.json'  # the preferred model per company
QUOTES = 'valuation/quotes.json'  # written by alerts/fetch_valuation.py
WORKFLOW = 'valuation_lookup.yml'
QUOTE_SECONDS, FETCH_SECONDS = 3600, 180  # reuse a stored lookup; wait for a requested one
CACHE_SECONDS, FAILURE_SECONDS, CACHE_SIZE = 900, 60, 256
CLIENT_LIMIT, TOTAL_LIMIT = 10, 60  # uncached lookups per minute, per worker
MAX_VIEWS = 50

_cache, _calls, _requested, _lock = {}, deque(), {}, RLock()


class Busy(Exception):
    pass


def reset():
    with _lock:
        _cache.clear()
        _calls.clear()
        _requested.clear()


def finite(value):
    try:
        value = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return value if math.isfinite(value) else None


def fetch_info(symbol):
    import yfinance
    return yfinance.Ticker(symbol).info


def estimated_eps(income, shares, splits):
    """EPS by year from net income and the average share count.

    income and shares map a year-end date to a number; splits is [(date, ratio)].
    A count from before a split is restated only when that brings it closer to
    the following year, because providers differ on whether they restate it.
    """
    counts, later = {}, None
    for day in sorted(shares, reverse=True):
        count = finite(shares[day])
        if not count or count <= 0:
            continue
        if later:
            ratio = math.prod(r for split, r in splits if split > day)
            if ratio > 0 and abs(math.log(count * ratio / later)) < abs(math.log(count / later)):
                count *= ratio
        counts[day] = later = count
    days, result = sorted(counts), {}
    for day in sorted(income):
        profit = finite(income[day])
        if profit is None or day not in counts:
            continue
        position = days.index(day)
        nearby = days[max(0, position - 1):position + 1]
        result[day] = profit / (sum(counts[d] for d in nearby) / len(nearby))
    return result


def fetch_history(symbol):
    """([(year end, EPS, month-end close)], shares were split, EPS is estimated)."""
    import yfinance
    company = yfinance.Ticker(symbol)
    statement = company.income_stmt
    if statement is None or not len(statement.columns):
        return [], False, False
    first = min(statement.columns).date()
    try:  # EPS is still worth showing without year-end prices.
        bars = company.history(start=first.replace(day=1).isoformat(), interval='1mo', auto_adjust=False)
        closes = {(day.year, day.month): value for day, value in bars['Close'].items()}
        splits = [(day.date(), float(value)) for day, value in bars['Stock Splits'].items() if value] \
            if 'Stock Splits' in bars else []
    except Exception:
        logging.getLogger(__name__).exception('Price history failed for %s', symbol)
        closes, splits = {}, []
    splits = [(day, ratio) for day, ratio in splits if day > first]

    def row(frame, *names):
        name = next((n for n in names if frame is not None and n in frame.index), None)
        return {day.date(): value for day, value in frame.loc[name].items()} if name else {}
    eps = {day: value for day, value in row(statement, 'Diluted EPS').items() if finite(value) is not None}
    estimated = not eps
    if estimated:
        eps = estimated_eps(row(statement, 'Diluted NI Availto Com Stockholders', 'Net Income Common Stockholders'),
                            row(company.balance_sheet, 'Ordinary Shares Number'), splits)
    return [(day.isoformat(), value, closes.get((day.year, day.month))) for day, value in eps.items()], bool(splits), estimated


def history_rows(raw, comparable):
    """Oldest first. P/E only where price and EPS share a currency."""
    rows = []
    for end, eps, close in sorted(raw, key=lambda item: item[0]):
        eps, close = finite(eps), finite(close)
        if eps is None:
            continue
        pe = round(close / eps, 1) if comparable and close and close > 0 and eps > 0 else None
        rows.append({'end': end, 'eps': round(eps, 2), 'pe': pe})
    return rows


def pe_mismatch(price, eps, reported_pe):
    """True when price / EPS disagrees with the provider's own trailing P/E."""
    if not eps or eps <= 0 or not reported_pe or reported_pe <= 0:
        return False
    return abs(price / eps / reported_pe - 1) > 0.05


def project(info, symbol):
    price = finite(info.get('currentPrice')) or finite(info.get('regularMarketPrice'))
    if not price or price <= 0:
        return None
    currency = str(info.get('currency') or '')
    reported = str(info.get('financialCurrency') or currency)
    return {'ticker': symbol, 'name': str(info.get('longName') or info.get('shortName') or symbol),
            'currency': currency, 'price': price, 'eps': finite(info.get('trailingEps')),
            'pe': finite(info.get('trailingPE')), 'forward_pe': finite(info.get('forwardPE')),
            'currency_warning': reported != currency, 'reports_in': reported,
            'pe_warning': pe_mismatch(price, finite(info.get('trailingEps')), finite(info.get('trailingPE'))),
            'fetched_at': datetime.now(timezone.utc).isoformat()}


def lookup(symbol, client=None):
    """Cached quote. Visitors are limited when Yahoo would be called; the owner is not."""
    now = monotonic()
    with _lock:
        entry = _cache.get(symbol)
        if entry and now < entry[0]:
            return entry[1]
        while _calls and now - _calls[0][0] >= 60:
            _calls.popleft()
        if client is not None:
            if len(_calls) >= TOTAL_LIMIT or sum(c == client for _, c in _calls) >= CLIENT_LIMIT:
                raise Busy()
            _calls.append((now, client))
    try:
        info = fetch_info(symbol)
        result = project(info, symbol)
    except Exception as exc:  # yfinance raises many unrelated types
        logging.getLogger(__name__).warning('Live lookup failed: %s', type(exc).__name__)
        result = None
    if result:
        try:  # History is extra; a quote is still useful without it.
            raw, split, estimated = fetch_history(symbol)
            result.update(history=history_rows(raw, not result['currency_warning']), split_warning=split, estimated=estimated)
        except Exception:
            logging.getLogger(__name__).exception('EPS history failed for %s', symbol)
            result.update(history=[], split_warning=False)
        try:
            result['cash_flow'] = cash_flow.fetch(symbol, info)
        except Exception:
            logging.getLogger(__name__).exception('Cash flow failed for %s', symbol)
            result['cash_flow'] = None
    with _lock:
        if len(_cache) >= CACHE_SIZE:
            _cache.clear()
        _cache[symbol] = (now + (CACHE_SECONDS if result else FAILURE_SECONDS), result)
    return result


def fetched(entry):
    """When a stored lookup was made, or None."""
    try:
        moment = datetime.fromisoformat(entry['fetched_at'])
        return moment if moment.tzinfo else None
    except (KeyError, TypeError, ValueError):
        return None


def from_snapshot(symbol, market):
    """Fallback for watchlist companies: EPS implied by the saved price and P/E."""
    price = finite((market or {}).get('price'))
    pe = finite(((market or {}).get('valuations') or {}).get('PE'))
    if not price or price <= 0:
        return None
    return {'ticker': symbol, 'name': symbol, 'currency': market.get('currency') or '', 'price': price,
            'eps': round(price / pe, 4) if pe and pe > 0 else None, 'pe': pe, 'forward_pe': None,
            'currency_warning': False, 'pe_warning': False, 'split_warning': False, 'history': [],
            'snapshot': True, 'fetched_at': market.get('fetched_at')}


def clean_case(raw):
    if not isinstance(raw, dict):
        raise ValueError('Invalid scenario')
    case = {key: finite(raw.get(key)) for key in ('growth', 'multiple')}
    if None in case.values() or not -100 < case['growth'] <= 1000 or not 0 < case['multiple'] <= 10000:
        raise ValueError('Scenario growth or P/E is out of range')
    return case


def clean_view(raw):
    if not isinstance(raw, dict):
        raise ValueError('Expected a valuation object')
    view = {key: finite(raw.get(key)) for key in ('price', 'eps', 'growth', 'multiple', 'required')}
    if any(value is None for value in view.values()):
        raise ValueError('All five numbers are required')
    if min(view['price'], view['eps'], view['multiple']) <= 0 or min(view['growth'], view['required']) <= -100:
        raise ValueError('Price, EPS and P/E must be positive; percentages above -100')
    if max(view['price'], view['eps']) > 1e9 or max(view['growth'], view['required']) > 1000 or view['multiple'] > 10000:
        raise ValueError('One of the numbers is too large')
    for name in ('bear', 'bull'):
        if raw.get(name) is not None:
            view[name] = clean_case(raw[name])
    note = raw.get('note', '')
    if not isinstance(note, str) or len(note) > 2000:
        raise ValueError('The note can be at most 2000 characters')
    view['note'] = note.strip()
    view['currency'] = str(raw.get('currency') or '')[:8]
    return view


def entry_price(view):
    end = view['eps'] * (1 + view['growth'] / 100) ** 5 * view['multiple']
    return round(end / (1 + view['required'] / 100) ** 5, 2)


def register(app, host):
    """host supplies the app's GitHub helpers, looked up at request time."""
    def read(path, missing):
        try:
            return host.get_file(path, data=True)
        except requests.HTTPError as exc:
            if exc.response is None or exc.response.status_code != 404:
                raise
            return missing, None

    def write(path, content, sha, message):
        if sha:
            host.put_file(path, content, message, sha=sha, data=True)
            return
        import base64, json
        _, branch = host.repository_and_branch(data=True)
        response = requests.put(host.repo_url(path, data=True), headers=host.gh_headers(), timeout=20, json={
            'message': message, 'branch': branch,
            'content': base64.b64encode((json.dumps(content, indent=2, ensure_ascii=False) + '\n').encode()).decode()})
        response.raise_for_status()

    def private_json(body, status=200):
        response = jsonify(body)
        response.headers['Cache-Control'] = 'private, no-store'
        return response, status

    def snapshot(symbol):
        try:
            from prepared import select
            return from_snapshot(symbol, select(host._prepared_bundle(), 'watchlist', symbol))
        except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError, RuntimeError):
            return None

    def stored(symbol):
        try:
            entry = read(QUOTES, {})[0].get(symbol)
        except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError, RuntimeError):
            app.logger.exception('Stored lookups unavailable')
            return None
        return entry if fetched(entry) else None

    def start_fetch(symbol):
        """Ask GitHub Actions for this ticker. Returns when it was asked, or None."""
        now = datetime.now(timezone.utc)
        with _lock:
            earlier = _requested.get(symbol)
            if earlier and (now - earlier).total_seconds() < FETCH_SECONDS:
                return earlier
        try:
            _, branch = host.repository_and_branch()
            response = requests.post(host.api_repo_url(f'actions/workflows/{WORKFLOW}/dispatches'),
                                     headers=host.gh_headers(), timeout=20,
                                     json={'ref': branch, 'inputs': {'ticker': symbol}})
            response.raise_for_status()
        except (requests.RequestException, RuntimeError):
            app.logger.exception('Could not start the valuation lookup workflow')
            return None
        with _lock:
            _requested[symbol] = now
        return now

    def fetch_through_actions(symbol):
        """Yahoo did not answer this server: reuse a stored lookup or request one."""
        entry = stored(symbol)
        usable = entry if entry and not entry.get('no_data') else None
        if usable and (datetime.now(timezone.utc) - fetched(usable)).total_seconds() < QUOTE_SECONDS:
            return private_json(usable)
        fallback = {**usable, 'old': True} if usable else snapshot(symbol)
        since = start_fetch(symbol)
        if since:
            return private_json({'pending': True, 'since': since.isoformat(), 'fallback': fallback}, 202)
        if fallback:
            return private_json(fallback)
        return private_json({'error': 'Yahoo did not answer, and the GitHub lookup could not start. Type the numbers in instead.'}, 502)

    def fetch_result(symbol, since):
        try:
            since = datetime.fromisoformat(since)
            entry = stored(symbol)
            if not entry or fetched(entry) < since:
                return private_json({'pending': True}, 202)
        except (TypeError, ValueError):
            return private_json({'error': 'Invalid lookup time.'}, 400)
        with _lock:
            _requested.pop(symbol, None)
        if entry.get('no_data'):
            return private_json({'error': 'No data found for that ticker. Check the spelling, or type the numbers in.'}, 404)
        return private_json(entry)

    def public_lookup():
        # Off until the data provider's terms allow public lookups.
        return os.getenv('VALUATION_PUBLIC_LOOKUP', '').strip() == '1'

    def quote_response(symbol, public):
        try:
            symbol = ticker_symbol(symbol)
        except ValueError:
            return jsonify({'error': 'That is not a valid ticker.'}), 400
        client = None
        if public:
            forwarded = request.headers.get('X-Forwarded-For', '')
            client = forwarded.split(',')[0].strip() or request.remote_addr or ''
        try:
            result = lookup(symbol, client)
        except Busy:
            return jsonify({'error': 'Too many lookups right now. Wait a minute or type the numbers in.'}), 429
        if result is None and not public:
            return fetch_through_actions(symbol)
        if result is None:
            return jsonify({'error': 'No data found for that ticker. Type the numbers in instead.'}), 404
        return jsonify(result)

    @app.get('/api/public/valuation/<symbol>')
    def public_valuation_quote(symbol):
        if not public_lookup():
            return jsonify({'error': 'Automatic lookup is off here. Type the numbers in below.'}), 403
        return quote_response(symbol, public=True)

    @app.get('/api/public/valuation')
    def public_valuation_settings():
        return jsonify({'lookup': public_lookup()})

    @app.get('/api/private/valuation/<symbol>')
    def private_valuation_quote(symbol):
        error = host.require_auth()
        if error:
            return error
        if 'since' not in request.args:
            return quote_response(symbol, public=False)
        try:
            return fetch_result(ticker_symbol(symbol), request.args['since'])
        except ValueError:
            return jsonify({'error': 'That is not a valid ticker.'}), 400

    @app.get('/api/private/valuations')
    def valuations_get():
        error = host.require_auth()
        if error:
            return error
        try:
            return private_json(read(PATH, {})[0])
        except (requests.RequestException, ValueError, KeyError, TypeError, RuntimeError):
            app.logger.exception('Saved valuations unavailable')
            return private_json({'error': 'Could not load saved valuations.'}, 502)

    @app.get('/api/private/valuation-models')
    def valuation_models_get():
        error = host.require_auth()
        if error:
            return error
        try:
            return private_json(read(MODELS, {})[0])
        except (requests.RequestException, ValueError, KeyError, TypeError, RuntimeError):
            app.logger.exception('Preferred models unavailable')
            return private_json({'error': 'Could not load your preferred models.'}, 502)

    @app.post('/api/private/valuation-models/<symbol>')
    def valuation_models_post(symbol):
        """Remember which model to open for a company."""
        error = host.require_auth()
        if error:
            return error
        body = request.get_json(silent=True)
        model = body.get('model') if isinstance(body, dict) else None
        try:
            symbol = ticker_symbol(symbol)
            if model not in ('pe', 'cash'):
                raise ValueError('Unknown valuation model.')
        except ValueError as exc:
            return private_json({'error': str(exc)}, 400)
        try:
            models, sha = read(MODELS, {})
            if models.get(symbol) != model:
                models[symbol] = model
                write(MODELS, models, sha, f'Prefer a valuation model for {symbol}')
        except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError, RuntimeError):
            app.logger.exception('Preferred model save failed')
            return private_json({'error': 'Could not remember it. Try again.'}, 502)
        return private_json({'models': models})

    @app.post('/api/private/valuations/<symbol>')
    def valuations_post(symbol):
        """Save a dated view and, if asked, add its entry price as a price target."""
        error = host.require_auth()
        if error:
            return error
        body = request.get_json(silent=True)
        try:
            symbol = ticker_symbol(symbol)
            view = clean_view(body)
            target = entry_price(view)
            alert = body.get('alert') is True
            if alert and not 0 < target < view['price']:
                raise ValueError('The entry price is not below the current price, so the alert would fire at once.')
        except (ValueError, TypeError, OverflowError) as exc:
            return private_json({'error': str(exc)}, 400)
        view.update(id=uuid4().hex, date=datetime.now(timezone.utc).date().isoformat(), entry=target, alert=False)
        try:
            saved, sha = read(PATH, {})
            saved[symbol] = ([view] + saved.get(symbol, []))[:MAX_VIEWS]
            write(PATH, saved, sha, f'Save {symbol} valuation')
        except (requests.RequestException, ValueError, KeyError, TypeError, RuntimeError):
            app.logger.exception('Valuation save failed')
            return private_json({'error': 'Could not save. Reload and try again.'}, 502)
        if not alert:
            return private_json({'saved': saved, 'message': f'Saved {symbol}.'})
        try:
            watchlist, watch_sha = read(WATCHLIST, {})
            watchlist = validate_watchlist(watchlist)
            entry = watchlist.setdefault(symbol, {'price_targets': [], 'valuation_targets': {}})
            # A new valuation alert replaces the one from an earlier valuation.
            earlier = {v['entry'] for v in saved[symbol] if v.get('alert')}
            replaced = sorted((earlier & set(entry['price_targets'])) - {target})
            entry['price_targets'] = sorted((set(entry['price_targets']) - earlier) | {target})
            write(WATCHLIST, watchlist, watch_sha, f'Add {symbol} price target from valuation')
        except (requests.RequestException, ValueError, KeyError, TypeError, RuntimeError):
            app.logger.exception('Valuation alert failed')
            return private_json({'saved': saved, 'error': 'The view was saved, but the alert was not added.'}, 502)
        try:  # Mark the view; the alert already exists if this fails.
            saved, sha = read(PATH, {})
            for item in saved[symbol]:
                item['alert'] = item['id'] == view['id']
            write(PATH, saved, sha, f'Mark {symbol} alert')
        except (requests.RequestException, ValueError, KeyError, TypeError, RuntimeError, IndexError):
            app.logger.exception('Could not mark the alert on the saved view')
        message = f'Saved {symbol} and added a price target at {target}.'
        if replaced:
            message += f" It replaces {', '.join(map(str, replaced))} from an earlier valuation."
        return private_json({'saved': saved, 'message': message})

    @app.delete('/api/private/valuations/<symbol>/<view_id>')
    def valuations_delete(symbol, view_id):
        error = host.require_auth()
        if error:
            return error
        try:
            saved, sha = read(PATH, {})
            kept = [view for view in saved.get(symbol, []) if view.get('id') != view_id]
            if len(kept) == len(saved.get(symbol, [])):
                return private_json({'error': 'That view is already gone. Reload the tab.'}, 404)
            saved[symbol] = kept
            if not kept:
                del saved[symbol]
            write(PATH, saved, sha, f'Remove {symbol} valuation')
        except (requests.RequestException, ValueError, KeyError, TypeError, RuntimeError):
            app.logger.exception('Valuation removal failed')
            return private_json({'error': 'Could not remove it. Reload and try again.'}, 502)
        return private_json({'saved': saved, 'message': 'Removed. Any price target stays on your watchlist.'})
