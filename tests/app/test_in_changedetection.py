"""The plugin in a running changedetection.io, with the fake as its Firecrawl. Run with changedetection.io's own fixtures:

    pytest -p changedetectionio.tests.conftest tests/app
"""
import json
import os
import zlib

import pytest
from changedetectionio.tests.util import delete_all_watches, wait_for_all_checks
from flask import url_for

from changedetectionio_firecrawl_fetcher import plugin, usage

FETCHER = 'html_firecrawl'


def has_hook(name):
    """Does this changedetection.io call the hook? The name alone is also there when only a plugin has it"""
    from changedetectionio.pluggy_interface import plugin_manager
    return getattr(getattr(plugin_manager.hook, name, None), 'spec', None) is not None


@pytest.fixture
def firecrawl(client, live_server, firecrawl_env, fake, datastore_path):
    """A changedetection.io whose Firecrawl is the fake."""
    # changedetection.io hands its datastore to plugins when it starts, the test app is made another way
    plugin.datastore = client.application.config['DATASTORE']
    log = os.path.join(datastore_path, usage.LOG_NAME)
    if os.path.exists(log):
        os.unlink(log)
    yield fake
    delete_all_watches(client)


def add_watch(client, backend=FETCHER):
    client.post(url_for('ui.ui_views.form_quick_watch_add'), data={'url': url_for('test_endpoint', _external=True), 'tags': '', 'paused': 'y'},
                follow_redirects=True)
    # A new watch is checked straight away, with the default fetch method: let that finish first
    wait_for_all_checks(client)
    datastore = client.application.config['DATASTORE']
    uuid = next(reversed(datastore.data['watching']))
    watch = datastore.data['watching'][uuid]
    watch['fetch_backend'] = backend
    watch['paused'] = False
    watch['last_error'] = False
    return watch


def check(client, watch):
    client.post(url_for('ui.form_watch_checknow', uuid=watch['uuid']), follow_redirects=True)
    wait_for_all_checks(client)


def test_without_a_key_the_overview_says_what_to_set(client, live_server, firecrawl_env):
    firecrawl_env.delenv('FIRECRAWL_API_KEY')
    html = client.get(url_for('firecrawl_fetcher.overview')).get_data(as_text=True)
    assert 'id="fc-setup"' in html
    assert '<code>FIRECRAWL_API_KEY</code><span class="fc-tag">needed</span>' in html
    assert 'FIRECRAWL_FALLBACK_STATUS_CODES' in html
    # And the sidebar says so on every page
    sidebar = client.get(url_for('watchlist.index')).get_data(as_text=True)
    assert 'title="Firecrawl - not set up yet"' in sidebar and '<span class="action-badge">set up</span>' in sidebar


def test_fetch_method_is_offered_with_its_abilities(client, live_server):
    from changedetectionio import content_fetchers
    from changedetectionio.content_fetchers.base import FetcherCapabilities
    assert FETCHER in dict(content_fetchers.available_fetchers())
    abilities = FetcherCapabilities.from_fetcher(getattr(content_fetchers, FETCHER))
    assert abilities.supports_screenshots and abilities.supports_xpath_element_data and not abilities.supports_browser_steps


def test_a_check_through_firecrawl(client, firecrawl):
    watch = add_watch(client)
    check(client, watch)

    assert not watch.get('last_error'), watch.get('last_error')
    assert 'A product' in watch.get_history_snapshot(timestamp=list(watch.history)[-1])
    # The screenshot and the Visual Selector's map of elements are kept like those of the built-in browsers
    assert open(os.path.join(watch.data_dir, 'last-screenshot.png'), 'rb').read().startswith(b'\x89PNG')
    elements = json.loads(zlib.decompress(open(os.path.join(watch.data_dir, 'elements.deflate'), 'rb').read()))
    assert elements['size_pos'][0]['xpath'] == '/html/body/h1'

    sent = firecrawl.requests[0]['json']
    assert sent['url'] == watch['url'] and sent['maxAge'] == 0
    assert [a['type'] for a in sent['actions']] == ['wait', 'executeJavascript', 'executeJavascript', 'executeJavascript']
    assert 'async (options) =>' in sent['actions'][2]['script'], "changedetection.io's own element scraper is what runs"

    # One check, paid for once, on this watch
    assert [(e['w'], e['c'], e['s']) for e in usage.entries(client.application.config['DATASTORE'].datastore_path)] == [(watch['uuid'], 1, 200)]
    html = client.get(url_for('firecrawl_fetcher.overview')).get_data(as_text=True)
    assert 'id="fc-remaining">640<' in html and 'of 1,000' in html
    assert 'id="fc-checks-30">1<' in html
    assert url_for('ui.ui_edit.edit_page', uuid=watch['uuid']) in html.split('id="fc-per-watch"')[1]
    assert firecrawl.key not in html


