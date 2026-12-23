"""The plugin in a running changedetection.io, with the fake as its Firecrawl. Run with changedetection.io's own fixtures:

    pytest -p changedetectionio.tests.conftest tests/app
"""
import json
import os
import re
import zlib

import pytest
from changedetectionio.tests.util import delete_all_watches, wait_for_all_checks
from flask import request, url_for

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
    # Every link to Firecrawl is the project's referral link, and the page says so
    for page in (html, None):
        if page is None:
            firecrawl_env.delenv('FIRECRAWL_API_URL', raising=False)
            page = client.get(url_for('firecrawl_fetcher.overview')).get_data(as_text=True)
        assert 'href="https://firecrawl.link/leigh" target="_blank" rel="noopener">Get a Firecrawl key</a>' in page
        assert 'href="https://firecrawl.link/leigh" target="_blank" rel="noopener">firecrawl.dev</a>' in page
        assert 'The links to Firecrawl are referral links' in page and 'www.firecrawl.dev' not in page
        assert 'Get 10% off your first purchase with this link' in page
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
    # Checks per day: a column for each of the 30 days, with a tip that is the whole date and how many. No title, that
    # only shows after a wait
    from datetime import datetime, timezone
    today = datetime.now(timezone.utc)
    graph = html.split('class="fc-bars"')[1].split('class="fc-axis"')[0]
    assert graph.count('class="fc-day') == 30 and 'title=' not in graph
    assert f'data-tip="{today:%A}, {today.day} {today:%B} {today.year}: 1 check"' in graph
    assert f'{today:%B} {today.year}: 0 checks"' in graph or today.day == 1
    # From the band at the top to the watch list, only the watches that use Firecrawl
    watches_url = url_for('watchlist.index', browser=FETCHER)
    assert watches_url.endswith('?browser=html_firecrawl') and f'id="fc-watches" href="{watches_url}">View all Firecrawl <img' in html
    other = add_watch(client, backend='html_requests')
    listed = client.get(watches_url).get_data(as_text=True)
    assert f'id="{watch["uuid"]}"' in listed and f'id="{other["uuid"]}"' not in listed
    assert url_for('ui.ui_edit.edit_page', uuid=watch['uuid']) in html.split('id="fc-per-watch"')[1]
    assert firecrawl.key not in html
    # Connected: a dot that says so, not where to or with which key (the fake is not Firecrawl itself, so a gateway)
    chip = html.split('id="fc-connection"')[1].split('</span>\n')[0]
    assert 'title="Firecrawl GATEWAY connected"' in chip and 'is-ok' in chip
    assert firecrawl.url.split('//')[1] not in html and '••••' not in html
    # Set up through a gateway: no link to Firecrawl on the page, so nothing is said about referral links
    assert 'firecrawl.link' not in html and 'www.firecrawl.dev' not in html and 'referral links' not in html and '10% off' not in html


def test_the_sites_own_error_is_the_watchs_error(client, firecrawl):
    firecrawl.target_status, firecrawl.credits_used = 403, 0
    watch = add_watch(client)
    check(client, watch)
    assert '403' in watch.get('last_error')
    assert usage.summary(client.application.config['DATASTORE'].datastore_path)['credits'] == 0, 'a blocked page costs nothing'


def test_out_of_credits(client, firecrawl):
    """Nothing is switched when the credits are gone: the watch keeps being checked with Firecrawl and says why it has
    nothing new, until there are credits again."""
    watch = add_watch(client)
    check(client, watch)
    assert not watch.get('last_error') and watch.history_n == 1

    firecrawl.out_of_credits, firecrawl.manage_url = True, 'https://billing.example.test/more'
    asked = len(firecrawl.requests)
    check(client, watch)
    assert 'Out of Firecrawl credits, more on 2027-01-01' in watch.get('last_error')
    assert firecrawl.key not in watch.get('last_error')
    # Firecrawl's own long sentence with its pricing link is not what the watch shows
    assert 'firecrawl.dev/pricing' not in watch.get('last_error')

    # On the watch overview, where it is looked for first
    overview = client.get(url_for('watchlist.index')).get_data(as_text=True)
    assert 'Out of Firecrawl credits, more on 2027-01-01' in overview

    # Still Firecrawl on the next check, no other fetcher took over and no snapshot was made of something else
    check(client, watch)
    assert len(firecrawl.requests) == asked + 2, 'every check still asks Firecrawl'
    assert watch['fetch_backend'] == FETCHER and watch.history_n == 1
    assert 'Out of Firecrawl credits' in watch.get('last_error')

    # Credits again: the next check works and the error is gone
    firecrawl.out_of_credits, firecrawl.html = False, '<html><body><h1>Something new</h1></body></html>'
    check(client, watch)
    assert not watch.get('last_error') and watch.history_n == 2
    assert 'Out of Firecrawl credits' not in client.get(url_for('watchlist.index')).get_data(as_text=True)

    firecrawl.out_of_credits = True
    check(client, watch)

    sidebar = client.get(url_for('watchlist.index')).get_data(as_text=True)
    assert 'title="Firecrawl - no checks left"' in sidebar and '<span class="action-badge">0 left</span>' in sidebar
    # The red dot is part of the icon, so it also shows when the sidebar is closed
    assert plugin.sidebar_svg('out').count('<circle') == 1 and '<circle' not in plugin.sidebar_svg('ok')


