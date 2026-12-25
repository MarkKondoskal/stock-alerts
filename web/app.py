
"""Server-side bridge between the dashboard and GitHub/Discord.

Code and GitHub Actions live in GITHUB_REPOSITORY.
Private portfolio/watchlist JSON files live in GITHUB_DATA_REPOSITORY.

Never expose GitHub tokens or Discord webhooks in browser code.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from watchlist_rules import validate_watchlist

import base64
import hmac
import json
import os
from urllib.parse import quote

import requests
from flask import Flask, jsonify, request, send_from_directory

# Load web/.env locally. Environment variables supplied by the host take precedence.
dotenv_path = os.path.join(os.path.dirname(__file__), ".env")
if os.path.isfile(dotenv_path):
    from dotenv import load_dotenv
    load_dotenv(dotenv_path)

app = Flask(__name__, static_folder="static", static_url_path="/static")
API = "https://api.github.com"


def config():
    """Read configuration from environment variables."""
    return {
        "token": os.getenv("GITHUB_TOKEN", "").strip(),
        "repo": os.getenv("GITHUB_REPOSITORY", "").strip(),
        "branch": os.getenv("GITHUB_BRANCH", "main").strip() or "main",
        "password": os.getenv("DASHBOARD_PASSWORD", "").strip(),
        "data_repo": os.getenv("GITHUB_DATA_REPOSITORY", "").strip(),
        "data_branch": os.getenv("GITHUB_DATA_BRANCH", "main").strip() or "main",
    }


def require_auth():
    """Authenticate dashboard API requests and validate required settings."""
    cfg = config()

    if not cfg["password"]:
        return jsonify({
            "error": "Server setup error: DASHBOARD_PASSWORD is not configured."
        }), 503

    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer ") or not hmac.compare_digest(auth[7:].encode(), cfg["password"].encode()):
        return jsonify({
            "error": "Unauthorized. Enter your dashboard password."
        }), 401

    if not cfg["token"] or not cfg["repo"]:
        return jsonify({
            "error": "Server setup error: GITHUB_TOKEN and GITHUB_REPOSITORY are required."
        }), 503

    if not cfg["data_repo"]:
        return jsonify({
            "error": "Server setup error: GITHUB_DATA_REPOSITORY is not configured."
        }), 503

    return None


def gh_headers():
    """Headers used for authenticated GitHub API calls."""
    token = config()["token"]
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def repository_and_branch(data=False):
    """Return the selected repository and branch."""
    cfg = config()

    if data:
        repository = cfg["data_repo"]
        branch = cfg["data_branch"]
        label = "Private data repository"
    else:
        repository = cfg["repo"]
        branch = cfg["branch"]
        label = "Code repository"

    if not repository:
        raise RuntimeError(f"{label} is not configured.")

    # Prevent malformed repository names from entering API URLs.
    parts = repository.split("/")
    if len(parts) != 2 or not all(parts):
        raise RuntimeError(
            f"{label} must be configured as OWNER/REPOSITORY."
        )

    return repository, branch


def repo_url(path, data=False):
    """Build a GitHub Contents API URL for a file."""
    repository, branch = repository_and_branch(data=data)
    safe_path = quote(path.strip("/"), safe="/")
    safe_branch = quote(branch, safe="")

    return (
        f"{API}/repos/{repository}/contents/{safe_path}"
        f"?ref={safe_branch}"
    )


def api_repo_url(path, data=False):
    """Build a GitHub repository API URL, e.g. Actions endpoints."""
    repository, _ = repository_and_branch(data=data)
    safe_path = path.strip("/")
    return f"{API}/repos/{repository}/{safe_path}"


def get_file(path, data=False):
    """Read and decode a JSON file from the selected repository."""
    response = requests.get(
        repo_url(path, data=data),
        headers=gh_headers(),
        timeout=20,
    )
    response.raise_for_status()

    payload = response.json()
    if "content" not in payload or "sha" not in payload:
        raise ValueError(f"GitHub did not return file content for {path}.")

    raw = base64.b64decode(payload["content"]).decode("utf-8")
    return json.loads(raw), payload["sha"]


def put_file(path, content, message, sha, data=False):
    """Commit an update against the file revision the editor loaded."""
    _, branch = repository_and_branch(data=data)
    url = repo_url(path, data=data)

    raw = json.dumps(content, indent=2, ensure_ascii=False) + "\n"
    encoded = base64.b64encode(raw.encode("utf-8")).decode("utf-8")

    payload = {
        "message": message,
        "content": encoded,
        "sha": sha,
        "branch": branch,
    }

    response = requests.put(
        url,
        headers=gh_headers(),
        json=payload,
        timeout=20,
    )
    response.raise_for_status()
    return response.json()


@app.get("/")
def index():
    response = send_from_directory(app.static_folder, "index.html")
    response.headers['Cache-Control'] = 'no-store'
    return response


@app.get("/api/health")
def health():
    cfg = config()
    return jsonify({
        "service": "stock-alerts-dashboard",
        "configured": bool(
            cfg["password"]
            and cfg["token"]
            and cfg["repo"]
            and cfg["data_repo"]
        ),
        "code_repository_configured": bool(cfg["repo"]),
        "private_data_repository_configured": bool(cfg["data_repo"]),
        "github_token_configured": bool(cfg["token"]),
        "dashboard_password_configured": bool(cfg["password"]),
    })


@app.get("/api/watchlist")
def watchlist_get():
    err = require_auth()
    if err:
        return err

    try:
        watchlist, sha = get_file("alerts/watchlist.json", data=True)
        if not isinstance(watchlist, dict):
            return jsonify({
                "error": "Watchlist file must contain a JSON object."
            }), 502
        response = jsonify(watchlist)
        response.set_etag(sha)
        response.headers['Cache-Control'] = 'no-store'
        return response

    except requests.RequestException:
        app.logger.exception("GitHub request failed while reading watchlist")
        return jsonify({
            "error": "Could not read watchlist from the private GitHub repository. "
                     "Check the token permissions, repository, branch, and file path."
        }), 502
    except (ValueError, KeyError, TypeError, RuntimeError):
        app.logger.exception("Could not parse or locate the watchlist")
        return jsonify({
            "error": "Could not parse or locate the private watchlist. "
                     "Check the server log for details."
        }), 502


@app.put("/api/watchlist")
def watchlist_put():
    err = require_auth()
    if err:
        return err

    revisions = request.if_match.as_set()
    sha = next(iter(revisions), '')
    if len(revisions) != 1 or len(sha) != 40 or any(c not in '0123456789abcdef' for c in sha):
        return jsonify({'error': 'Reload the Watchlist before saving.'}), 428

    incoming = request.get_json(silent=True)
    if not isinstance(incoming, dict):
        return jsonify({
            "error": "Expected watchlist JSON object."
        }), 400

    try:
        cleaned = validate_watchlist(incoming)
    except (ValueError, TypeError, OverflowError) as exc:
        return jsonify({'error': str(exc)}), 400

    try:
        result = put_file(
            "alerts/watchlist.json",
            cleaned,
            "Update watchlist from web dashboard",
            sha=sha,
            data=True,
        )

        response = jsonify({
            "ok": True,
            "message": "Watchlist saved to the private data repository.",
            "commit": result.get("commit", {}).get("sha"),
        })
        response.set_etag(result['content']['sha'])
        response.headers['Cache-Control'] = 'no-store'
        return response

    except requests.HTTPError as exc:
        if exc.response is not None and exc.response.status_code in (409, 422):
            return jsonify({'error': 'The watchlist changed. Reopen Watchlist to load the latest targets before saving.'}), 409
        app.logger.exception('Watchlist update failed')
        return jsonify({'error': 'Could not save the watchlist to GitHub.'}), 502

    except requests.RequestException:
        app.logger.exception("GitHub request failed while saving watchlist")
        return jsonify({
            "error": "Could not save the watchlist to the private GitHub repository. "
                     "Check token write permissions and the server log."
        }), 502
    except (ValueError, KeyError, TypeError, RuntimeError):
        app.logger.exception("Could not save the watchlist")
        return jsonify({
            "error": "Could not save the watchlist. Check the server log for details."
        }), 502


@app.get("/api/portfolio")
def portfolio_get():
    err = require_auth()
    if err:
        return err

    try:
        portfolio, _ = get_file(
            "portfolio/marks_portfolio.json",
            data=True,
        )

        if not isinstance(portfolio, dict):
            return jsonify({
                "error": "Portfolio file must contain a JSON object."
            }), 502

        positions = []
        total_cost = 0.0

        for ticker, item in portfolio.items():
            if ticker == "closed_positions" or not isinstance(item, dict):
                continue

            shares = float(item.get("shares", 0) or 0)
            avg_price = float(item.get("avg_price", 0) or 0)
            cost_basis = shares * avg_price
            realized_pl = float(item.get("realized_pl", 0) or 0)

            total_cost += cost_basis
            positions.append({
                "ticker": ticker,
                "shares": shares,
                "avg_price": avg_price,
                "cost_basis": cost_basis,
                "realized_pl": realized_pl,
            })

        positions.sort(key=lambda position: position["cost_basis"], reverse=True)

        return jsonify({
            "positions": positions,
            "position_count": len(positions),
            "total_cost_basis": total_cost,
            "note": (
                "Cost basis from private repository. Live market value is not "
                "shown unless a live quote source is configured."
            ),
        })

    except requests.RequestException:
        app.logger.exception("GitHub request failed while reading portfolio")
        return jsonify({
            "error": "Could not read the portfolio from the private GitHub repository. "
                     "Check token permissions, repository, branch, and file path."
        }), 502
    except (ValueError, KeyError, TypeError, RuntimeError):
        app.logger.exception("Could not parse or locate the portfolio")
        return jsonify({
            "error": "Could not parse or locate the private portfolio. "
                     "Check the server log for details."
        }), 502


@app.get("/api/workflows")
def workflows_get():
    err = require_auth()
    if err:
        return err

    cfg = config()

    try:
        response = requests.get(
            api_repo_url("actions/runs"),
            headers=gh_headers(),
            params={
                "branch": cfg["branch"],
                "per_page": 15,
            },
            timeout=20,
        )

        if not response.ok:
            app.logger.error(
                "GitHub Actions history request failed: %s %s",
                response.status_code,
                response.text[:300],
            )
            return jsonify({
                "error": f"GitHub Actions API error ({response.status_code}). "
                         "Check token permissions."
            }), response.status_code

        runs = []
        for item in response.json().get("workflow_runs", []):
            runs.append({
                "id": item.get("id"),
                "name": item.get("name"),
                "status": item.get("status"),
                "conclusion": item.get("conclusion"),
                "event": item.get("event"),
                "created_at": item.get("created_at"),
                "html_url": item.get("html_url"),
                "path": item.get("path"),
            })

        return jsonify(runs)

    except requests.RequestException:
        app.logger.exception("GitHub request failed while loading workflows")
        return jsonify({
            "error": "Could not load GitHub Actions history."
        }), 502
    except (ValueError, RuntimeError):
        app.logger.exception("Could not process workflow history")
        return jsonify({
            "error": "Could not process GitHub Actions history."
        }), 502


@app.post("/api/workflows/dispatch")
def workflow_dispatch():
    err = require_auth()
    if err:
        return err

    body = request.get_json(silent=True) or {}
    workflow = str(body.get("workflow", "")).strip()

    allowed = {
        "dashboard_snapshots.yml",
        "stock_checker.yml",
        "watchlist_manager.yml",
        "earnings_report.yml",
        "economic_alert.yml",
        "heartbeat.yml",
        "portfolio_summary.yml",
    }

    if workflow not in allowed:
        return jsonify({
            "error": "Workflow is not on the dashboard allowlist."
        }), 400

    cfg = config()

    try:
        response = requests.post(
            api_repo_url(
                f"actions/workflows/{quote(workflow, safe='')}/dispatches"
            ),
            headers=gh_headers(),
            json={"ref": cfg["branch"]},
            timeout=20,
        )

        if response.status_code != 204:
            app.logger.error(
                "Workflow dispatch failed: %s %s",
                response.status_code,
                response.text[:300],
            )
            return jsonify({
                "error": (
                    f"GitHub could not dispatch workflow "
                    f"({response.status_code}). Check Actions permissions "
                    "and the workflow filename."
                )
            }), response.status_code

        return jsonify({
            "ok": True,
            "message": (
                f"Dispatch requested for {workflow}. "
                "Refresh workflow history in a few seconds."
            ),
        })

    except requests.RequestException:
        app.logger.exception("GitHub request failed while dispatching workflow")
        return jsonify({
            "error": "Could not contact GitHub to dispatch the workflow."
        }), 502


@app.post("/api/discord/test")
def discord_test():
    err = require_auth()
    if err:
        return err

    hook = os.getenv("DISCORD_STOCK_WEBHOOK", "").strip()
    if not hook:
        return jsonify({
            "error": "DISCORD_STOCK_WEBHOOK is not configured on the dashboard server."
        }), 503

    try:
        response = requests.post(
            hook,
            json={
                "content": (
                    "✅ Stock Alerts dashboard test: "
                    "Discord webhook delivery succeeded."
                )
            },
            timeout=15,
        )

        if response.status_code not in (200, 204):
            app.logger.error(
                "Discord webhook rejected test: %s %s",
                response.status_code,
                response.text[:200],
            )
            return jsonify({
                "error": f"Discord rejected the test ({response.status_code})."
            }), 502

        return jsonify({
            "ok": True,
            "message": "Discord accepted the test message.",
        })

    except requests.RequestException:
        app.logger.exception("Discord webhook request failed")
        return jsonify({
            "error": "Could not contact Discord."
        }), 502


# ---------------------------------------------------------
# PUBLIC READ-ONLY DASHBOARD
# ---------------------------------------------------------

@app.get("/public")
def public_dashboard():
    """Serve the public, read-only dashboard."""
    return send_from_directory(app.static_folder, "public.html")


@app.get("/api/public/portfolio")
def public_portfolio_get():
    """Compatibility endpoint with a market-value percentage projection."""
    try:
        from account_public import snapshot
        us, dk = _account_documents()
        data = snapshot(us, dk, 'combined', include_etfs=True)
        positions = [{'ticker': row['ticker'], 'allocation_pct': row['allocation_pct']}
                     for row in data['holdings']]
        return jsonify({'positions': positions, 'position_count': len(positions),
                        'allocation_basis': 'latest market value'})
    except (requests.RequestException, ValueError, KeyError, TypeError, RuntimeError):
        app.logger.exception('Could not load public portfolio')
        return jsonify({'error': 'Could not load public portfolio data.'}), 502


@app.get("/api/public/watchlist")
def public_watchlist_get():
    """Publish watchlist tickers and targets without write access."""
    try:
        watchlist, _ = get_file("alerts/watchlist.json", data=True)

        if not isinstance(watchlist, dict):
            return jsonify({"error": "Invalid watchlist data."}), 502

        # Explicit allowlist: only ticker names and configured targets.
        public_watchlist = {}

        for ticker, item in watchlist.items():
            if not isinstance(item, dict):
                continue

            price_targets = item.get("price_targets", [])
            valuation_targets = item.get("valuation_targets", {})

            if not isinstance(price_targets, list):
                price_targets = []

            if not isinstance(valuation_targets, dict):
                valuation_targets = {}

            clean_valuation = {}
            for metric in ("FxPE", "PE", "P/S"):
                directions = valuation_targets.get(metric, {})
                if not isinstance(directions, dict):
                    continue

                clean_directions = {}
                for direction in ("trim", "buy"):
                    values = directions.get(direction, [])
                    if isinstance(values, list):
                        clean_directions[direction] = [
                            v for v in values
                            if isinstance(v, (int, float))
                            and not isinstance(v, bool)
                        ]

                if clean_directions:
                    clean_valuation[metric] = clean_directions

            public_watchlist[str(ticker).upper()] = {
                "price_targets": [
                    v for v in price_targets
                    if isinstance(v, (int, float))
                    and not isinstance(v, bool)
                ],
                "valuation_targets": clean_valuation,
            }

        return jsonify(public_watchlist)

    except (requests.RequestException, ValueError, KeyError,
            TypeError, RuntimeError):
        app.logger.exception("Could not load public watchlist")
        return jsonify({
            "error": "Could not load public watchlist data."
        }), 502


def _prepared_bundle():
    from prepared import PATH, unpack
    from public_cache import cached
    cfg = config()
    def read():
        try:
            bundle, _ = get_file(PATH, data=True)
            return unpack(bundle)
        except (requests.RequestException, ValueError, KeyError, TypeError, RuntimeError, OSError):
            return {}
    return cached(('prepared', cfg['data_repo'], cfg['data_branch'], cfg['token']), read)


def _prepared_result(section, key, us, dk, bundle=None):
    from prepared import select
    if bundle is None:
        bundle = _prepared_bundle()
    result = select(bundle, section, key, us, dk)
    if result is not None:
        if section == 'analytics' and 'gainers_window' not in result and not result.get('drivers'):
            from performance_drivers import drivers
            parts = key.split(':')
            result = {**result, **drivers(result.get('performance', []), parts[0], parts[1], parts[2] == '1', _private_csv)}
        if section == 'public':
            if any('return_since_cost_pct' not in row or 'cost_per_share' not in row or 'current_price' not in row for row in result.get('holdings', [])):
                private = select(bundle, 'private', key, us, dk)
                if private is None:
                    return None
                returns = {row['ticker']: {'return_since_cost_pct': row.get('return_since_cost_pct'),
                                          'cost_per_share': row.get('average_cost_per_share'),
                                          'current_price': row.get('current_price')}
                           for row in private.get('holdings', [])}
                result = {**result, 'holdings': [
                    {**row, **returns.get(row['ticker'], {'return_since_cost_pct': None, 'cost_per_share': None, 'current_price': None})}
                    for row in result.get('holdings', [])
                ]}
            fields = {'ticker', 'sector', 'currency', 'allocation_pct', 'return_since_cost_pct', 'cost_per_share', 'current_price'}
            result = {**result, 'holdings': [
                {name: value for name, value in row.items() if name in fields}
                for row in result.get('holdings', [])
            ]}
        # Explicit public projections: the private bundle is never an API response.
        allowed = ({'holdings', 'sectors', 'basis', 'missing_tickers', 'quote_dates',
                    'market_data_through', 'stale_tickers', 'as_of', 'positions_as_of',
                    'account', 'currency', 'include_etfs'} if section == 'public' else
                   {'period', 'account', 'currency', 'include_etfs', 'performance', 'spy',
                    'gainers', 'gainers_window', 'performance_note', 'available_from', 'performance_through',
                    'missing_tickers', 'spy_selected_period', 'drivers', 'drivers_note', 'drivers_total_pp'} if section == 'analytics' else None)
        if allowed:
            result = {k: v for k, v in result.items() if k in allowed}
    return result


@app.get('/api/private/alert-history')
def alert_history_get():
    error = require_auth()
    if error:
        return error
    try:
        try:
            events, _ = get_file('alerts/alert_history.json', data=True)
        except requests.HTTPError as exc:
            if exc.response is None or exc.response.status_code != 404:
                raise
            events = []
        allowed = {'id', 'created_at', 'updated_at', 'ticker', 'metric', 'direction',
                   'target', 'actual', 'status'}
        response = jsonify({'events': [{k: v for k, v in event.items() if k in allowed}
                                      for event in sorted(events, key=lambda x: x['created_at'], reverse=True)[:200]]})
        response.headers['Cache-Control'] = 'private, no-store'
        return response
    except (requests.RequestException, ValueError, KeyError, TypeError, RuntimeError):
        app.logger.exception('Private alert history unavailable')
        return jsonify({'error': 'Could not load alert history.'}), 502


@app.get('/api/public/watchlist-market')
def watchlist_market_get():
    from prepared import select
    from watchlist_market import enrich
    try:
        targets, _ = get_file('alerts/watchlist.json', data=True)
        targets = validate_watchlist(targets)
        bundle = _prepared_bundle()
        rows = {}
        for ticker, entry in targets.items():
            market = select(bundle, 'watchlist', ticker)
            rows[ticker] = enrich(entry, market)
        response = jsonify(rows)
        response.headers['Cache-Control'] = 'public, max-age=30'
        return response
    except (requests.RequestException, ValueError, KeyError, TypeError, RuntimeError):
        return jsonify({'error': 'Watchlist market data unavailable.'}), 502


def _account_documents():
    # Only public reads are cached; authenticated views read through after edits.
    def build():
        from concurrent.futures import ThreadPoolExecutor
        # Independent GitHub reads overlap; both must succeed before returning.
        with ThreadPoolExecutor(max_workers=2) as pool:
            us = pool.submit(get_file, "portfolio/merrill_portfolio.json", data=True)
            dk = pool.submit(get_file, "portfolio/nordnet_portfolio.json", data=True)
            return us.result()[0], dk.result()[0]
    if request.path.startswith('/api/public/'):
        from public_cache import cached
        cfg = config()
        return cached(('accounts', cfg['data_repo'], cfg['data_branch'], cfg['token']), build)
    return build()


def _public_analytics_inputs():
    from concurrent.futures import ThreadPoolExecutor

    # Fetch independently, then validate the prepared result against both
    # account documents. Keep request-scoped cache selection on this thread.
    with ThreadPoolExecutor(max_workers=1) as pool:
        bundle = pool.submit(_prepared_bundle)
        us, dk = _account_documents()
        return us, dk, bundle.result()


def _private_csv(path):
    """Read an allowlisted CSV from the private repository, server-side only."""
    if path not in (
        "portfolio/performance/attribution_us.csv",
        "portfolio/performance/attribution_us_excluded.csv",
        "portfolio/performance/attribution_dk.csv",
        "portfolio/performance/attribution_dk_excluded.csv",
        "portfolio/performance/attribution_combined.csv",
        "portfolio/performance/attribution_combined_excluded.csv",
        "portfolio/performance/merrill_history_provisional.csv",
        "portfolio/performance/nordnet_all_available_provisional.csv",
        "portfolio/performance/combined_history_provisional.csv",
        "portfolio/performance/merrill_no_etf_history_provisional.csv",
        "portfolio/performance/combined_no_etf_history_provisional.csv",
        "portfolio/performance/nordnet_no_etf_all_available_provisional.csv",
    ):
        raise ValueError("Unapproved private file path")
    from performance_files import read_history

    def fetch(file_path):
        response = requests.get(repo_url(file_path, data=True), headers=gh_headers(), timeout=20)
        response.raise_for_status()
        return base64.b64decode(response.json()["content"]).decode("utf-8")

    if request.path.startswith('/api/public/'):
        from public_cache import cached
        cfg = config()
        return cached(('history', path, cfg['data_repo'], cfg['data_branch'], cfg['token']), lambda: read_history(path, fetch))
    return read_history(path, fetch)


@app.get("/api/public/analytics")
def public_analytics_get():
    """Public analytics: never return private quantities, values, or transactions."""
    from account_public import FIXED_PERFORMANCE_BASELINE, PERIODS, analytics, public_period
    from prepared import select

    account = request.args.get("account", "combined").lower()
    period = request.args.get("period", "1M").upper()
    currency = request.args.get("currency", "USD").upper()
    include_etfs = request.args.get("etfs", "excluded").lower() == "included"
    if request.args.get("etfs", "excluded").lower() not in ("included", "excluded"):
        return jsonify({"error": "Invalid ETF mode."}), 400
    if currency not in ("USD", "DKK") or account not in ("combined", "us", "dk") or period not in PERIODS:
        return jsonify({"error": "Invalid account or period."}), 400
    try:
        us, dk, bundle = _public_analytics_inputs()
        key = f'{account}:{currency}:{int(include_etfs)}'
        baseline = FIXED_PERFORMANCE_BASELINE.isoformat()
        fixed = select(bundle, 'analytics', f'{key}:SINCE2026', us, dk)
        fixed_through = fixed.get('performance_through') if fixed else None
        result = None
        if fixed_through:
            effective_period = public_period(period, fixed_through)
            result = _prepared_result('analytics', f'{key}:{effective_period}', us, dk, bundle=bundle)
        if (result is None
                or any(point['date'] < baseline
                       for series in ('performance', 'spy') for point in result.get(series, []))
                or (result.get('gainers_window') or {}).get('from', baseline) < baseline):
            result = analytics(us, dk, account, period, _private_csv, currency=currency,
                               include_etfs=include_etfs, public_only=True)
        result = {**result, 'period': period}
        if 'gainers' in result:
            gainers = [row for row in result['gainers'] if row['from'] >= baseline]
            if len(gainers) != len(result['gainers']):
                omitted = {row['ticker'] for row in result['gainers'] if row['from'] < baseline}
                result['missing_tickers'] = sorted(set(result.get('missing_tickers', [])) | omitted)
            result['gainers'] = gainers
        response = jsonify(result)
        response.headers["Cache-Control"] = "public, max-age=60"
        return response
    except (requests.RequestException, RuntimeError, ValueError, TypeError,
            KeyError, ImportError):
        app.logger.exception("Public account analytics unavailable")
        return jsonify({"error": "Portfolio analytics temporarily unavailable."}), 502


@app.get("/api/public/analytics/snapshot")
def public_analytics_snapshot_get():
    account = request.args.get("account", "combined").lower()
    currency = request.args.get("currency", "USD").upper()
    etf_mode = request.args.get("etfs", "excluded").lower()
    if account not in ("combined", "us", "dk") or currency not in ("USD", "DKK") or etf_mode not in ("included", "excluded"):
        return jsonify({"error": "Invalid account, currency or ETF mode."}), 400
    try:
        from account_public import snapshot
        us, dk, bundle = _public_analytics_inputs()
        key = f'{account}:{currency}:{int(etf_mode == "included")}'
        prepared_result = _prepared_result('public', key, us, dk, bundle=bundle)
        response = jsonify(prepared_result if prepared_result is not None else snapshot(us, dk, account, currency=currency, include_etfs=(etf_mode == "included")))
        response.headers["Cache-Control"] = "public, max-age=60"
        return response
    except (requests.RequestException, RuntimeError, ValueError, TypeError,
            KeyError, ImportError):
        app.logger.exception("Public account snapshot unavailable")
        return jsonify({"error": "Portfolio snapshot temporarily unavailable."}), 502


@app.get("/api/public/workflows")
def public_workflows_get():
    """Publish workflow status and run timestamps only."""
    try:
        cfg = config()
        response = requests.get(
            api_repo_url("actions/runs"),
            headers=gh_headers(),
            params={
                "branch": cfg["branch"],
                "per_page": 10,
            },
            timeout=20,
        )
        response.raise_for_status()

        runs = []
        for item in response.json().get("workflow_runs", []):
            runs.append({
                "name": item.get("name"),
                "status": item.get("status"),
                "conclusion": item.get("conclusion"),
                "created_at": item.get("created_at"),
                "html_url": item.get("html_url"),
            })

        return jsonify(runs)

    except (requests.RequestException, ValueError, KeyError, TypeError):
        app.logger.exception("Could not load public workflow history")
        return jsonify({
            "error": "Could not load workflow history."
        }), 502





@app.get('/api/private/holdings/snapshot')
def private_holdings_snapshot_get():
    """Latest private market values from the SAME two account files as /public."""
    err = require_auth()
    if err:
        return err
    account = request.args.get('account', 'combined').lower()
    currency = request.args.get('currency', 'USD').upper()
    etfs = request.args.get('etfs', 'excluded').lower()
    if account not in ('combined', 'us', 'dk') or currency not in ('USD', 'DKK') or etfs not in ('excluded', 'included'):
        return jsonify({'error': 'Invalid account, currency or ETF filter'}), 400
    try:
        from private_holdings import private_snapshot
        us, dk = _account_documents()
        key = f'{account}:{currency}:{int(etfs == "included")}'
        prepared_result = _prepared_result('private', key, us, dk)
        result = jsonify(prepared_result if prepared_result is not None else private_snapshot(us, dk, account, currency, etfs == 'included'))
        result.headers['Cache-Control'] = 'private, no-store'
        return result
    except Exception:
        app.logger.exception('Private valuation unavailable')
        return jsonify({'error': 'Could not load account values or market prices; retry later.'}), 502


@app.get('/api/private/holdings/intraday')
def private_holdings_intraday_get():
    err = require_auth()
    if err:
        return err
    account = request.args.get('account', 'combined').lower()
    currency = request.args.get('currency', 'USD').upper()
    etfs = request.args.get('etfs', 'excluded').lower()
    if account not in ('combined', 'us', 'dk') or currency not in ('USD', 'DKK') or etfs not in ('excluded', 'included'):
        return jsonify({'error': 'Invalid account, currency or ETF filter'}), 400
    try:
        from intraday_performance import intraday
        us, dk = _account_documents()
        response = jsonify(intraday(us, dk, account, currency, etfs == 'included'))
        response.headers['Cache-Control'] = 'private, no-store'
        return response
    except Exception:
        app.logger.exception('Private intraday performance unavailable')
        return jsonify({'error': 'Intraday quotes are temporarily unavailable.'}), 502


@app.get('/api/private/holdings/analytics')
def private_holdings_analytics_get():
    """Read-only performance data; uses exactly the same series as /public."""
    err = require_auth()
    if err:
        return err
    account = request.args.get('account', 'combined').lower()
    currency = request.args.get('currency', 'USD').upper()
    etfs = request.args.get('etfs', 'excluded').lower()
    period = request.args.get('period', 'YTD').upper()
    from account_public import PERIODS
    if account not in ('combined', 'us', 'dk') or currency not in ('USD', 'DKK') or etfs not in ('excluded', 'included') or period not in PERIODS:
        return jsonify({'error': 'Invalid account, currency, ETF filter or period'}), 400
    try:
        from account_public import analytics
        us, dk = _account_documents()
        key = f'{account}:{currency}:{int(etfs == "included")}:{period}'
        prepared_result = _prepared_result('analytics', key, us, dk)
        result = jsonify(prepared_result if prepared_result is not None else analytics(us, dk, account, period, _private_csv,
                                   currency=currency, include_etfs=(etfs == 'included')))
        result.headers['Cache-Control'] = 'private, no-store'
        return result
    except Exception:
        app.logger.exception('Private historical analytics unavailable')
        return jsonify({'error': 'Could not load portfolio historical analytics.'}), 502


@app.get('/api/private/accounts')
def private_accounts():
    err=require_auth()
    if err:return err
    try:
        from trade_manager import FILES
        result={}
        for account,path in FILES.items():
            data,_=get_file(path,data=True)
            result[account]={
                'account_name': data.get('account_name',account),
                'positions_as_of':data.get('positions_as_of'),
                'manual_trade_last_updated':data.get('manual_trade_last_updated'),
                'positions':[
                    {'ticker':p['ticker'],'quantity':p['quantity'],
                     'average_cost_per_share':p.get('average_cost_per_share'),
                     'cost_currency':p.get('cost_currency')}
                    for p in data.get('positions',[])],
            }
        response=jsonify(result)
        response.headers['Cache-Control']='no-store'
        return response
    except Exception:
        app.logger.exception('Private accounts query failed')
        return jsonify({'error':'Could not load private accounts'}),502


@app.get('/api/public/trade-activity')
def public_trade_activity():
    from trade_journal import public_activity
    account = request.args.get('account', 'combined').lower()
    if account not in ('combined', 'us', 'dk'):
        return jsonify({'error': 'Invalid account selection'}), 400
    try:
        us, dk = _account_documents()
        documents = {'combined': (us, dk), 'us': (us,), 'dk': (dk,)}
        response = jsonify({'trades': public_activity(documents[account])})
        response.headers['Cache-Control'] = 'no-store'
        return response
    except Exception:
        app.logger.exception('Public trade activity query failed')
        return jsonify({'error': 'Could not load shared trade activity'}), 502


@app.patch('/api/private/trades/journal')
def private_trade_journal_update():
    error = require_auth()
    if error:
        return error
    from trade_journal import journal_trades, journal_update
    from trade_manager import FILES
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or body.get('account') not in ('us', 'dk'):
        return jsonify({'error': 'Choose a trade to edit'}), 400
    try:
        path = FILES[body['account']]
        data, sha = get_file(path, data=True)
        trade = next((trade for key, trade in journal_trades(data) if key == body.get('trade_id')), None)
        if trade is None:
            return jsonify({'error': 'Trade has changed. Refresh the list and try again.'}), 404
        journal = journal_update(body, trade)
        if trade.get('journal') != journal:
            trade['journal'] = journal
            _, branch = repository_and_branch(data=True)
            content = base64.b64encode((json.dumps(data, indent=2, ensure_ascii=False) + '\n').encode()).decode()
            result = requests.put(repo_url(path, data=True), headers=gh_headers(), timeout=25,
                                  json={'message': 'Update private trade journal', 'content': content,
                                        'sha': sha, 'branch': branch})
            if result.status_code in (409, 422):
                return jsonify({'error': 'Account changed. Refresh the list before retrying.'}), 409
            result.raise_for_status()
        response = jsonify(journal)
        response.headers['Cache-Control'] = 'no-store'
        return response
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400
    except (requests.RequestException, RuntimeError):
        app.logger.exception('Trade journal save failed')
        return jsonify({'error': 'Could not confirm the note was saved. Refresh before retrying.'}), 502


@app.get('/api/private/trades')
def private_trade_history():
    """Authenticated trade details and journal for recorded and imported trades."""
    err=require_auth()
    if err:return err
    try:
        from trade_manager import FILES
        from trade_journal import journal_trades
        from realized_pl import trade_gains
        offset = max(0, request.args.get('offset', 0, type=int))
        events=[]
        for account,path in FILES.items():
            data,_=get_file(path,data=True)
            gains = {id(t): (gain, currency) for t, gain, currency in trade_gains(account, data)}
            for trade_id, t in journal_trades(data):
                realized, realized_currency = gains.get(id(t), (None, None))
                journal = t.get('journal', {})
                events.append({
                    'trade_id':trade_id,
                    'note':journal.get('note', ''),
                    'published':journal.get('published') is True,
                    'activity_public':t['action'] in ('BUY', 'SELL'),
                    'event_id':t.get('event_id'),
                    'account':account,
                    'action':t.get('action'),
                    'date':t.get('date') or t.get('trade_date'),
                    'ticker':t.get('ticker'),
                    'quantity':t.get('quantity'),
                    'price':t.get('price_usd') if account=='us' else t.get('execution_price_per_share'),
                    'currency':'USD' if account=='us' else t.get('price_currency'),
                    'fee':t.get('fee_in_quote_currency'),
                    'fee_original':t.get('fee_original'),
                    'fee_currency':t.get('fee_currency'),
                    'fee_exchange_rate':t.get('fee_exchange_rate'),
                    'broker_reference':t.get('broker_reference'),
                    'realized':realized,
                    'realized_currency':realized_currency,
                    'split_ratio':t.get('split_ratio'),
                    'correctable':'request' in t,
                })
        events.sort(key=lambda e:(e['date'] or '',e['event_id'] or ''),reverse=True)
        response=jsonify({'transactions':events[offset:offset + 30],'count':len(events)})
        response.headers['Cache-Control']='no-store'
        return response
    except Exception:
        app.logger.exception('Private trade history query failed')
        return jsonify({'error':'Could not read private transactions'}),502


@app.post('/api/private/trades')
def private_trade_add():
    err=require_auth()
    if err:return err
    if not request.is_json:return jsonify({'error':'Expected JSON request'}),400
    body=request.get_json(silent=True)
    try:
        from trade_manager import FILES, canonical_request, correct_trade, prior_request, record_trade
        import uuid
        if not isinstance(body,dict) or body.get('account') not in ('us', 'dk'):
            return jsonify({'error':'Select an account'}),400
        path=FILES[body['account']]
        source,sha=get_file(path,data=True)
        # Idempotent retry after a saved commit but a lost HTTP response.
        client_id=body.get('client_trade_id')
        if client_id is None:
            return jsonify({'error':'Transaction request ID is required'}),400
        if client_id is not None:
            try: client_id=str(uuid.UUID(str(client_id)))
            except (TypeError,ValueError,AttributeError):
                return jsonify({'error':'Invalid transaction request ID'}),400
            existing = prior_request(source, client_id)
            if existing:
                if existing.get('request') is not None and existing['request'] != canonical_request(body):
                    return jsonify({'error':'Transaction request ID was already used with different details'}),409
                return jsonify({'ok':True,'already_recorded':True,'event_id':client_id,
                                'message':'This trade was already recorded. No duplicate created.',
                                'recalculation_requested':False})
        data,event=(correct_trade if body.get('corrects') else record_trade)(source,body)
        _,branch=repository_and_branch(data=True)
        encoded=base64.b64encode((json.dumps(data,indent=2,ensure_ascii=False)+'\n').encode()).decode()
        response=requests.put(repo_url(path,data=True),headers=gh_headers(),timeout=25,
                              json={'message':f"Record {event['action']} {event['ticker']} ({body['account']})",
                                    'content':encoded,'sha':sha,'branch':branch})
        if response.status_code in (409,422):
            return jsonify({'error':'Account changed while saving. Refresh and retry; do not double-submit.'}),409
        response.raise_for_status()
        # The trade has ALREADY been saved. Failure to schedule calculations must
        # not tell the user the trade failed (or tempt them to submit twice).
        dispatched=False
        try:
            dispatch=requests.post(
                api_repo_url('actions/workflows/daily_portfolio_performance.yml/dispatches',data=True),
                headers=gh_headers(),json={'ref':branch},timeout=15)
            dispatched=dispatch.status_code==204
            if not dispatched:
                app.logger.warning('Trade saved but recalculation dispatch returned %s',dispatch.status_code)
        except requests.RequestException:
            app.logger.exception('Trade saved; performance dispatch failed')
        result=jsonify({
            'ok':True,'event_id':event['event_id'],
            'recalculation_requested':dispatched,
            'message':('Trade saved privately. Performance recalculation requested.' if dispatched
                       else 'Trade saved privately. Automatic recalculation could not start; the scheduled workflow will still run.')
        })
        result.headers['Cache-Control']='no-store'
        return result
    except ValueError as exc:
        return jsonify({'error':str(exc)}),400
    except requests.Timeout:
        return jsonify({'error':'GitHub timed out. Check recent trades before retrying; use the same request ID.'}),504
    except Exception:
        app.logger.exception('Private trade save failed')
        return jsonify({'error':'Could not confirm the trade save. Check recent trades before retrying.'}),502



@app.get('/api/private/system-health')
def private_system_health_get():
    error = require_auth()
    if error:
        return error
    from system_health import dashboard

    def runs(workflow, data):
        _, branch = repository_and_branch(data=data)
        response = requests.get(api_repo_url(f'actions/workflows/{workflow}/runs', data=data),
                                headers=gh_headers(), timeout=8,
                                params={'branch': branch, 'per_page': 50})
        response.raise_for_status()
        items = response.json()['workflow_runs']
        if not any(item.get('conclusion') == 'success' for item in items):
            response = requests.get(api_repo_url(f'actions/workflows/{workflow}/runs', data=data),
                                    headers=gh_headers(), timeout=8,
                                    params={'branch': branch, 'per_page': 1, 'status': 'success'})
            response.raise_for_status()
            items.extend(response.json()['workflow_runs'])
        return items

    response = jsonify(dashboard(runs, get_file))
    response.headers['Cache-Control'] = 'private, no-store'
    return response


def _economic_dashboard_snapshot():
    from datetime import datetime, timedelta, timezone
    from public_cache import cached
    from sentiment_data import ECONOMIC_SNAPSHOT_PATH

    def load():
        try:
            snapshot, _ = get_file(ECONOMIC_SNAPSHOT_PATH, data=True)
            generated = datetime.fromisoformat(snapshot['generated_at'])
            age = datetime.now(timezone.utc) - generated
            if (snapshot.get('schema') == 1 and snapshot.get('reports')
                    and timedelta(0) <= age <= timedelta(hours=8)):
                return snapshot
        except (requests.RequestException, ValueError, KeyError, TypeError, RuntimeError, OSError):
            pass
        return None

    cfg = config()
    return cached(('economic-dashboard', cfg['data_repo'], cfg['data_branch'], cfg['token']), load)


@app.get("/api/public/economic-calendar")
def economic_calendar_get():
    import time
    from datetime import datetime, timezone
    from economic_calendar import calendar
    snapshot = _economic_dashboard_snapshot()
    if snapshot and snapshot.get('calendar', {}).get('events'):
        current = datetime.now(timezone.utc)
        prepared = snapshot['calendar']
        fields = {'name', 'reference', 'estimate', 'release', 'previous', 'actual', 'forecast',
                  'schedule_source', 'reading_source'}
        events = [{**{key: value for key, value in event.items() if key in fields},
                   'upcoming': current < datetime.fromisoformat(event['release'])}
                  for event in prepared['events']]
        result = {'events': events, 'schedule_warnings': prepared['schedule_warnings'],
                  'schedule_fallbacks': prepared.get('schedule_fallbacks', []),
                  'readings_configured': prepared['readings_configured']}
    else:
        result = calendar(int(time.time() // 900))
    response = jsonify(result)
    response.headers['Cache-Control'] = 'public, max-age=300'
    return response


@app.get("/api/public/sentiment")
def public_sentiment_get():
    """Read-only public market sentiment. No portfolio files, tokens or account values."""
    try:
        from sentiment_data import get_sentiment_dashboard
        response = jsonify(get_sentiment_dashboard(_economic_dashboard_snapshot()))
        response.headers["Cache-Control"] = "public, max-age=120"
        return response
    except Exception:
        app.logger.exception("Market sentiment temporarily unavailable")
        return jsonify({"error": "Market sentiment sources temporarily unavailable."}), 502


def _research_document():
    from research_library import PATH, initial
    try:
        return get_file(PATH, data=True)
    except requests.HTTPError as exc:
        if exc.response is not None and exc.response.status_code == 404:
            return initial(), 'new'
        raise


@app.get('/api/public/research')
def research_public_get():
    from research_library import public
    try:
        document, _ = _research_document()
        response = jsonify(public(document))
        response.headers['Cache-Control'] = 'public, max-age=30'
        return response
    except (requests.RequestException, ValueError, KeyError, TypeError, RuntimeError):
        return jsonify({'error': 'Research is temporarily unavailable.'}), 502


@app.get('/api/private/research')
def research_private_get():
    error = require_auth()
    if error:
        return error
    try:
        document, sha = _research_document()
        response = jsonify(document)
        response.set_etag(sha)
        response.headers['Cache-Control'] = 'private, no-store'
        return response
    except (requests.RequestException, ValueError, KeyError, TypeError, RuntimeError):
        return jsonify({'error': 'Could not load the research library.'}), 502


@app.put('/api/private/research')
def research_private_put():
    error = require_auth()
    if error:
        return error
    from research_library import PATH, validate
    revisions = request.if_match.as_set()
    sha = next(iter(revisions), '')
    if len(revisions) != 1 or not (sha == 'new' or (len(sha) == 40 and all(c in '0123456789abcdef' for c in sha))):
        return jsonify({'error': 'Reload Research before saving.'}), 428
    try:
        document = validate(request.get_json(silent=True))
    except (ValueError, TypeError) as exc:
        return jsonify({'error': str(exc)}), 400
    try:
        _, branch = repository_and_branch(data=True)
        payload = {'message': 'Update research library', 'branch': branch,
                   'content': base64.b64encode((json.dumps(document, indent=2, ensure_ascii=False)+'\n').encode()).decode()}
        if sha != 'new':
            payload['sha'] = sha
        result = requests.put(repo_url(PATH, data=True), headers=gh_headers(), json=payload, timeout=20)
        if result.status_code in (409, 422):
            return jsonify({'error': 'Research changed elsewhere. Reload Research before retrying.'}), 409
        result.raise_for_status()
        response = jsonify(document)
        response.set_etag(result.json()['content']['sha'])
        response.headers['Cache-Control'] = 'private, no-store'
        return response
    except (requests.RequestException, ValueError, KeyError, TypeError, RuntimeError):
        return jsonify({'error': 'Could not confirm the save. Reload Research before retrying.'}), 502


@app.after_request
def invalidate_public_reads(response):
    if request.method in ('POST', 'PUT', 'PATCH', 'DELETE') and response.status_code < 300:
        from public_cache import clear
        clear()
    return response


import valuation
valuation.register(app, sys.modules[__name__])


if __name__ == "__main__":
    # Local development only. Use Gunicorn for deployment.
    app.run(
        host="127.0.0.1",
        port=int(os.getenv("PORT", "8000")),
        debug=False,
    )
