"""The two calls to the Firecrawl API, against the fake. Without changedetection.io."""
import pytest
from contract import check_out_of_credits_answer, check_scrape_answer

from changedetectionio_firecrawl_fetcher import client, config

SCRIPTS = {'xpath_js': 'async (o) => "x"', 'instock_js': 'async () => "y"', 'xpath_selectors': 'div,span'}


def test_request_asks_for_a_fresh_page_with_screenshot_and_scripts(firecrawl_env):
    body = client.build_scrape_request('https://example.test/p', timeout_seconds=45, request_headers={'Cookie': 'a=b'},
                                       include_filters=['.price'], **SCRIPTS)
    assert body['url'] == 'https://example.test/p'
    assert body['maxAge'] == 0
    assert body['formats'] == ['rawHtml', {'type': 'screenshot', 'fullPage': True}]
    assert body['timeout'] == 45000
    assert body['headers'] == {'Cookie': 'a=b'}
    kinds = [a['type'] for a in body['actions']]
    assert kinds == ['wait', 'executeJavascript', 'executeJavascript', 'executeJavascript']
    assert body['actions'][0]['milliseconds'] == 2000
    # The scraper reads this page variable, it must be set before it runs
    assert body['actions'][1]['script'].startswith('var include_filters=[".price"]')
    assert '"visualselector_xpath_selectors": "div,span"' in body['actions'][2]['script']
    assert 'location' not in body and 'proxy' not in body


def test_request_follows_the_environment(firecrawl_env):
    firecrawl_env.setenv('FIRECRAWL_COUNTRY', 'de')
    firecrawl_env.setenv('FIRECRAWL_PROXY', 'enhanced')
    firecrawl_env.setenv('FIRECRAWL_WAIT_MS', '500')
    body = client.build_scrape_request('https://example.test/', extra_wait_ms=1000)
    assert body['location'] == {'country': 'DE'}
    assert body['proxy'] == 'enhanced'
    assert body['actions'] == [{'type': 'wait', 'milliseconds': 1500}]


def test_the_wait_is_never_more_than_a_gateway_takes(monkeypatch):
    """A long "wait before extracting" in changedetection.io (30 seconds, 50) was sent as it was: the gateway answered
    HTTP 400 "The request waits 32000 ms in total, the most here is 15000 ms" and the check failed. It is cut."""
    monkeypatch.setenv('FIRECRAWL_WAIT_MS', '2000')
    for extra in (30_000, 50_000, 12_500):
        body = client.build_scrape_request('https://example.test/', extra_wait_ms=extra)
        assert body['actions'][0] == {'type': 'wait', 'milliseconds': 14_500}
    assert client.build_scrape_request('https://example.test/', extra_wait_ms=12_499)['actions'][0]['milliseconds'] == 14_499
    monkeypatch.setenv('FIRECRAWL_WAIT_MS', '60000')
    assert client.build_scrape_request('https://example.test/')['actions'][0]['milliseconds'] == 14_500
    # Firecrawl's own limit
    assert client.build_scrape_request('https://example.test/', timeout_seconds=9999)['timeout'] == 300000


def test_scrape_reads_page_screenshot_elements_and_cost(firecrawl_env, fake):
    data = client.scrape(client.build_scrape_request('https://example.test/p', **SCRIPTS))
    check_scrape_answer(data)
    page = client.read_scrape(data)
    assert page['status_code'] == 200
    assert 'A product' in page['html']
    assert page['content_type'] == 'text/html'
    assert '"size_pos"' in page['xpath_data']
    assert page['instock_data'] == 'Possibly in stock'
    assert page['credits_used'] == 1
    assert client.download_screenshot(page['screenshot_url']).startswith(b'\x89PNG')
    assert fake.requests[0]['headers']['Authorization'] == f'Bearer {fake.key}'


def test_a_blocked_site_is_free_and_keeps_its_status(firecrawl_env, fake):
    fake.target_status, fake.credits_used = 403, 0
    page = client.read_scrape(client.scrape(client.build_scrape_request('https://example.test/')))
    assert page['status_code'] == 403
    assert page['credits_used'] == 0
    assert page['xpath_data'] is None and page['instock_data'] is None