def test_the_error_is_on_the_watch_also_when_firecrawl_came_from_the_system_default(client, firecrawl):
    """The watch itself says "system default": Firecrawl is only decided when the check runs."""
    datastore = client.application.config['DATASTORE']
    was = datastore.data['settings']['application'].get('fetch_backend')
    datastore.data['settings']['application']['fetch_backend'] = FETCHER
    try:
        watch = add_watch(client, backend='system')
        firecrawl.out_of_credits = True
        check(client, watch)
        assert 'Out of Firecrawl credits' in watch.get('last_error')
        firecrawl.out_of_credits = False
        firecrawl.fail_with = (500, 'Scrape failed')
        check(client, watch)
        assert 'Firecrawl' in watch.get('last_error') and 'Scrape failed' in watch.get('last_error')
        assert watch['fetch_backend'] == 'system', 'the watch was not changed'
        firecrawl.fail_with = None
        check(client, watch)
        assert not watch.get('last_error'), 'and it is gone again after a check that worked'
    finally:
        datastore.data['settings']['application']['fetch_backend'] = was


def test_running_low_warns_in_the_sidebar(client, firecrawl):
    firecrawl.remaining = 42
    usage.refresh()
    sidebar = client.get(url_for('watchlist.index')).get_data(as_text=True)
    assert 'title="Firecrawl - only 42 checks left"' in sidebar and '<span class="action-badge">42 left</span>' in sidebar


def test_under_300_checks_the_sidebar_icon_blinks_and_no_page_asks_firecrawl(client, firecrawl, datastore_path):
    watch = add_watch(client)
    sidebar = lambda: client.get(url_for('watchlist.index')).get_data(as_text=True)  # noqa: E731
    saved = lambda: json.load(open(os.path.join(datastore_path, 'firecrawl_fetcher-settings.json'))).get('running_out')  # noqa: E731
    asked = []
    firecrawl.app.before_request(lambda: asked.append(request.path))

    # Plenty: nothing on the icon
    firecrawl.remaining = 640
    check(client, watch)
    assert 'firecrawl-fetcher-warn' not in sidebar() and not usage.running_out()

    # A fetch through Firecrawl learns that 299 are left: the flag goes into the settings file and the icon blinks
    firecrawl.remaining = 299
    usage.reset_remote()
    check(client, watch)
    assert usage.remote()['data']['remaining'] == 299 and saved() is True
    page = sidebar()
    assert '<g class="firecrawl-fetcher-warn">' in page
    # The flame is grey under the red "!", its own orange again without it
    assert 'fill="#999"' in plugin.sidebar_svg('ok', warn=True) and '#FA5D19' not in plugin.sidebar_svg('ok', warn=True)
    assert 'fill="#FA5D19"' in plugin.sidebar_svg('ok') and '#999' not in plugin.sidebar_svg('ok')
    assert 'title="Firecrawl - only 299 checks left"' in page and '<span class="action-badge">299 left</span>' in page

    # Drawing the sidebar asks Firecrawl nothing, however often
    del asked[:]
    for _ in range(3):
        sidebar()
    assert asked == []

    # After a restart nothing was asked yet: the flag in the file still says so
    usage.reset_remote()
    plugin.settings.reset()
    page = sidebar()
    assert '<g class="firecrawl-fetcher-warn">' in page and 'title="Firecrawl - fewer than 300 checks left"' in page and asked == []

    # More checks were bought: the next fetch through Firecrawl takes the flag away again
    firecrawl.remaining = 5000
    check(client, watch)
    assert saved() is False and 'firecrawl-fetcher-warn' not in sidebar()

    # None left at all blinks too
    firecrawl.out_of_credits = True
    check(client, watch)
    page = sidebar()
    assert saved() is True and '<g class="firecrawl-fetcher-warn">' in page and 'title="Firecrawl - no checks left"' in page