def test_the_sites_own_error_is_the_watchs_error(client, firecrawl):
    firecrawl.target_status, firecrawl.credits_used = 403, 0
    watch = add_watch(client)
    check(client, watch)
    assert '403' in watch.get('last_error')
    assert usage.summary(client.application.config['DATASTORE'].datastore_path)['credits'] == 0, 'a blocked page costs nothing'


def test_out_of_checks(client, firecrawl):
    firecrawl.fail_with, firecrawl.manage_url = (402, 'Payment required'), 'https://billing.example.test/more'
    watch = add_watch(client)
    check(client, watch)
    assert 'No Firecrawl checks left' in watch.get('last_error')
    assert firecrawl.key not in watch.get('last_error')

    sidebar = client.get(url_for('watchlist.index')).get_data(as_text=True)
    assert 'title="Firecrawl - no checks left"' in sidebar and '<span class="action-badge">0 left</span>' in sidebar
    # The red dot is part of the icon, so it also shows when the sidebar is closed
    assert plugin.sidebar_svg('out').count('<circle') == 1 and '<circle' not in plugin.sidebar_svg('ok')


def test_running_low_warns_in_the_sidebar(client, firecrawl):
    firecrawl.remaining = 42
    usage.refresh()
    sidebar = client.get(url_for('watchlist.index')).get_data(as_text=True)
    assert 'title="Firecrawl - only 42 checks left"' in sidebar and '<span class="action-badge">42 left</span>' in sidebar


def test_a_blocked_watch_is_switched_to_firecrawl(client, firecrawl):
    watch = add_watch(client, backend='html_requests')
    watch['last_error'] = '403 (Access denied) received'
    enable_url = url_for('firecrawl_fetcher.enable', uuid=watch['uuid'])

    if has_hook('watch_list_error_actions'):
        row = client.get(url_for('watchlist.index')).get_data(as_text=True)
        assert f'<a class="watch-error-action" href="{enable_url}"' in row and '>Enable Firecrawl</a>, or <a href=' in row
        assert 'src="/static/plugin/firecrawl-flame.svg"' in row

    page = client.get(enable_url).get_data(as_text=True)
    assert 'id="fc-enable"' in page and 'of the 640 that are left' in page
    assert watch['fetch_backend'] == 'html_requests', 'looking changes nothing'

    answer = client.post(enable_url, follow_redirects=True)
    assert answer.status_code == 200 and b'Firecrawl is now the fetch method of this watch' in answer.data
    assert watch['fetch_backend'] == FETCHER
    wait_for_all_checks(client)
    assert firecrawl.requests and not watch.get('last_error'), 'it was checked again straight away, through Firecrawl'

    # Nothing more to offer once it is on Firecrawl
    assert plugin.watch_list_error_actions(watch, client.application.config['DATASTORE'], '403 (Access denied) received') is None
    assert client.get(url_for('firecrawl_fetcher.enable', uuid='no-such-watch')).status_code == 404


def test_nothing_to_enable_with_when_out_of_checks(client, firecrawl):
    firecrawl.manage_url = None
    usage.note_out_of_checks('https://billing.example.test/more')
    watch = add_watch(client, backend='html_requests')
    enable_url = url_for('firecrawl_fetcher.enable', uuid=watch['uuid'])
    # A fresh answer from the API wins over what was remembered
    firecrawl.remaining = 0
    page = client.get(enable_url + '?refresh=1').get_data(as_text=True)
    assert 'id="fc-enable"' not in page and 'no checks left' in page
    assert client.post(enable_url).status_code == 400
    assert watch['fetch_backend'] == 'html_requests'


def test_fallback_is_off_until_asked_for(client, firecrawl, firecrawl_env):
    from changedetectionio.content_fetchers.exceptions import Non200ErrorCodeReceived
    datastore = client.application.config['DATASTORE']
    watch = add_watch(client, backend='html_requests')
    blocked = Non200ErrorCodeReceived(status_code=403, url=watch['url'])
    ask = lambda failed, tried=('html_requests',): plugin.select_fetch_backend(watch, datastore, 'html_requests', failed, list(tried))  # noqa: E731

    assert ask(blocked) is None, 'off by default'
    firecrawl_env.setenv('FIRECRAWL_FALLBACK_STATUS_CODES', '403,429')
    assert ask(blocked) == {'backend': FETCHER, 'priority': 10}
    assert ask(None) is None, 'only after a fetch failed'
    assert ask(Non200ErrorCodeReceived(status_code=500, url=watch['url'])) is None
    assert ask(blocked, tried=('html_requests', FETCHER)) is None
    usage.note_out_of_checks()
    assert ask(blocked) is None, 'nothing to pay with: the next fallback gets the attempt'