def test_out_of_credits_says_so_and_where_to_get_more(firecrawl_env, fake):
    """Firecrawl's own 402 for a team with nothing left, and what a gateway may add to it"""
    fake.out_of_credits, fake.manage_url = True, 'https://billing.example.test/more'
    with pytest.raises(client.FirecrawlOutOfChecks) as e:
        client.scrape(client.build_scrape_request('https://example.test/'))
    assert e.value.status_code == 402
    assert e.value.manage_url == 'https://billing.example.test/more'
    assert e.value.resets_at == '2027-01-01T00:00:00.000Z'
    # Short: it is on the watch after every check. Firecrawl's long sentence with its pricing link is left out
    assert str(e.value) == 'Out of Firecrawl credits, more on 2027-01-01'

    fake.resets_at = None
    with pytest.raises(client.FirecrawlOutOfChecks) as e:
        client.scrape(client.build_scrape_request('https://example.test/'))
    assert str(e.value) == 'Out of Firecrawl credits' and e.value.resets_at is None


def test_another_402_says_why_itself(firecrawl_env, fake):
    """A 402 that is not the team's balance (the spend limit of one key), or one from before the answer had a code"""
    fake.fail_with = (402, 'This API key has reached its spend limit')
    with pytest.raises(client.FirecrawlOutOfChecks) as e:
        client.scrape(client.build_scrape_request('https://example.test/'))
    assert str(e.value) == 'Out of Firecrawl credits - This API key has reached its spend limit'


def test_the_fake_runs_out_the_way_firecrawl_does(fake):
    import requests

    fake.out_of_credits = True
    answer = requests.post(fake.url + '/v2/scrape', json={'url': 'https://example.test/'}, headers={'Authorization': f'Bearer {fake.key}'}, timeout=10)
    assert answer.status_code == 402
    check_out_of_credits_answer(answer.json())


@pytest.mark.parametrize('status, said', [(401, 'did not accept the API key'), (429, 'busy or rate limited'), (500, 'answered HTTP 500')])
def test_errors_are_explained(firecrawl_env, fake, status, said):
    fake.fail_with = (status, 'Something upstream')
    with pytest.raises(client.FirecrawlError) as e:
        client.scrape(client.build_scrape_request('https://example.test/'))
    assert said in str(e.value)
    assert not isinstance(e.value, client.FirecrawlOutOfChecks)


def test_the_key_never_shows_in_an_error(firecrawl_env, fake):
    fake.fail_with = (500, f'Bad token {fake.key} in request')
    with pytest.raises(client.FirecrawlError) as e:
        client.scrape(client.build_scrape_request('https://example.test/'))
    assert fake.key not in str(e.value)
    assert '[key]' in str(e.value)

    firecrawl_env.setenv('FIRECRAWL_API_URL', 'http://127.0.0.1:1')
    with pytest.raises(client.FirecrawlError) as e:
        client.scrape(client.build_scrape_request('https://example.test/'))
    assert 'could not be reached' in str(e.value) and fake.key not in str(e.value)


def test_no_key_no_call(firecrawl_env, fake):
    firecrawl_env.delenv('FIRECRAWL_API_KEY')
    assert not config.is_configured()
    with pytest.raises(client.FirecrawlError, match='FIRECRAWL_API_KEY'):
        client.scrape(client.build_scrape_request('https://example.test/'))
    assert fake.requests == []


def test_credit_usage(firecrawl_env, fake):
    assert client.credit_usage() == {'remaining': 640, 'plan': 1000, 'period_start': '2027-01-01T00:00:00Z',
                                     'period_end': '2027-01-31T23:59:59Z', 'manage_url': None}


def test_the_hosts_file(tmp_path):
    from changedetectionio_firecrawl_fetcher import hosts
    path = str(tmp_path)
    assert hosts.matching('https://www.amazon.de/dp/1', path) is None, 'no file, nothing happens'
    (tmp_path / hosts.FILE_NAME).write_text('# tough ones\n*.Amazon.*   # all of them\n\nwww.costco.com\nhttps://shop.example.org/some/page\n*.tickets.test\n')
    assert hosts.patterns(path) == ['*.amazon.*', 'www.costco.com', 'shop.example.org', '*.tickets.test']
    assert hosts.matching('https://www.amazon.de/dp/1', path) == '*.amazon.*'
    assert hosts.matching('https://WWW.COSTCO.COM:443/p/1', path) == 'www.costco.com'
    assert hosts.matching('https://costco.com/p/1', path) is None
    assert hosts.matching('https://tickets.test/', path) == '*.tickets.test', 'the domain itself too'
    assert hosts.matching('https://notamazon.de.evil.test/', path) is None
    assert hosts.matching('not an address', path) is None
    # Changed: read again
    import os
    (tmp_path / hosts.FILE_NAME).write_text('other.test\n')
    os.utime(tmp_path / hosts.FILE_NAME, ns=(1, 1))
    assert hosts.patterns(path) == ['other.test']
    os.remove(tmp_path / hosts.FILE_NAME)
    assert hosts.patterns(path) == []