def test_a_blocked_watch_offers_firecrawl_as_its_fetch_method(client, firecrawl):
    watch = add_watch(client, backend='html_requests')
    watch['last_error'] = '403 (Access denied) received'
    datastore = client.application.config['DATASTORE']
    offer = plugin.watch_list_error_actions(watch, datastore, watch['last_error'])
    assert offer['endpoint_args']['csrf_token']
    without_token = f"/firecrawl/enable/{watch['uuid']}"
    assert url_for(offer['endpoint'], **offer['endpoint_args']).startswith(without_token + '?csrf_token=')

    # The token of the session that the watch list is drawn for, as on every page
    row = client.get(url_for('watchlist.index')).get_data(as_text=True)
    token = re.search(r'const csrftoken="([^"]+)"', row).group(1)
    enable_url = f'{without_token}?csrf_token={token}'
    if has_hook('watch_list_error_actions'):
        assert f'<a class="watch-error-action" href="{enable_url}"' in row and '>Enable Firecrawl</a>, or <a href=' in row
        assert 'src="/static/plugin/firecrawl-flame.svg"' in row

    # Firecrawl is one of the fetch methods in the watch's settings, with its flame
    page = client.get(url_for('ui.ui_edit.edit_page', uuid=watch['uuid'])).get_data(as_text=True)
    choice = page[page.index(f'value="{FETCHER}"'):]
    choice = choice[:choice.index('</li>')]
    assert 'firecrawl-flame.svg' in choice and 'Firecrawl - for tough to fetch web-pages' in choice
    assert watch['fetch_backend'] == 'html_requests'

    # The link switches the watch, checks it again through Firecrawl, and says what is left
    assert client.get('/firecrawl/enable/no-such-watch').status_code == 404
    for forged in (without_token, without_token + '?csrf_token=made-up'):
        page = client.get(forged, follow_redirects=True).get_data(as_text=True)
        assert 'the watch was not changed' in page and watch['fetch_backend'] == 'html_requests', 'not without the token of this session'
    firecrawl.remaining = 1640
    usage.reset()
    usage.refresh()
    before = len(firecrawl.requests)
    page = client.get(enable_url, follow_redirects=True).get_data(as_text=True)
    assert 'Firecrawl is now the fetch method of this watch, it is being checked again. 1,640 Firecrawl fetch credits remaining.' in page
    assert watch['fetch_backend'] == FETCHER
    wait_for_all_checks(client)
    assert len(firecrawl.requests) > before and not watch.get('last_error')
    assert plugin.watch_list_error_actions(watch, datastore, '403 (Access denied) received') is None, 'nothing more to offer once it is on Firecrawl'


@pytest.mark.parametrize('error', [
    'Page.goto: net::ERR_HTTP2_PROTOCOL_ERROR at https://shop.example.test/item',
    'Browser did not finish navigating to https://shop.example.test/item within 45s and no main-frame response was seen.',
])
def test_a_browser_that_was_cut_off_is_offered_firecrawl_too(client, firecrawl, error):
    watch = add_watch(client, backend='html_requests')
    watch['last_error'] = error
    datastore = client.application.config['DATASTORE']
    assert plugin.watch_list_error_actions(watch, datastore, error)['endpoint_args']['uuid'] == watch['uuid']
    if has_hook('watch_list_error_actions'):
        row = client.get(url_for('watchlist.index')).get_data(as_text=True)
        assert f'href="/firecrawl/enable/{watch["uuid"]}?csrf_token=' in row and '>Enable Firecrawl</a>' in row
    assert plugin.watch_list_error_actions(watch, datastore, 'net::ERR_NAME_NOT_RESOLVED at https://shop.example.test/item') is None


