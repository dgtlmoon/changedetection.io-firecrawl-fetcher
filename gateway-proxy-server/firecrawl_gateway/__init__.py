"""Share one Firecrawl key between several installs, without giving the key to any of them.

Each install gets a billing key (see keys.py) and a monthly allowance of checks. It talks to this gateway exactly
as it would talk to Firecrawl, the gateway checks who is asking and what they have left, puts the real key on the
request and passes it on. Two calls of Firecrawl's API are answered, everything else is a 404:

    POST /v2/scrape               one page, counted against the client's allowance
    GET  /v2/team/credit-usage    the client's own allowance, not the whole account's

and an admin API for whoever looks after the clients (Authorization: Bearer <GATEWAY_ADMIN_SECRET>):

    PUT    /admin/clients/<name>   {"monthly_checks": 3000, "manage_url": "https://...", "disabled": false}   make or set
    GET    /admin/clients/<name>
    POST   /admin/clients/<name>/grants   {"amount": 500, "reference": "payment id", "comment": "..."}   a top-up, once
    DELETE /admin/clients/<name>/grants/<id>   {"comment": "refunded"}   take a grant back
    GET    /admin/clients/<name>/grants   what can still be spent, grant by grant
    DELETE /admin/clients/<name>
    GET    /admin/clients
    GET    /admin/stats

and a dashboard at / for a browser (any user name, the admin secret as the password).

Settings, all environment variables:

    FIRECRAWL_GATEWAY_DATABASE_URL      needed, e.g. mysql+pymysql://user:password@mysql_firecrawl/firecrawl_gateway
    FIRECRAWL_API_KEY                   needed, the real key
    GATEWAY_SIGNING_SECRET              needed, billing keys are signed with it
    GATEWAY_ADMIN_SECRET                needed, for /admin
    FIRECRAWL_API_URL                   default https://api.firecrawl.dev
    GATEWAY_FREE_CHECKS_MONTH           checks that every client is given each month without paying, on top of its
                                        own. Given at its first request of the month, gone when the month is. Also
                                        for a key that was signed by us but never added: it is served from its
                                        first call. Default 0: off, and a key that was never added is refused
    GATEWAY_PAID_CHECKS_LAST_MONTHS     how many months a client's monthly checks and top-ups can be spent in.
                                        Default 2: what is not used rolls over to the next month, then it is gone.
                                        1: no rolling over
    GATEWAY_FREE_MANAGE_URL             where a client that was never added gets more checks, optional
    GATEWAY_MAX_CONCURRENT              scrapes at the same time, all clients together. Default 20
    GATEWAY_MAX_CONCURRENT_PER_CLIENT   default 2
    GATEWAY_MAX_TIMEOUT_MS              longest scrape a client may ask for. Default 120000
    GATEWAY_MAX_WAIT_MS                 most waiting inside a page a client may ask for. Default 15000
    GATEWAY_LOG_LEVEL                   what is written to the log: INFO (a line for each request and what was done),
                                        WARNING (only what went wrong). Default INFO
"""
import hashlib
import hmac
import logging
import math
import os
import threading
import time
import uuid
from datetime import timedelta

from flask import Flask, Response, g, jsonify, redirect, render_template, request, url_for

from . import policy
from .store import Store, add_months, month_of, period_of, utcnow

logger = logging.getLogger('firecrawl_gateway')

NEEDED = ('FIRECRAWL_GATEWAY_DATABASE_URL', 'FIRECRAWL_API_KEY', 'GATEWAY_SIGNING_SECRET', 'GATEWAY_ADMIN_SECRET')
DEFAULTS = {
    'GATEWAY_FREE_CHECKS_MONTH': '0',
    'GATEWAY_FREE_MANAGE_URL': '',
    'GATEWAY_PAID_CHECKS_LAST_MONTHS': '2',
    'FIRECRAWL_API_URL': 'https://api.firecrawl.dev',
    'GATEWAY_MAX_CONCURRENT': '20',
    'GATEWAY_MAX_CONCURRENT_PER_CLIENT': '2',
    'GATEWAY_MAX_TIMEOUT_MS': '120000',
    'GATEWAY_MAX_WAIT_MS': '15000',
    # How long a request waits for a free place before it is told to come back later
    'GATEWAY_QUEUE_SECONDS': '20',
    'GATEWAY_LOG_LEVEL': 'INFO',
}


