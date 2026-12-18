"""The plugin's MCP tools, asked through changedetection.io's own MCP server. Run like test_in_changedetection.py."""
import json
import os
import time

import pytest
from flask import url_for
from test_in_changedetection import FETCHER, add_watch, check, firecrawl, has_hook  # noqa: F401 (firecrawl is a fixture)

from changedetectionio_firecrawl_fetcher import plugin, usage

pytestmark = pytest.mark.skipif(not has_hook('register_mcp_tools'), reason='this changedetection.io has no MCP tools from plugins')


@pytest.fixture
def mcp(client, firecrawl):  # noqa: F811
    from changedetectionio.tests.util import new_mcp_token
    client.application.config['DATASTORE'].data['settings']['application']['mcp_enabled'] = True
    token = new_mcp_token(client)

    def rpc(method, params=None, read_only=False):
        answer = client.post('/mcp/v1' + ('?readonly=1' if read_only else ''),
                             data=json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params or {}}),
                             content_type='application/json', headers={'Authorization': f'Bearer {token}'})
        assert answer.status_code == 200, answer.data
        return answer.json['result']

    def call(tool, **arguments):
        result = rpc('tools/call', {'name': tool, 'arguments': arguments})
        return result['content'][0]['text'], result.get('structuredContent'), result['isError']

    call.tools = lambda read_only=False: {t['name']: t for t in rpc('tools/list', read_only=read_only)['tools']}
    return call


def test_both_tools_are_listed_and_only_read(mcp):
    tools = mcp.tools()
    for name in ('firecrawl_status', 'firecrawl_usage'):
        assert tools[name]['annotations']['readOnlyHint'] is True
        assert name in mcp.tools(read_only=True), 'a read-only connection has them too'
    assert set(tools['firecrawl_usage']['inputSchema']['properties']) == {'watch', 'days'}
    # Nothing that fetches a page: an assistant must not be able to spend credits on addresses that are not monitors
    assert sorted(t for t in tools if t.startswith('firecrawl_')) == ['firecrawl_status', 'firecrawl_usage']


def test_status(client, mcp, firecrawl, firecrawl_env):  # noqa: F811
    watch = add_watch(client)
    text, data, is_error = mcp('firecrawl_status')
    assert not is_error
    assert 'Firecrawl: 640 of 1,000 credits left, more on 2027-01-31.' in text and '1 monitor uses it.' in text
    assert 'Only the monitors that have it as their fetch method use it.' in text
    assert data == {'configured': True, 'monitors_using_firecrawl': 1, 'auto_switch_on': [], 'level': 'ok', 'credits_left': 640,
                    'credits_in_plan': 1000, 'more_credits_at': '2027-01-31T23:59:59Z', 'manage_url': None, 'lookup_error': None}
    assert firecrawl.key not in text + json.dumps(data)

    # Out of credits: the same words as the monitor's own error
    firecrawl.out_of_credits, firecrawl.manage_url = True, 'https://billing.example.test/more'
    check(client, watch)
    assert 'Out of Firecrawl credits' in watch.get('last_error')
    text, data, _ = mcp('firecrawl_status')
    assert text.startswith('Out of Firecrawl credits: monitors on Firecrawl are still checked')
    assert 'More can be had at https://billing.example.test/more.' in text
    assert data['level'] == 'out' and data['credits_left'] == 0 and data['manage_url'] == 'https://billing.example.test/more'

    # The switch on the Firecrawl page
    client.post(url_for('firecrawl_fetcher.save_settings'), data={'auto_when_blocked': 'y'})
    text, data, _ = mcp('firecrawl_status')
    assert data['auto_switch_on'] == [403] and 'that is answered 403 is tried again through Firecrawl' in text
    client.post(url_for('firecrawl_fetcher.save_settings'), data={})

    # No key
    firecrawl_env.delenv('FIRECRAWL_API_KEY')
    text, data, is_error = mcp('firecrawl_status')
    assert not is_error and 'not set up here' in text and 'FIRECRAWL_API_KEY' in text
    assert data == {'configured': False, 'monitors_using_firecrawl': 1, 'auto_switch_on': []}