def test_nothing_is_offered_without_checks_or_a_key(client, firecrawl, firecrawl_env):
    watch = add_watch(client, backend='html_requests')
    datastore = client.application.config['DATASTORE']
    assert plugin.watch_list_error_actions(watch, datastore, '200 OK but changed') is None, 'only for a watch that was refused'
    assert plugin.watch_list_error_actions(watch, datastore, '429 received')
    usage.note_out_of_checks('https://billing.example.test/more')
    assert plugin.watch_list_error_actions(watch, datastore, '403 (Access denied) received') is None
    usage.reset()
    firecrawl_env.delenv('FIRECRAWL_API_KEY')
    firecrawl_env.delenv('BILLING_KEY', raising=False)
    assert plugin.watch_list_error_actions(watch, datastore, '403 (Access denied) received') is None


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
    assert 'Automatically switch to Firecrawl on 403, 429 (Access denied)</strong>' in client.get(url_for('firecrawl_fetcher.overview')).get_data(as_text=True)
    firecrawl_env.delenv('FIRECRAWL_FALLBACK_STATUS_CODES')

    # The switch on the Firecrawl page
    page = client.get(url_for('firecrawl_fetcher.overview')).get_data(as_text=True)
    assert 'Automatically switch to Firecrawl on 403 (Access denied)</strong>' in page and 'name="auto_when_blocked" value="y" >' in page
    answer = client.post(url_for('firecrawl_fetcher.save_settings'), data={'auto_when_blocked': 'y'}, follow_redirects=True).get_data(as_text=True)
    assert 'Firecrawl now takes over when a site answers 403' in answer and 'name="auto_when_blocked" value="y" checked>' in answer
    assert ask(blocked) == {'backend': FETCHER, 'priority': 10}
    assert ask(Non200ErrorCodeReceived(status_code=429, url=watch['url'])) is None, '403 unless the environment variable names others'
    plugin.settings.reset()
    assert ask(blocked) == {'backend': FETCHER, 'priority': 10}, 'it was saved: still on after a restart'

    usage.note_out_of_checks()
    assert ask(blocked) is None, 'nothing to pay with: the next fallback gets the attempt'
    usage.reset()

    # Switched off on the page wins over the environment variable
    firecrawl_env.setenv('FIRECRAWL_FALLBACK_STATUS_CODES', '403,429')
    client.post(url_for('firecrawl_fetcher.save_settings'), data={}, follow_redirects=True)
    assert ask(blocked) is None


def test_a_refused_watch_is_switched_to_firecrawl_once_firecrawl_got_the_page(client, firecrawl):
    datastore = client.application.config['DATASTORE']
    client.post(url_for('firecrawl_fetcher.save_settings'), data={'auto_when_blocked': 'y'})
    watch = add_watch(client, backend='html_requests')
    # The site refuses the plain fetch method, Firecrawl (the fake) gets a page for any address
    watch['url'] = f'{firecrawl.url}/blocked/page'

    # Firecrawl does not get the page either: the watch stays as it is, with the site's error
    firecrawl.target_status = 403
    check(client, watch)
    assert len(firecrawl.requests) == 1, f'the refused check was tried again through Firecrawl: {watch.get("last_error")!r}'
    assert watch['fetch_backend'] == 'html_requests' and '403' in watch.get('last_error')
    assert 'id="fc-switched"' not in client.get(url_for('firecrawl_fetcher.overview')).get_data(as_text=True)

    # Firecrawl gets the page: the watch is switched, and the page says so
    firecrawl.target_status = 200
    check(client, watch)
    assert watch['fetch_backend'] == FETCHER and not watch.get('last_error')
    page = client.get(url_for('firecrawl_fetcher.overview')).get_data(as_text=True)
    assert 'id="fc-switched"' in page and f"/edit/{watch['uuid']}#request" in page
    before = len(firecrawl.requests)
    check(client, watch)
    assert len(firecrawl.requests) == before + 1, 'the next check goes straight to Firecrawl'

    # Undo
    answer = client.post(url_for('firecrawl_fetcher.switch_back', uuid=watch['uuid']), follow_redirects=True).get_data(as_text=True)
    assert watch['fetch_backend'] == 'html_requests' and 'id="fc-switched"' not in answer
    assert client.post(url_for('firecrawl_fetcher.switch_back', uuid=watch['uuid'])).status_code == 404

    # A watch that is on Firecrawl by its own setting has nothing taken over, nothing is listed for it
    own = add_watch(client)
    check(client, own)
    assert plugin.took_over_done(own['uuid'], got_the_page=True) is False
    assert not (plugin.settings.load(datastore.datastore_path).get('switched') or [])


