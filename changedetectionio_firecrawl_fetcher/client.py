"""Talking to the Firecrawl API: the two calls this plugin makes, and reading their answers.

    POST {FIRECRAWL_API_URL}/v2/scrape              one page
    GET  {FIRECRAWL_API_URL}/v2/team/credit-usage   what is left

Nothing in here knows about changedetection.io, so it is tested on its own. A gateway that answers the same two
calls can stand in for Firecrawl (see gateway-proxy-server/ in this repository), it may add `manage_url` to its answers: where
somebody gets more checks.
"""
import json
import re

from . import config

SCRAPE_PATH = '/v2/scrape'
USAGE_PATH = '/v2/team/credit-usage'

# Firecrawl's own limit for one scrape, milliseconds
MAX_TIMEOUT_MS = 300_000
VIEWPORT = {'width': 1280, 'height': 1024}
# The most a page is left to settle, milliseconds: FIRECRAWL_WAIT_MS and the "wait before extracting" of
# changedetection.io together. A gateway refuses a request that waits longer than it allows (15000 unless it is set
# otherwise) with HTTP 400, and the check fails; a wait cut to just under that still gets the page.
MAX_WAIT_MS = 14_500


class FirecrawlError(Exception):
    """The API did not give us a page. The message is safe to show: it never has the key in it."""

    def __init__(self, message, status_code=None, manage_url=None, resets_at=None):
        super().__init__(message)
        self.status_code = status_code
        self.manage_url = manage_url
        # When more credits come, as the API gave it. Only with a 402 and only when the API knows
        self.resets_at = resets_at


class FirecrawlOutOfChecks(FirecrawlError):
    """Nothing left to spend (HTTP 402)."""


def scrub(text):
    """Take the API key out of a text that is going to a log or the screen."""
    text = str(text)
    key = config.api_key()
    return text.replace(key, '[key]') if key else text


def _headers():
    return {'Authorization': f'Bearer {config.api_key()}', 'Content-Type': 'application/json'}


def build_scrape_request(url, timeout_seconds=None, request_headers=None, include_filters=None, xpath_js=None, instock_js=None,
                         xpath_selectors='', max_height=16000, extra_wait_ms=0, product=False):
    """The JSON body for one page: HTML and a full page screenshot, and with the scripts of changedetection.io
    also the map of elements for the Visual Selector and its in stock text. All for one credit."""
    timeout_ms = int(min(max(timeout_seconds or 60, 30) * 1000, MAX_TIMEOUT_MS))
    body = {
        'url': url,
        # Never a copy from Firecrawl's cache, that would cost the same and could be two days old
        'maxAge': 0,
        'formats': ['rawHtml', {'type': 'screenshot', 'fullPage': True}],
        'viewport': dict(VIEWPORT),
        'timeout': timeout_ms,
        'actions': [{'type': 'wait', 'milliseconds': min(config.wait_ms() + int(extra_wait_ms or 0), MAX_WAIT_MS)}],
    }
    if product:
        # What Firecrawl itself reads of the product (price, currency, in stock), in the same credit
        body['formats'].append('product')
    if request_headers:
        body['headers'] = {str(k): str(v) for k, v in dict(request_headers).items()}
    if config.country():
        body['location'] = {'country': config.country()}
    if config.proxy():
        body['proxy'] = config.proxy()
    if xpath_js:
        # The scraper reads this page variable, the browser fetchers of changedetection.io set it the same way
        body['actions'].append({'type': 'executeJavascript', 'script': f"var include_filters={json.dumps(include_filters or '')}; 'ok'"})
        options = json.dumps({'visualselector_xpath_selectors': xpath_selectors, 'max_height': max_height})
        body['actions'].append({'type': 'executeJavascript', 'script': f'({xpath_js})({options})'})
    if instock_js:
        body['actions'].append({'type': 'executeJavascript', 'script': f'({instock_js})()'})
    return body


def _error_from(response):
    """A FirecrawlError for an answer that is not a page."""
    try:
        answer = response.json()
    except ValueError:
        answer = {}
    if not isinstance(answer, dict):
        answer = {}
    said = scrub(answer.get('error') or answer.get('message') or '').strip()
    manage_url = answer.get('manage_url') or None
    status = response.status_code
    if status == 402:
        # {"success": false, "code": "insufficient_credits", "requested_credits": 1, "remaining_credits": 0, "resets_at": "...",
        #  "error": "Insufficient credits to perform this request: ..."}. Our own short text for that one, it is what the
        # watch shows on every check until there are credits again. Any other 402 (a spend limit of the key) says why itself
        resets_at = answer.get('resets_at') if isinstance(answer.get('resets_at'), str) else None
        text = 'Out of Firecrawl credits'
        if resets_at and re.match(r'\d{4}-\d{2}-\d{2}', resets_at):
            text += f', more on {resets_at[:10]}'
        if said and answer.get('code') != 'insufficient_credits':
            text += f' - {said}'
        return FirecrawlOutOfChecks(text, status, manage_url, resets_at)
    if status in (401, 403):
        return FirecrawlError(f"Firecrawl did not accept the API key (HTTP {status}){' - ' + said if said else ''}", status, manage_url)
    if status == 429:
        return FirecrawlError(f"Firecrawl is busy or rate limited (HTTP 429){' - ' + said if said else ''}", status, manage_url)
    return FirecrawlError(f"Firecrawl answered HTTP {status}{' - ' + said if said else ''}", status, manage_url)