def test_keys_are_masked(firecrawl_env):
    firecrawl_env.setenv('FIRECRAWL_API_KEY', 'fc-0123456789abcdef')
    assert config.masked_key() == 'fc-01••••ef'
    # A gateway key: the name is not secret, the signature is
    firecrawl_env.delenv('FIRECRAWL_API_KEY')
    firecrawl_env.setenv('BILLING_KEY', 'blue-otter.0f3a9c')
    assert config.api_key() == 'blue-otter.0f3a9c'
    assert config.masked_key() == 'blue-otter.••••'
    assert config.fallback_status_codes() == set()
    firecrawl_env.setenv('FIRECRAWL_FALLBACK_STATUS_CODES', '403, 429')
    assert config.fallback_status_codes() == {403, 429}


def variant(amount=None, currency='USD', in_stock=None):
    v = {'id': 'x'}
    if amount is not None:
        v['price'] = {'amount': amount, 'currency': currency, 'formatted': f'${amount}'}
    if in_stock is not None:
        v['availability'] = {'inStock': in_stock}
    return v


def test_product_data_is_only_asked_for_when_wanted(firecrawl_env):
    assert 'product' not in client.build_scrape_request('https://shop.example/p')['formats']
    assert 'product' in client.build_scrape_request('https://shop.example/p', product=True)['formats']


@pytest.mark.parametrize('product, expected', [
    # As Firecrawl gave it for a product page with one offer
    ({'title': 'Poster Box', 'variants': [variant(40.99, 'USD', True)]}, {'price': 40.99, 'currency': 'USD', 'availability': 'instock'}),
    ({'variants': [variant(179.99, 'usd', False)]}, {'price': 179.99, 'currency': 'USD', 'availability': 'outofstock'}),
    # Sizes at one price, one of them can be bought
    ({'variants': [variant(20, 'EUR', False), variant(20, 'EUR', True)]}, {'price': 20.0, 'currency': 'EUR', 'availability': 'instock'}),
    # Sizes at different prices: there is no one price to give, the stock is still known
    ({'variants': [variant(20, 'EUR', True), variant(25, 'EUR', True)]}, {'price': None, 'currency': None, 'availability': 'instock'}),
    # Free is a price
    ({'variants': [variant(0, 'USD')]}, {'price': 0.0, 'currency': 'USD', 'availability': None}),
    # Nothing that can be used
    ({'variants': [{'id': 'x'}]}, None), ({'variants': []}, None), ({'title': 'x'}, None), (None, None), ({'variants': 'no'}, None),
    ({'variants': [{'price': {'amount': '12'}}, {'price': {'amount': True}}, {'price': {'amount': -1}}, 'junk']}, None),
])
def test_price_and_stock_from_product_data(product, expected):
    assert client.price_of(product) == expected


def test_scrape_keeps_the_product_data(firecrawl_env, fake):
    fake.product = {'title': 'A product', 'variants': [variant(12, 'USD', True)]}
    page = client.read_scrape(client.scrape(client.build_scrape_request('https://shop.example/p', product=True)))
    assert client.price_of(page['product']) == {'price': 12.0, 'currency': 'USD', 'availability': 'instock'}
    assert client.read_scrape(client.scrape(client.build_scrape_request('https://shop.example/p')))['product'] is None



def test_fallback_status_codes_are_only_ever_numbers(monkeypatch):
    """The setting ends up on a page and in logs: nothing but HTTP status codes comes out of it."""
    from changedetectionio_firecrawl_fetcher import config
    for text, codes in (
            ('403,429', {403, 429}), (' 403 ;429|503 ', {403, 429, 503}), ('', set()), ('off', set()),
            ('403<script>alert(1)</script>', {403}), ('"><img src=x onerror=alert(1)>', set()),
            ('4033, 40, 999, 0403', set()), ('\u00b2\u00b3\u2075', set()), ('\u0664\u0660\u0663', set()), ('403\n429', {403, 429})):
        monkeypatch.setenv('FIRECRAWL_FALLBACK_STATUS_CODES', text)
        got = config.fallback_status_codes()
        assert got == codes, text
        assert all(type(code) is int for code in got)