def test_a_switched_watch_is_also_put_in_the_firecrawl_group(client, firecrawl, firecrawl_env):
    datastore = client.application.config['DATASTORE']
    overview = lambda: client.get(url_for('firecrawl_fetcher.overview')).get_data(as_text=True)  # noqa: E731
    save = lambda **data: client.post(url_for('firecrawl_fetcher.save_settings'), data=data, follow_redirects=True).get_data(as_text=True)  # noqa: E731
    ticked = 'name="add_to_group" value="y" checked>'

    def refused_watch():
        watch = add_watch(client, backend='html_requests')
        watch['url'] = f'{firecrawl.url}/blocked/page'
        return watch

    assert ticked in overview() and 'Also add to <code>Firecrawl</code> group' in overview(), 'ticked for who switches it on now'
    plugin.settings.save(datastore.datastore_path, auto_when_blocked=True)
    assert ticked not in overview(), 'the switch was on before there was this option: nothing changes by itself'

    # Not ticked: switched, in no group
    assert 'It is also added to' not in save(auto_when_blocked='y')
    watch = refused_watch()
    check(client, watch)
    assert watch['fetch_backend'] == FETCHER and not watch['tags'] and not datastore.tag_uuid_for_title('Firecrawl')

    # Ticked: the group is made, and the watch keeps the groups it had
    assert 'It is also added to the &#34;Firecrawl&#34; group.' in save(auto_when_blocked='y', add_to_group='y') and ticked in overview()
    mine = datastore.add_tag('Mine')
    watch = refused_watch()
    watch['tags'] = [mine]
    firecrawl.target_status = 403
    check(client, watch)
    assert watch['tags'] == [mine] and not datastore.tag_uuid_for_title('Firecrawl'), 'Firecrawl did not get the page, nothing was switched'
    firecrawl.target_status = 200
    check(client, watch)
    group = datastore.tag_uuid_for_title('Firecrawl')
    assert group and watch['tags'] == [mine, group]

    # The same group for the next one. That one was in it already, so switching it back leaves it there
    other = refused_watch()
    other['tags'] = [group]
    check(client, other)
    assert other['fetch_backend'] == FETCHER and other['tags'] == [group]
    assert [tag['title'] for tag in datastore.data['settings']['application']['tags'].values()].count('Firecrawl') == 1
    for each in (watch, other):
        client.post(url_for('firecrawl_fetcher.switch_back', uuid=each['uuid']))
    assert watch['tags'] == [mine] and other['tags'] == [group]


def test_a_site_in_the_hosts_file_goes_through_firecrawl(client, firecrawl):
    import os
    from urllib.parse import urlsplit

    from changedetectionio_firecrawl_fetcher import hosts
    datastore = client.application.config['DATASTORE']
    watch = add_watch(client, backend='system')
    watch['processor'] = 'text_json_diff'
    host = urlsplit(watch['url']).hostname
    path = os.path.join(datastore.datastore_path, hosts.FILE_NAME)
    ask = lambda: plugin.select_fetch_backend(watch, datastore, 'html_requests', None, [])  # noqa: E731

    assert ask() is None, 'no file, nothing happens'
    check(client, watch)
    assert not firecrawl.requests
    assert 'id="fc-always"' not in client.get(url_for('firecrawl_fetcher.overview')).get_data(as_text=True)

    with open(path, 'w') as f:
        f.write(f'# tough to fetch\n{host[:-1]}?\n')
    assert ask() == {'backend': FETCHER, 'priority': 5}
    check(client, watch)
    assert firecrawl.requests[-1]['json']['url'] == watch['url'], 'fetched through Firecrawl from the first check'
    assert watch['fetch_backend'] == 'system', 'the watch itself is not changed'
    html = client.get(url_for('firecrawl_fetcher.overview')).get_data(as_text=True)
    assert f'<code>{host[:-1]}?</code></td><td class="num">1<' in html.split('id="fc-always"')[1]

    # Whatever fetch method the watch has, and only the fetcher: the processor is the watch's own
    watch['fetch_backend'] = 'html_requests'
    watch['processor'] = 'restock_diff'
    assert ask() == {'backend': FETCHER, 'priority': 5}
    sent = len(firecrawl.requests)
    check(client, watch)
    assert len(firecrawl.requests) == sent + 1
    assert watch['fetch_backend'] == 'html_requests' and watch['processor'] == 'restock_diff'
    # Already on Firecrawl: nothing to offer
    assert plugin.select_fetch_backend(watch, datastore, FETCHER, None, []) is None
    # The line taken out: back on the default
    with open(path, 'w') as f:
        f.write('somewhere-else.test\n')
    os.utime(path, ns=(1, 1))
    assert ask() is None
    os.remove(path)


def test_a_restock_watch_gets_firecrawls_price_when_the_page_has_none(client, firecrawl):
    """The fake's page has a price to read but no product data of its own, as Amazon's."""
    firecrawl.product = {'title': 'A product', 'variants': [{'id': 'x', 'price': {'amount': 40.99, 'currency': 'USD', 'formatted': '$40.99'},
                                                             'availability': {'inStock': True, 'text': 'In Stock'}}]}
    watch = add_watch(client)
    watch['processor'] = 'restock_diff'

    # Switched off: not asked for, not used
    assert plugin.use_product_data() is True, "on until switched off"
    client.post(url_for('firecrawl_fetcher.save_settings'), data={}, follow_redirects=True)
    check(client, watch)
    assert 'product' not in firecrawl.requests[-1]['json']['formats']
    assert not (watch.get('restock') or {}).get('price')

    answer = client.post(url_for('firecrawl_fetcher.save_settings'), data={'use_product_data': 'y'}, follow_redirects=True).get_data(as_text=True)
    assert 'name="use_product_data" value="y" checked' in answer
    # A page that is byte for byte the same as last time is not read again by the restock detection
    firecrawl.html = firecrawl.html.replace('A product', 'A product!')
    check(client, watch)
    assert 'product' in firecrawl.requests[-1]['json']['formats']
    assert not watch.get('last_error'), watch.get('last_error')
    assert watch['restock']['price'] == 40.99 and watch['restock']['currency'] == 'USD' and watch['restock']['in_stock'] is True

    # What the page says itself comes first
    firecrawl.html = ('<html><head><script type="application/ld+json">{"@context": "https://schema.org", "@type": "Product", "name": "A product", '
                      '"offers": {"@type": "Offer", "price": "55.00", "priceCurrency": "EUR", "availability": "https://schema.org/InStock"}}'
                      '</script></head><body><h1>A product</h1></body></html>')
    check(client, watch)
    assert float(watch['restock']['price']) == 55.0 and watch['restock']['currency'] == 'EUR'

    # Another fetch method never gets it
    assert plugin.get_itemprop_availability_override(fetcher_name='html_requests', fetcher_instance=type('F', (), {'product': firecrawl.product})()) is None