def scrape(body):
    """Send one scrape, return the 'data' of the answer. Blocking."""
    import requests

    if not config.is_configured():
        raise FirecrawlError('Firecrawl is not set up, the FIRECRAWL_API_KEY environment variable is missing')
    try:
        # Firecrawl gives up at body['timeout'], its own overhead comes on top
        response = requests.post(config.api_url() + SCRAPE_PATH, headers=_headers(), json=body, timeout=body.get('timeout', 60_000) / 1000 + 30)
    except requests.RequestException as e:
        raise FirecrawlError(f'Firecrawl could not be reached at {config.api_url()}: {scrub(type(e).__name__)}') from None
    if not response.ok:
        raise _error_from(response)
    try:
        answer = response.json()
    except ValueError:
        raise FirecrawlError('Firecrawl did not answer with JSON') from None
    if not isinstance(answer, dict) or not answer.get('success') or not isinstance(answer.get('data'), dict):
        said = scrub(answer.get('error') or '') if isinstance(answer, dict) else ''
        raise FirecrawlError(f"Firecrawl could not fetch the page{' - ' + said if said else ''}")
    return answer['data']


def read_scrape(data):
    """What we use of a scrape answer:
    {'status_code', 'html', 'content_type', 'screenshot_url', 'xpath_data', 'instock_data', 'credits_used', 'product'}"""
    metadata = data.get('metadata') or {}
    returns = [r.get('value') for r in ((data.get('actions') or {}).get('javascriptReturns') or []) if isinstance(r, dict)]

    xpath_data = None
    instock_data = None
    for position, value in enumerate(returns):
        if not isinstance(value, str):
            continue
        if xpath_data is None and value.startswith('{') and '"size_pos"' in value:
            try:
                json.loads(value)
                xpath_data = value
                # The in stock text is the script after it
                later = returns[position + 1:]
                if later and isinstance(later[-1], str):
                    instock_data = later[-1]
            except ValueError:
                pass

    credits = metadata.get('creditsUsed')
    return {
        'status_code': int(metadata.get('statusCode') or 200),
        'html': data.get('rawHtml') or data.get('html') or '',
        'content_type': metadata.get('contentType') or 'text/html',
        'screenshot_url': data.get('screenshot') or None,
        'xpath_data': xpath_data,
        'instock_data': instock_data,
        # Firecrawl says what it charged (nothing when the site answered 401, 403 or 429). Without it, a page costs one
        'credits_used': int(credits) if isinstance(credits, (int, float)) else 1,
        'product': data.get('product') if isinstance(data.get('product'), dict) else None,
    }


def price_of(product):
    """{'price', 'currency', 'availability'} from Firecrawl's product data, as changedetection.io's restock detection
    takes it from a plugin, or None when it says nothing that can be used.

    A product with variants at different prices has no one price: then only what all variants agree on is given."""
    variants = [v for v in ((product or {}).get('variants') or []) if isinstance(v, dict)]
    if not variants:
        return None
    prices = set()
    for variant in variants:
        price = variant.get('price') or {}
        if isinstance(price.get('amount'), (int, float)) and not isinstance(price.get('amount'), bool) and price['amount'] >= 0:
            prices.add((float(price['amount']), str(price.get('currency') or '').upper() or None))
    stock = {(v.get('availability') or {}).get('inStock') for v in variants}
    stock = {s for s in stock if isinstance(s, bool)}

    answer = {'price': None, 'currency': None, 'availability': None}
    if len(prices) == 1:
        answer['price'], answer['currency'] = next(iter(prices))
    if stock:
        # Any variant that can be bought: in stock
        answer['availability'] = 'instock' if True in stock else 'outofstock'
    return answer if answer['price'] is not None or answer['availability'] else None


def download_screenshot(url):
    """The screenshot is a link that stops working after a day, so it is fetched straight away. None when that fails."""
    import requests

    if not url or not str(url).startswith(('http://', 'https://')):
        return None
    try:
        response = requests.get(url, timeout=30)
        return response.content if response.ok and response.content else None
    except requests.RequestException:
        return None


def credit_usage(key=None):
    """What is left: {'remaining', 'plan', 'period_start', 'period_end', 'manage_url'}. Blocking.
    With a key: asked of Firecrawl itself with that key, to find out whether it is a good one before it is saved."""
    import requests

    if key:
        url, headers = config.DEFAULT_API_URL, {'Authorization': f'Bearer {key}', 'Content-Type': 'application/json'}
    elif not config.is_configured():
        raise FirecrawlError('Firecrawl is not set up, the FIRECRAWL_API_KEY environment variable is missing')
    else:
        url, headers = config.api_url(), _headers()
    try:
        response = requests.get(url + USAGE_PATH, headers=headers, timeout=10)
    except requests.RequestException as e:
        raise FirecrawlError(f'Firecrawl could not be reached at {url}: {scrub(type(e).__name__)}') from None
    if not response.ok:
        raise _error_from(response)
    try:
        answer = response.json()
        data = answer['data']
        return {
            'remaining': int(data['remainingCredits']),
            'plan': int(data['planCredits']) if data.get('planCredits') is not None else None,
            'period_start': data.get('billingPeriodStart'),
            'period_end': data.get('billingPeriodEnd'),
            'manage_url': data.get('manage_url') or answer.get('manage_url') or None,
        }
    except (ValueError, KeyError, TypeError):
        raise FirecrawlError('Firecrawl answered the usage question in a way this plugin does not understand') from None
