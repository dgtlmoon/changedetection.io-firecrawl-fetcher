"""Against the real Firecrawl API: is what this project reads still there?

Runs when FIRECRAWL_LIVE_API_KEY is set (a free account that has no billing details, so a leaked key costs
nothing), in the nightly workflow and on master. A few credits each time. The same checks run against the fake on
every push (contract.py), so a failure here says where the fake, and the plugin, are out of date.

FIRECRAWL_LIVE_TEST_URL and FIRECRAWL_LIVE_TEST_MARKER choose the page and a text that must be in it.
"""
import os

import pytest
import requests
from contract import check_scrape_answer, check_usage_answer

from changedetectionio_firecrawl_fetcher import client

KEY = os.getenv('FIRECRAWL_LIVE_API_KEY')
URL = os.getenv('FIRECRAWL_LIVE_TEST_URL') or 'https://changedetection.io/'
MARKER = os.getenv('FIRECRAWL_LIVE_TEST_MARKER') or 'changedetection'

pytestmark = pytest.mark.skipif(not KEY, reason='FIRECRAWL_LIVE_API_KEY is not set')

# Small stand-ins with the shape of changedetection.io's scripts: the real ones are tested in tests/app
XPATH_JS = ("async (options) => JSON.stringify({size_pos: [...document.querySelectorAll('h1,h2,a')].slice(0, 5).map(e => "
            "({xpath: e.tagName, width: e.offsetWidth, height: e.offsetHeight, left: 0, top: 0})), browser_width: window.innerWidth})")
INSTOCK_JS = "async () => 'Possibly in stock'"


@pytest.fixture
def live(monkeypatch):
    for name in ('FIRECRAWL_API_URL', 'FIRECRAWL_COUNTRY', 'FIRECRAWL_PROXY', 'FIRECRAWL_WAIT_MS', 'BILLING_KEY'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv('FIRECRAWL_API_KEY', KEY)


def test_scrape_with_screenshot_and_scripts(live):
    body = client.build_scrape_request(URL, timeout_seconds=90, include_filters=None, xpath_js=XPATH_JS, instock_js=INSTOCK_JS, xpath_selectors='h1,h2,a')
    data = client.scrape(body)
    check_scrape_answer(data)

    page = client.read_scrape(data)
    assert page['status_code'] == 200
    assert MARKER.lower() in page['html'].lower()
    assert page['credits_used'] == 1, 'a page with screenshot and scripts is one credit'
    assert page['xpath_data'] and page['instock_data'] == 'Possibly in stock'
    screenshot = client.download_screenshot(page['screenshot_url'])
    assert screenshot and screenshot.startswith(b'\x89PNG'), 'the screenshot is a PNG, changedetection.io saves it as one'


def test_usage(live):
    answer = requests.get('https://api.firecrawl.dev' + client.USAGE_PATH, headers={'Authorization': f'Bearer {KEY}'}, timeout=30).json()
    check_usage_answer(answer)
    assert client.credit_usage()['remaining'] >= 0


def test_a_wrong_key_is_a_401(live, monkeypatch):
    monkeypatch.setenv('FIRECRAWL_API_KEY', 'fc-not-a-real-key')
    with pytest.raises(client.FirecrawlError) as e:
        client.scrape(client.build_scrape_request(URL))
    assert e.value.status_code == 401