def test_a_gateway_install_can_enter_its_own_firecrawl_key(client, firecrawl, firecrawl_env):
    """The install was given a gateway's billing key. For more checks it enters a Firecrawl key of its own, which is
    asked about at Firecrawl before it is saved, never shown again and can be removed."""
    from changedetectionio_firecrawl_fetcher import config
    from fake_firecrawl import FakeFirecrawl
    page_url, save_url, remove_url = (url_for(f'firecrawl_fetcher.{name}') for name in ('overview', 'save_own_key', 'remove_own_key'))
    own_key = 'fc-0123456789abcdef0123456789abcdef'

    # With a Firecrawl key of its own in the environment there is nothing to enter
    assert 'id="fc-own-key"' not in client.get(page_url).get_data(as_text=True)
    assert client.post(save_url, data={'api_key': own_key}).status_code == 404

    # A gateway install: the fake is the gateway, a second fake is Firecrawl itself
    firecrawl_env.delenv('FIRECRAWL_API_KEY')
    firecrawl_env.setenv('BILLING_KEY', firecrawl.key)
    with FakeFirecrawl(key=own_key) as real_firecrawl:
        firecrawl_env.setattr(config, 'DEFAULT_API_URL', real_firecrawl.url)
        usage.reset()
        page = client.get(page_url).get_data(as_text=True)
        assert 'id="fc-more-checks" href="https://firecrawl.link/leigh"' in page
        assert 'page checks here</a>' in page and 'Enter your Firecrawl key' in page
        assert 'title="Firecrawl GATEWAY connected"' in page
        assert 'referral links' in page, 'the page says what kind of link it shows'

        # Only a POST, and only with the form's token
        assert client.get(save_url, query_string={'api_key': own_key}).status_code in (404, 405) and client.get(remove_url).status_code in (404, 405)
        client.application.config['WTF_CSRF_ENABLED'] = True
        try:
            assert client.post(save_url, data={'api_key': own_key}).status_code == 400
            assert client.post(remove_url).status_code == 400
        finally:
            client.application.config['WTF_CSRF_ENABLED'] = False
        assert config.own_key() == ''

        # Not a key, and a key that Firecrawl does not know: neither is saved
        answer = client.post(save_url, data={'api_key': 'hello <b>'}, follow_redirects=True).get_data(as_text=True)
        assert 'does not look like a Firecrawl key' in answer and config.own_key() == ''
        answer = client.post(save_url, data={'api_key': 'fc-ffffffffffffffffffffffffffffffff'}, follow_redirects=True).get_data(as_text=True)
        assert 'Firecrawl does not know that key' in answer and config.own_key() == ''
        assert config.api_url() == firecrawl.url and config.api_key() == firecrawl.key

        # The right one: saved, used with Firecrawl itself, and not on the page
        answer = client.post(save_url, data={'api_key': f'  {own_key} '}, follow_redirects=True).get_data(as_text=True)
        assert 'Your Firecrawl key is saved' in answer
        assert 'placeholder="KEY IS SET"' in answer and 'id="fc-own-key-remove"' in answer
        assert own_key not in answer and 'id="fc-more-checks"' not in answer
        assert 'title="Firecrawl connected"' in answer
        assert config.api_key() == own_key and config.api_url() == real_firecrawl.url

        # A check goes to Firecrawl with that key, not to the gateway
        watch = add_watch(client)
        gateway_before, real_before = len(firecrawl.requests), len(real_firecrawl.requests)
        check(client, watch)
        assert not watch['last_error']
        assert len(real_firecrawl.requests) == real_before + 1 and len(firecrawl.requests) == gateway_before

        # Kept over a restart
        plugin.settings.reset()
        assert config.own_key() == own_key

        # Removed: back on the gateway
        answer = client.post(remove_url, follow_redirects=True).get_data(as_text=True)
        assert 'Your Firecrawl key was removed' in answer and 'id="fc-more-checks"' in answer
        assert config.own_key() == '' and config.api_url() == firecrawl.url and config.api_key() == firecrawl.key
        plugin.settings.reset()
        assert config.own_key() == ''