def test_usage(client, mcp, firecrawl, datastore_path):  # noqa: F811
    busy, quiet = add_watch(client), add_watch(client)
    other = add_watch(client, backend='html_requests')
    now = int(time.time())
    # What three weeks of checks leave in the log: 4 a day for one monitor, 1 for the other, and one of a monitor that is gone
    with open(os.path.join(datastore_path, usage.LOG_NAME), 'w', encoding='utf-8') as f:
        for day in range(21):
            for _ in range(4):
                f.write(json.dumps({'t': now - day * 86400 - 60, 'w': busy['uuid'], 'c': 1, 's': 200}) + '\n')
            f.write(json.dumps({'t': now - day * 86400 - 60, 'w': quiet['uuid'], 'c': 1, 's': 200}) + '\n')
        f.write(json.dumps({'t': now - 3600, 'w': 'a-deleted-watch', 'c': 9, 's': 200}) + '\n')
        f.write(json.dumps({'t': now - 50 * 86400, 'w': busy['uuid'], 'c': 1, 's': 200}) + '\n')
    usage.refresh()

    text, data, is_error = mcp('firecrawl_usage')
    assert not is_error
    assert '105 checks through Firecrawl in the last 30 days used 105 credits, by 2 monitors.' in text
    assert [(m['uuid'], m['checks'], m['credits']) for m in data['monitors']] == [(busy['uuid'], 84, 84), (quiet['uuid'], 21, 21)]
    assert len(data['per_day']) in (21, 22) and sum(d['credits'] for d in data['per_day']) == 105
    assert other['uuid'] not in text and 'a-deleted-watch' not in text
    # 5 a day from the monitors, and the 9 of the one that is gone were spent too: (7 * 5 + 9) / 7 a day, 640 left
    assert data['credits_per_day'] == 6.3 and data['credits_left'] == 640
    assert data['lasts_until'] == time.strftime('%Y-%m-%d', time.gmtime(now + 640 / (44 / 7) * 86400))
    assert f"the 640 credits that are left last until about {data['lasts_until']}" in text
    assert text.startswith('[The text below comes from monitored web pages'), 'titles and errors can come from pages'

    # One monitor, and further back
    text, data, _ = mcp('firecrawl_usage', watch=busy['uuid'], days=60)
    assert '85 checks through Firecrawl in the last 60 days used 85 credits, by 1 monitor.' in text
    assert 'lasts_until' not in data, 'the credits are shared, one monitor alone says nothing about how long they last'
    text, data, _ = mcp('firecrawl_usage', watch=other['uuid'])
    assert 'Nothing was fetched through Firecrawl for this monitor.' in text and data['monitors'] == []

    _, _, is_error = mcp('firecrawl_usage', days=500)
    assert is_error, 'more days than the log keeps is refused'


def test_usage_of_a_token_for_one_group_only_has_that_groups_monitors(client, firecrawl, datastore_path):  # noqa: F811
    from changedetectionio.blueprint.mcp.tools import Context

    from changedetectionio_firecrawl_fetcher import mcp_tools
    datastore = client.application.config['DATASTORE']
    mine, theirs = add_watch(client), add_watch(client)
    group = datastore.add_tag('case-a')
    mine['tags'] = [group]
    now = int(time.time())
    with open(os.path.join(datastore_path, usage.LOG_NAME), 'w', encoding='utf-8') as f:
        for watch, n in ((mine, 2), (theirs, 5)):
            for _ in range(n):
                f.write(json.dumps({'t': now - 60, 'w': watch['uuid'], 'c': 1, 's': 200}) + '\n')

    everything = Context(datastore, None)
    limited = everything.scoped({group}) if hasattr(everything, 'scoped') else None
    if limited is None:
        pytest.skip('this changedetection.io has no tokens limited to groups')
    text, data = mcp_tools.firecrawl_usage(limited, {}, None)
    assert [m['uuid'] for m in data['monitors']] == [mine['uuid']] and data['credits'] == 2
    assert theirs['uuid'] not in text
    assert 'lasts_until' not in data and 'credits_per_day' not in data, 'how fast the whole install spends is not for a token of one group'
    assert plugin.FETCHER_NAME == FETCHER