# More than this in one grant or one month is a mistake, and would not fit the column
MOST_CHECKS = 100_000_000


def _grant(g):
    return g and {'id': g['id'], 'amount': g['amount'], 'left': g.get('left'), 'source': g['source'], 'reference': g['reference'],
                  'period': g['period'], 'expires_at': g['expires_at'] and _iso(g['expires_at']), 'comment': g['comment'],
                  'created_at': _iso(g['created_at'])}


def _iso(moment):
    return moment.strftime('%Y-%m-%dT%H:%M:%SZ')


# The same address fetched again within this long is written to the repeat fetch log: what a cache would have saved
REPEAT_WITHIN_SECONDS = 300

def create_app(settings=None):
    """settings: a dict used instead of the environment (tests)."""
    # Here and not at the top: "python -m firecrawl_gateway.keys" imports this package first, and Python warns when
    # the module it is about to run was already imported by then
    from . import keys
    source = dict(os.environ) if settings is None else dict(settings)
    missing = [name for name in NEEDED if not source.get(name)]
    if missing:
        raise RuntimeError(f"Missing settings: {', '.join(missing)}")
    conf = {name: source.get(name) or default for name, default in DEFAULTS.items()}
    conf.update({name: source[name] for name in NEEDED})

    upstream = conf['FIRECRAWL_API_URL'].rstrip('/')
    real_key = conf['FIRECRAWL_API_KEY']
    max_concurrent = int(conf['GATEWAY_MAX_CONCURRENT'])
    max_per_client = int(conf['GATEWAY_MAX_CONCURRENT_PER_CLIENT'])
    max_timeout_ms = int(conf['GATEWAY_MAX_TIMEOUT_MS'])
    max_wait_ms = int(conf['GATEWAY_MAX_WAIT_MS'])
    queue_seconds = float(conf['GATEWAY_QUEUE_SECONDS'])
    free_checks = max(0, int(conf['GATEWAY_FREE_CHECKS_MONTH']))
    free_manage_url = conf['GATEWAY_FREE_MANAGE_URL'] or None
    paid_months = max(1, int(conf['GATEWAY_PAID_CHECKS_LAST_MONTHS']))

    app = Flask(__name__)
    store = Store(conf['FIRECRAWL_GATEWAY_DATABASE_URL'])
    app.store = store

    # Nothing gave this logger somewhere to write: Python then only shows warnings, and not one line of what the
    # gateway does was in `docker logs`. To stderr, as gunicorn's own lines
    level = getattr(logging, str(conf['GATEWAY_LOG_LEVEL']).strip().upper(), None)
    logger.setLevel(level if isinstance(level, int) else logging.INFO)
    if not logger.handlers:
        to_stderr = logging.StreamHandler()
        to_stderr.setFormatter(logging.Formatter('[%(asctime)s] [%(levelname)s] %(message)s', '%Y-%m-%d %H:%M:%S %z'))
        logger.addHandler(to_stderr)

    @app.before_request
    def _started():
        g.started = time.monotonic()

    def one_line(text, most=500):
        """What a client sent, as it may be written to the log: a line break in it would be a line of the log that the
        gateway never wrote."""
        return ''.join(c if c.isprintable() else '?' for c in str(text))[:most]

    def asked_from():
        """The address the request came from: the first of X-Forwarded-For when a proxy is in front, as in the example
        docker-compose.yml. Only for the log, nothing is decided by it."""
        forwarded = (request.headers.get('X-Forwarded-For') or '').split(',')[0].strip()
        return one_line(forwarded or request.remote_addr or '-', 64)

    def for_the_log(url):
        """The address of a page as it is written to the log: without a user and password in it, and not endless."""
        from urllib.parse import urlsplit, urlunsplit
        try:
            parts = urlsplit(str(url))
            if parts.username or parts.password:
                parts = parts._replace(netloc=parts.netloc.rsplit('@', 1)[-1])
            url = urlunsplit(parts)
        except ValueError:
            pass
        return one_line(scrub(str(url)))

    @app.after_request
    def _log_the_answer(response):
        """What was answered, to whom and how long it took: for a scrape the second line, after the one that says what
        was asked. Never the key. Not the health check, that is every 30 seconds."""
        if request.path != '/healthz':
            said = g.get('refused')
            more = ''
            if g.get('credits') is not None:
                more = f", site answered {g.get('target_status')}, {g.get('credits')} credits"
            logger.info('%s %s -> HTTP %s for %s from %s%s, %s ms%s', request.method, request.path, response.status_code,
                        g.get('client') or 'nobody', asked_from(), more, int((time.monotonic() - g.get('started', time.monotonic())) * 1000),
                        f': {one_line(scrub(said))}' if said else '')
        return response

    places = threading.BoundedSemaphore(max_concurrent)
    lock = threading.Lock()
    # client name -> scrapes of that client that are with Firecrawl right now
    in_flight = {}
    # address -> (when it was last fetched and paid for, for whom). In memory: one process, and a few minutes of it
    recently_fetched = {}

    def seen_before(url, name):
        """Call with the lock held, after a fetch was paid for. {'seconds', 'same_client'} when this address was
        fetched within the last REPEAT_WITHIN_SECONDS, else None."""
        if not url:
            return None
        now = time.monotonic()
        if len(recently_fetched) > 20000:
            for old in [u for u, (at, _) in recently_fetched.items() if now - at > REPEAT_WITHIN_SECONDS]:
                del recently_fetched[old]
        before = recently_fetched.get(url)
        recently_fetched[url] = (now, name)
        if before and now - before[0] <= REPEAT_WITHIN_SECONDS:
            return {'seconds': now - before[0], 'same_client': before[1] == name}
        return None

    def refuse(status, message, **more):
        g.refused = message
        return jsonify({'success': False, 'error': message, **more}), status

    def refuse_out_of_credits(client, left, now):
        """The 402 that Firecrawl itself gives when a team has nothing left (code, requested_credits, remaining_credits,
        resets_at and its sentence), so a client written for Firecrawl reads ours the same. `manage_url` is ours."""
        left = max(0, int(left))
        # More comes by itself only when this client is given checks every month
        resets_at = None
        if free_checks or client['monthly_checks']:
            resets_at = month_of(now)[1].strftime('%Y-%m-%dT%H:%M:%S.000Z')
        answer = {
            'success': False, 'code': 'insufficient_credits', 'requested_credits': 1, 'remaining_credits': left,
            'error': f'Insufficient credits to perform this request: it can use up to 1 credits and this key has {left} left'
                     + (f', with more given at {resets_at}' if resets_at else '') + '.',
        }
        if resets_at:
            answer['resets_at'] = resets_at
        if client['manage_url']:
            answer['manage_url'] = client['manage_url']
        g.refused = answer.get('error')
        return jsonify(answer), 402

    def bearer():
        value = request.headers.get('Authorization', '')
        return value[7:].strip() if value[:7].lower() == 'bearer ' else ''

    def the_client():
        """(client row, None) for a request with a good billing key of a known client, otherwise (None, the answer to send)"""
        name = keys.read_billing_key(bearer(), conf['GATEWAY_SIGNING_SECRET'])
        if not name:
            return None, refuse(401, 'Unauthorized: the key was not accepted')
        g.client = name
        client = store.get_client(name)
        if client and client['disabled']:
            return None, refuse(403, 'This key was turned off')
        if not client:
            if not free_checks:
                # A key that was signed by us, for a client that was removed or never added
                return None, refuse(403, 'This key has no account here')
            # Signed by us and there are free checks: served without anybody adding it first
            client = {'name': name, 'monthly_checks': 0, 'manage_url': free_manage_url, 'disabled': False}
        return client, None

    def ensure(client, now):
        """The grants that this client has without anybody giving them, made when they are first needed"""
        if not client['disabled']:
            store.ensure_grants(client['name'], now, free_checks=free_checks, monthly_checks=client['monthly_checks'],
                                since=client.get('plan_since'), paid_months=paid_months)

    def is_admin():
        return hmac.compare_digest(bearer().encode(), conf['GATEWAY_ADMIN_SECRET'].encode())

    def scrub(text):
        return str(text).replace(real_key, '[key]')

    def describe(client, now=None):
        now = now or utcnow()
        start, end = month_of(now)
        ensure(client, now)
        balance = store.balance(client['name'], now)
        used = store.used_by_client(start, end).get(client['name'], {}).get('credits', 0)
        return {
            'name': client['name'],
            'monthly_checks': client['monthly_checks'],
            'free_checks': free_checks,
            'manage_url': client['manage_url'],
            'disabled': bool(client['disabled']),
            'used_this_month': used,
            # Open grants: this month's, and what rolled over
            'given': balance['given'],
            'remaining': balance['left'],
            'period_start': _iso(start),
            'period_end': _iso(end),
        }

    @app.post('/v2/scrape')
    def scrape():
        import requests

        client, answer = the_client()
        if answer:
            return answer
        name = client['name']
        asked = request.get_json(silent=True)
        # The first line of a scrape in the log: who asks, from where, and for which page
        logger.info('scrape asked by %s from %s: %s', name, asked_from(), for_the_log(asked.get('url')) if isinstance(asked, dict) else '-')
        try:
            body = policy.clean_scrape_body(request.get_json(silent=True), max_timeout_ms, max_wait_ms)
        except policy.Refused as e:
            return refuse(400, str(e))

        now = utcnow()
        with lock:
            mine = in_flight.get(name, 0)
            ensure(client, now)
            # What is with Firecrawl right now will be paid for too
            left = store.balance(name, now)['left']
            if left - mine <= 0:
                return refuse_out_of_credits(client, left - mine, now)
            if mine >= max_per_client:
                answer = refuse(429, f'Already fetching {mine} pages for this key, try again shortly')
                answer[0].headers['Retry-After'] = '5'
                return answer
            in_flight[name] = mine + 1

        def problem(kind, duration_ms, **more):
            store.log_fetch_error(name, kind, url=body.get('url'), duration_ms=duration_ms, **more)

        got_place = False
        try:
            got_place = places.acquire(timeout=queue_seconds)
            if not got_place:
                answer = refuse(429, 'Busy, try again shortly')
                answer[0].headers['Retry-After'] = '10'
                return answer
            started = time.monotonic()
            try:
                response = requests.post(f'{upstream}/v2/scrape', json=body, timeout=body['timeout'] / 1000 + 45,
                                         headers={'Authorization': f'Bearer {real_key}', 'Content-Type': 'application/json'})
            except requests.RequestException as e:
                logger.error('Firecrawl not reached for %s: %s', name, type(e).__name__)
                # Sent and then nothing came back: Firecrawl may have fetched and charged. Never connected: it did not
                sent = not isinstance(e, (requests.ConnectTimeout, requests.ConnectionError)) or isinstance(e, requests.ReadTimeout)
                problem('timeout' if isinstance(e, requests.Timeout) else 'unreachable', int((time.monotonic() - started) * 1000),
                        maybe_charged=sent, message=type(e).__name__)
                return refuse(502, 'Firecrawl could not be reached')
            duration_ms = int((time.monotonic() - started) * 1000)

            try:
                answer_json = response.json()
            except ValueError:
                answer_json = None
            if response.status_code in (401, 402, 403):
                # Our own key or our own credits, not the client's: never tell a client it has run out because we have
                logger.error('Firecrawl refused the gateway with HTTP %s: %s', response.status_code, scrub(response.text[:300]))
                problem('gateway_refused', duration_ms, upstream_status=response.status_code, message=scrub(response.text[:300]))
                return refuse(502, 'The gateway cannot use Firecrawl right now')
            if not isinstance(answer_json, dict):
                logger.error('Firecrawl answered HTTP %s without JSON for %s', response.status_code, name)
                # A page may have been fetched: an answer that cannot be read is no proof that nothing was charged
                problem('not_json', duration_ms, upstream_status=response.status_code, maybe_charged=response.ok, message=scrub(response.text[:300]))
                return refuse(502, 'Firecrawl did not answer with JSON')

            if response.ok and answer_json.get('success') and isinstance(answer_json.get('data'), dict):
                page = answer_json['data'].get('metadata') or {}
                credits = page.get('creditsUsed')
                # Whatever Firecrawl says it charged, rounded up. Never below 0: that would give checks
                credits = max(0, math.ceil(credits)) if isinstance(credits, (int, float)) and not isinstance(credits, bool) and credits == credits else 1
                target_status = page.get('statusCode') if isinstance(page.get('statusCode'), int) else None
                with lock:
                    # Asked before midnight of the last day, answered after: the new month's checks are there to take from
                    ensure(client, utcnow())
                    store.spend(name, credits, now=utcnow(), target_status=target_status, duration_ms=duration_ms)
                    again = seen_before(body.get('url'), name)
                if again:
                    store.log_repeat_fetch(name, body.get('url'), again['seconds'], credits, again['same_client'])
                # For the line that says what was answered
                g.credits, g.target_status = credits, target_status
            else:
                if isinstance(answer_json.get('error'), str):
                    answer_json['error'] = scrub(answer_json['error'])
                problem('upstream_error', duration_ms, upstream_status=response.status_code, message=answer_json.get('error') or scrub(response.text[:300]))
            return jsonify(answer_json), response.status_code
        finally:
            if got_place:
                places.release()
            with lock:
                left = in_flight.get(name, 1) - 1
                if left > 0:
                    in_flight[name] = left
                else:
                    in_flight.pop(name, None)

    @app.get('/v2/team/credit-usage')
    def credit_usage():
        client, answer = the_client()
        if answer:
            return answer
        now = utcnow()
        start, end = month_of(now)
        ensure(client, now)
        balance = store.balance(client['name'], now)
        return jsonify({'success': True, 'data': {
            'remainingCredits': balance['left'],
            'planCredits': balance['given'],
            'billingPeriodStart': _iso(start),
            'billingPeriodEnd': _iso(end),
            'manage_url': client['manage_url'],
        }})

    @app.route('/admin/clients/<name>', methods=['GET', 'PUT', 'DELETE'])
    def admin_client(name):
        if not is_admin():
            return refuse(401, 'Unauthorized')
        if not keys.valid_name(name):
            return refuse(400, 'A name is letters, digits, dots, dashes and underscores, at most 190 of them')
        if request.method == 'PUT':
            body = request.get_json(silent=True)
            checks = body.get('monthly_checks') if isinstance(body, dict) else None
            if not isinstance(checks, int) or isinstance(checks, bool) or not 0 <= checks <= MOST_CHECKS:
                return refuse(400, f'"monthly_checks" must be a whole number from 0 to {MOST_CHECKS}')
            manage_url = body.get('manage_url')
            if manage_url is not None and (not isinstance(manage_url, str) or not manage_url.startswith(('http://', 'https://')) or len(manage_url) > 1024):
                return refuse(400, '"manage_url" must be an http or https address')
            disabled = body.get('disabled', False)
            if not isinstance(disabled, bool):
                return refuse(400, '"disabled" must be true or false')
            with lock:
                client = store.put_client(name, checks, manage_url, disabled)
                store.raise_plan_of_month(name, utcnow(), checks, paid_months)
            logger.info('client %s set to %s checks a month%s', name, checks, ', turned off' if disabled else '')
            return jsonify({'success': True, 'client': describe(client)})
        if request.method == 'DELETE':
            if not store.delete_client(name):
                return refuse(404, 'No such client')
            logger.info('client %s deleted', name)
            return jsonify({'success': True})
        client = store.get_client(name)
        if not client:
            return refuse(404, 'No such client')
        return jsonify({'success': True, 'client': describe(client)})

    @app.route('/admin/clients/<name>/grants', methods=['GET', 'POST'])
    def admin_grants(name):
        """POST {"amount": 500, "reference": "the payment's id", "comment": "...", "months": 2, "source": "topup"}

        Gives checks once: the same reference again answers "granted": false and gives nothing, so it is safe to
        send again. "months": how many months they can be spent in, counted from this one (left out: as the
        monthly checks, 0: they never run out). GET lists the grants that can still be spent from."""
        if not is_admin():
            return refuse(401, 'Unauthorized')
        if not keys.valid_name(name):
            return refuse(400, 'A name is letters, digits, dots, dashes and underscores, at most 190 of them')
        now = utcnow()
        if request.method == 'POST':
            body = request.get_json(silent=True)
            body = body if isinstance(body, dict) else {}
            amount, reference, months = body.get('amount'), body.get('reference'), body.get('months', paid_months)
            source, comment = body.get('source', 'topup'), body.get('comment')
            if not store.get_client(name):
                # A wrong name would give checks to nobody, and say that it worked
                return refuse(404, 'No such client')
            if not isinstance(amount, int) or isinstance(amount, bool) or not 1 <= amount <= MOST_CHECKS:
                return refuse(400, f'"amount" must be a whole number from 1 to {MOST_CHECKS}')
            if not isinstance(reference, str) or not 1 <= len(reference) <= 190 or reference.startswith(('free:', 'plan:')):
                return refuse(400, '"reference" is needed: a text that is only used once for this client, such as the id of the payment')
            if not isinstance(months, int) or isinstance(months, bool) or not 0 <= months <= 120:
                return refuse(400, '"months" must be a whole number from 0 to 120')
            if source not in ('topup', 'adjustment'):
                return refuse(400, '"source" is "topup" or "adjustment"')
            if comment is not None and not isinstance(comment, str):
                return refuse(400, '"comment" must be text')
            this_month, _ = month_of(now)
            expires_at = add_months(this_month, months) if months else None
            granted = store.grant(name, amount, source, reference, period_of(now), expires_at, comment)
            if granted:
                logger.info('client %s was given %s checks (%s)', name, amount, source)
            return jsonify({'success': True, 'granted': granted, 'grant': _grant(store.get_grant(name, reference))})
        return jsonify({'success': True, 'grants': [_grant(g) for g in store.open_grants(name, now)],
                        'cancelled': [{'grant_id': c['grant_id'], 'at': _iso(c['at']), 'credits': c['credits'], 'comment': c['comment'],
                                       'reference': c['reference'], 'source': c['source'], 'amount': c['amount']} for c in store.cancelled_grants(name)],
                        **store.balance(name, now)})

    @app.delete('/admin/clients/<name>/grants/<int:grant_id>')
    def admin_cancel_grant(name, grant_id):
        """Take a grant back, for a refund or a chargeback: {"comment": "..."} is optional. What is left of it can
        no longer be spent, what was spent from it stays spent. 404 when it is not this client's, was already
        cancelled or has run out: sending it again changes nothing."""
        if not is_admin():
            return refuse(401, 'Unauthorized')
        if not keys.valid_name(name):
            return refuse(400, 'A name is letters, digits, dots, dashes and underscores, at most 190 of them')
        body = request.get_json(silent=True)
        comment = body.get('comment') if isinstance(body, dict) else None
        if comment is not None and not isinstance(comment, str):
            return refuse(400, '"comment" must be text')
        with lock:
            done = store.cancel_grant(name, grant_id, utcnow(), comment)
        if not done:
            return refuse(404, 'No such grant that can still be spent from')
        logger.info('grant %s of client %s was cancelled, %s checks taken back', grant_id, name, done['credits'])
        return jsonify({'success': True, 'credits_taken_back': done['credits'], **store.balance(name, utcnow())})

    @app.get('/admin/clients')
    def admin_clients():
        if not is_admin():
            return refuse(401, 'Unauthorized')
        now = utcnow()
        start, end = month_of(now)
        used = store.used_by_client(start, end)
        known = store.list_clients()
        for c in known:
            ensure(c, now)
        balances = store.balances(now)
        return jsonify({'success': True, 'clients': [{
            'name': c['name'], 'monthly_checks': c['monthly_checks'], 'free_checks': free_checks, 'manage_url': c['manage_url'],
            'disabled': bool(c['disabled']), 'used_this_month': used.get(c['name'], {}).get('credits', 0),
            'given': balances.get(c['name'], {}).get('given', 0), 'remaining': balances.get(c['name'], {}).get('left', 0),
        } for c in known]})

    @app.get('/admin/repeat-fetches')
    def admin_repeat_fetches():
        """The addresses fetched and paid for again within REPEAT_WITHIN_SECONDS, over the last 30 days"""
        if not is_admin():
            return refuse(401, 'Unauthorized')
        now = utcnow()
        report = store.repeat_fetches(now - timedelta(days=30), now + timedelta(seconds=1), limit=100)
        for u in report['urls']:
            u['last'] = u['last'].isoformat()
        return jsonify({'within_seconds': REPEAT_WITHIN_SECONDS, 'days': 30, **report})

    @app.get('/admin/fetch-errors')
    def admin_fetch_errors():
        """?limit=50&client=name&maybe_charged=1: the fetches that did not end with a page, the newest first"""
        if not is_admin():
            return refuse(401, 'Unauthorized')
        limit = request.args.get('limit', '50')
        limit = min(1000, max(1, int(limit))) if limit.isdigit() else 50
        maybe = request.args.get('maybe_charged')
        rows = store.fetch_errors(limit, request.args.get('client') or None, None if maybe is None else maybe in ('1', 'true'))
        return jsonify({'success': True, 'fetch_errors': [{**r, 'at': _iso(r['at'])} for r in rows]})

    @app.get('/admin/stats')
    def admin_stats():
        if not is_admin():
            return refuse(401, 'Unauthorized')
        start, end = month_of(utcnow())
        used = store.used_by_client(start, end)
        with lock:
            fetching = dict(in_flight)
        return jsonify({
            'success': True,
            'period_start': _iso(start),
            'period_end': _iso(end),
            # Compare this with what Firecrawl says the account used
            'credits_this_month': sum(u['credits'] for u in used.values()),
            'scrapes_this_month': sum(u['scrapes'] for u in used.values()),
            'by_client': used,
            # Fetches that did not end with a page. "maybe_charged": sent to Firecrawl and no answer came, so Firecrawl
            # may have charged for a page that no client was charged for
            'fetch_errors_this_month': store.fetch_error_counts(start, end),
            'fetching_now': fetching,
            'max_concurrent': max_concurrent,
        })

    def dashboard_login():
        """None when the dashboard's password was given, otherwise the answer that asks for it"""
        password = request.authorization.password if request.authorization and request.authorization.password else ''
        if not hmac.compare_digest(password.encode(), conf['GATEWAY_ADMIN_SECRET'].encode()):
            return Response('The admin secret is the password, any user name.', 401, {'WWW-Authenticate': 'Basic realm="Firecrawl gateway"'})
        return None

    # The browser sends the dashboard's password by itself, also for a form on somebody else's page. This is in our
    # form and nowhere else, another site cannot read it
    form_token = hmac.new(conf['GATEWAY_ADMIN_SECRET'].encode(), b'dashboard-form', hashlib.sha256).hexdigest()

    @app.post('/grant')
    def dashboard_grant():
        """The dashboard's "Give checks" form. Gives them to any name, a client that is not there yet is made
        (with no monthly checks). Sending the same form again gives nothing more."""
        answer = dashboard_login()
        if answer:
            return answer
        form = request.form
        if not hmac.compare_digest(form.get('token', '').encode(), form_token.encode()):
            return Response('This form is too old, open the dashboard again.', 400)

        def back(kind, text):
            return redirect(url_for('dashboard', **{kind: text}), 303)

        name, reference, comment = form.get('name', '').strip(), form.get('reference', ''), form.get('comment', '').strip()
        try:
            amount, months = int(form.get('amount', '')), int(form.get('months', paid_months))
        except ValueError:
            return back('error', 'How many checks: a whole number')
        if not keys.valid_name(name):
            return back('error', 'A name is letters, digits, dots, dashes and underscores')
        if not 1 <= amount <= MOST_CHECKS or not 0 <= months <= 120:
            return back('error', f'From 1 to {MOST_CHECKS:,} checks, for 0 to 120 months')
        if not reference.startswith('dashboard:') or len(reference) > 60:
            return back('error', 'This form is too old, open the dashboard again')
        now = utcnow()
        with lock:
            if not store.get_client(name):
                store.put_client(name, 0)
                logger.info('client %s made from the dashboard', name)
        this_month, _ = month_of(now)
        if not store.grant(name, amount, 'adjustment', reference, period_of(now), add_months(this_month, months) if months else None,
                           comment or 'given on the dashboard'):
            return back('done', f'{name} already has these, nothing more was given')
        logger.info('client %s was given %s checks on the dashboard', name, amount)
        return back('done', f'{name} was given {amount:,} checks')

    @app.get('/client/<name>')
    def dashboard_client(name):
        """One client's grants, each with a button that takes it back."""
        answer = dashboard_login()
        if answer:
            return answer
        if not keys.valid_name(name) or not store.client_id(name, make=False):
            return Response('No such client.', 404)
        now = utcnow()
        client = store.get_client(name)
        if client:
            ensure(client, now)
        return render_template('client.html', name=name, client=client, grants=store.open_grants(name, now), balance=store.balance(name, now),
                               cancelled=store.cancelled_grants(name), form_token=form_token, number=lambda n: f'{n:,}',
                               done=request.args.get('done', '')[:200], error=request.args.get('error', '')[:200])

    @app.post('/client/<name>/cancel-grant')
    def dashboard_cancel_grant(name):
        answer = dashboard_login()
        if answer:
            return answer
        if not hmac.compare_digest(request.form.get('token', '').encode(), form_token.encode()):
            return Response('This form is too old, open the dashboard again.', 400)
        grant_id = request.form.get('grant_id', '')
        with lock:
            done = store.cancel_grant(name, int(grant_id), utcnow(), request.form.get('comment', '').strip() or 'cancelled on the dashboard') \
                if keys.valid_name(name) and grant_id.isdigit() else None
        if not done:
            return redirect(url_for('dashboard_client', name=name, error='That grant was already cancelled or has run out'), 303)
        logger.info('grant %s of client %s was cancelled on the dashboard, %s checks taken back', grant_id, name, done['credits'])
        return redirect(url_for('dashboard_client', name=name, done=f"Cancelled, {done['credits']:,} checks were taken back"), 303)

    @app.get('/')
    def dashboard():
        answer = dashboard_login()
        if answer:
            return answer
        now = utcnow()
        start, end = month_of(now)
        used = store.used_by_client(start, end)
        with lock:
            fetching = dict(in_flight)
        rows = []
        known = {c['name']: c for c in store.list_clients()}
        for c in known.values():
            ensure(c, now)
        balances = store.balances(now)
        # With free checks there are clients that nobody added: they are the names that were given or used some
        for name in sorted(set(known) | set(used) | set(balances)):
            c = known.get(name) or {'name': name, 'monthly_checks': 0, 'disabled': False}
            mine = used.get(name, {'credits': 0, 'scrapes': 0})
            may, left = balances.get(name, {}).get('given', 0), balances.get(name, {}).get('left', 0)
            share = min(100, round((may - left) / may * 100)) if may else (100 if mine['credits'] else 0)
            rows.append({'name': name, 'allowance': may, 'used': mine['credits'], 'scrapes': mine['scrapes'],
                         'left': left, 'share': share, 'fetching': fetching.get(name, 0),
                         'disabled': bool(c['disabled']), 'free_only': name not in known,
                         'state': 'out' if share >= 100 and may else 'low' if share >= 90 else 'ok'})
        rows.sort(key=lambda r: (-r['used'], r['name']))
        first_day = (now - timedelta(days=29)).replace(hour=0, minute=0, second=0, microsecond=0)
        per_day = store.used_per_day(first_day, now + timedelta(days=1))
        days = [{'label': (first_day + timedelta(days=i)).strftime('%-d %b'),
                 'credits': per_day.get((first_day + timedelta(days=i)).strftime('%Y-%m-%d'), 0)} for i in range(30)]
        peak = max(d['credits'] for d in days) or 1
        for d in days:
            d['height'] = round(d['credits'] / peak * 100)
        return render_template(
            'dashboard.html', rows=rows, days=days, month=now.strftime('%B %Y'), days_left=(end - now).days + 1,
            credits=sum(u['credits'] for u in used.values()), scrapes=sum(u['scrapes'] for u in used.values()),
            allowance=sum(r['allowance'] for r in rows), active=sum(1 for r in rows if r['used']),
            fetching_now=sum(fetching.values()), max_concurrent=max_concurrent, upstream=upstream.split('://', 1)[-1],
            problems=store.fetch_errors(15), problem_counts=store.fetch_error_counts(start, end),
            repeats=store.repeat_fetches(now - timedelta(days=30), now + timedelta(seconds=1)), repeat_minutes=REPEAT_WITHIN_SECONDS // 60,
            credits_30_days=sum(d['credits'] for d in days),
            free_checks=free_checks,
            form_token=form_token, form_reference=f'dashboard:{uuid.uuid4().hex}', paid_months=paid_months,
            done=request.args.get('done', '')[:200], error=request.args.get('error', '')[:200],
            number=lambda n: f'{n:,}')

    @app.get('/healthz')
    def healthz():
        try:
            store.ping()
        except Exception:
            return refuse(503, 'The database does not answer')
        return jsonify({'success': True})

    @app.errorhandler(404)
    def not_found(_e):
        return refuse(404, 'Not found')

    @app.errorhandler(405)
    def not_allowed(_e):
        return refuse(405, 'Method not allowed')

    return app