def test_country_is_chosen_on_the_firecrawl_page(client, firecrawl, firecrawl_env):
    from changedetectionio_firecrawl_fetcher import config
    watch = add_watch(client)
    save = lambda **data: client.post(url_for('firecrawl_fetcher.save_settings'), data=data, follow_redirects=True).get_data(as_text=True)  # noqa: E731
    field = lambda page: re.search(r'<input type="text" name="country" [^>]*>', page).group(0)  # noqa: E731

    # A field that offers every country by name as it is typed, nothing chosen: Firecrawl decides
    assert len(plugin.countries()) == 249 and list(plugin.countries())[:2] == ['AF', 'AX']
    assert not {'EU', 'UN', 'ZZ'} & set(plugin.countries())
    page = client.get(url_for('firecrawl_fetcher.overview')).get_data(as_text=True)
    assert '<strong>Firecrawl country</strong>' in page and 'list="fc-countries" value="" placeholder="Firecrawl decides"' in field(page)
    assert '<datalist id="fc-countries">' in page and page.count('<option value="') == 249 and '<option value="Italy (IT)"></option>' in page
    check(client, watch)
    assert 'location' not in firecrawl.requests[-1]['json']

    # As the list gives it
    answer = save(country='Italy (IT)')
    assert 'Pages are fetched from Italy.' in answer and 'value="Italy (IT)"' in field(answer)
    check(client, watch)
    assert firecrawl.requests[-1]['json']['location'] == {'country': 'IT'}
    plugin.settings.reset()
    assert config.country() == 'IT', 'it was saved: still set after a restart'
    # Or only the name or the code, in any case
    for typed, code in (('france', 'FR'), (' jp ', 'JP'), ('Åland Islands', 'AX'), ('italy (it)', 'IT')):
        save(country=typed)
        assert config.country() == code, typed

    # Not in the list: nothing is saved, the other settings stay too
    for wrong in ('Ital', 'EU', 'ZZ', 'I<', 'Italy (ZZ)'):
        assert 'That country is not in the list' in save(country=wrong, auto_when_blocked='y'), wrong
        assert config.country() == 'IT' and not plugin.fallback_codes()

    # The page comes before the environment variable, which is used when nothing is chosen
    firecrawl_env.setenv('FIRECRAWL_COUNTRY', 'de')
    assert config.country() == 'IT'
    answer = save(country='')
    assert config.country() == 'DE' and 'Pages are fetched from Germany.' in answer
    assert 'value="" placeholder="Germany (FIRECRAWL_COUNTRY)"' in field(answer)
    firecrawl_env.delenv('FIRECRAWL_COUNTRY')
    assert config.country() is None


def test_nothing_is_changed_without_the_csrf_token(client, firecrawl, firecrawl_env):
    """changedetection.io refuses every form that comes without the token of the session, the plugin's pages are not
    left out of that. Its tests run with the check switched off, here it is on."""
    from changedetectionio_firecrawl_fetcher import config
    app = client.application
    forms = [rule for rule in app.url_map.iter_rules() if rule.endpoint.startswith('firecrawl_fetcher.') and 'POST' in rule.methods]
    assert {rule.endpoint.split('.')[1] for rule in forms} == {'save_settings', 'save_own_key', 'remove_own_key', 'switch_back'}
    watch = add_watch(client)
    plugin.settings.save(plugin.datastore.datastore_path, auto_when_blocked=False, country='', switched=[{'uuid': watch['uuid'], 'was': 'html_requests'}])
    everything = {'auto_when_blocked': 'y', 'use_product_data': 'y', 'country': 'Italy (IT)', 'api_key': 'fc-0123456789abcdef'}

    app.config['WTF_CSRF_ENABLED'] = True
    try:
        for rule in forms:
            answer = client.post(url_for(rule.endpoint, **{name: watch['uuid'] for name in rule.arguments}), data=everything)
            assert answer.status_code == 400 and 'CSRF' in answer.get_data(as_text=True), rule.endpoint
        assert not plugin.fallback_codes() and config.country() is None and watch['fetch_backend'] == FETCHER

        # With the token that the page gives
        page = client.get(url_for('firecrawl_fetcher.overview')).get_data(as_text=True)
        token = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
        own_forms = re.findall(r'<form[^>]*action="[^"]*/firecrawl/[^"]*"[^>]*>\s*(<input type="hidden" name="csrf_token")?', page)
        assert len(own_forms) >= 2 and all(own_forms), 'every form of the plugin sends the token'
        assert client.post(url_for('firecrawl_fetcher.save_settings'), data={**everything, 'csrf_token': token}).status_code == 302
        assert plugin.fallback_codes() == {403} and config.country() == 'IT'
    finally:
        app.config['WTF_CSRF_ENABLED'] = False


def test_the_stylesheet_is_one_built_file_linked_on_every_page(client, firecrawl):
    """The styles are styles/scss built to static/firecrawl-fetcher.css, served by changedetection.io and linked in
    the <head> of every page: the plugin's own, and the others for the icon in the sidebar."""
    href = url_for('static_content', group='plugin', filename='firecrawl-fetcher.css')
    for page in (url_for('firecrawl_fetcher.overview'), url_for('watchlist.index')):
        html = client.get(page).get_data(as_text=True)
        head = html.split('</head>')[0]
        assert re.search(rf'<link rel="stylesheet" href="{re.escape(href)}(\?v=[^"]+)?">', head), page
    answer = client.get(href)
    css = answer.get_data(as_text=True)
    assert answer.status_code == 200 and answer.mimetype == 'text/css'
    # The pages, and the blinking "!" of the sidebar icon
    assert '#firecrawl-fetcher .fc-hero{' in css and '@keyframes firecrawl-fetcher-blink' in css and '.firecrawl-fetcher-warn{' in css
    # Nothing in it reaches the rest of the app: every rule is under #firecrawl-fetcher or is the sidebar icon's
    selectors = re.findall(r'(?:^|\})([^{}@]+)\{', re.sub(r'@(?:keyframes|media)[^{]*\{', '', css))
    loose = [sel for sel in selectors for part in sel.split(',')
             if not part.strip().startswith(('#firecrawl-fetcher', '.firecrawl-fetcher-')) and not re.fullmatch(r'[\d.%, ]+|from|to', part.strip())]
    assert not loose, loose[:5]


def test_the_plugin_is_shown_in_the_language_of_the_page(client, firecrawl):
    """The plugin ships its own translations (translations/de/...). In German its page, its messages and its icon in
    the sidebar are German, with changedetection.io's own German around them; in English nothing changes."""
    from changedetectionio_firecrawl_fetcher import i18n

    english = client.get(url_for('firecrawl_fetcher.overview')).get_data(as_text=True)
    assert 'Checks per day' in english and 'For tough to fetch web-pages' in english and 'Prüfungen pro Tag' not in english

    client.post(url_for('set_language', locale='de'), follow_redirects=True)
    try:
        html = client.get(url_for('firecrawl_fetcher.overview')).get_data(as_text=True)
        assert '<html lang="de"' in html
        page = html.split('id="firecrawl-fetcher"')[1]
        # The templates, a sentence with markup in it, and what Python gives the page
        assert 'Prüfungen pro Tag' in page and 'Checks per day' not in page
        assert '<b>Firecrawl</b> als Abrufmethode wählen und speichern.' in page
        assert re.search(r'Alle Firecrawl <img src="[^"]+" alt=""> Überwachungen anzeigen\.', page)
        assert 'placeholder="Firecrawl entscheidet"' in page
        # The date of a day is written as German writes it, and the plural is German
        assert re.search(r'data-tip="(Montag|Dienstag|Mittwoch|Donnerstag|Freitag|Samstag|Sonntag), \d+\. \w+ \d{4}: 0 Prüfungen"', page)
        # changedetection.io's own texts around the plugin's page are its own German, the plugin has no word for them
        assert 'aria-label="Hauptnavigation"' in html
        # The icon in the sidebar is on every page, also on those that are not the plugin's
        watchlist = client.get(url_for('watchlist.index')).get_data(as_text=True)
        assert 'title="Firecrawl - für schwer abrufbare Webseiten"' in watchlist and 'aria-label="Hauptnavigation"' in watchlist
        # A message after a save
        saved = client.post(url_for('firecrawl_fetcher.save_settings'), data={'country': 'Italien (IT)'}, follow_redirects=True).get_data(as_text=True)
        assert 'Firecrawl wird nur von Überwachungen genutzt, die es als Abrufmethode haben.' in saved
        assert 'Seiten werden abgerufen aus: Italien.' in saved
    finally:
        client.post(url_for('set_language', locale='en_GB'), follow_redirects=True)
        client.post(url_for('firecrawl_fetcher.save_settings'), data={'use_product_data': 'y'}, follow_redirects=True)
        i18n.reset()
