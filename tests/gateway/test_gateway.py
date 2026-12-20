"""The gateway, with the fake as its Firecrawl and SQLite (or GATEWAY_TEST_DATABASE_URL, for MySQL) as its database."""
import base64
import os
import re
import threading

import pytest
from contract import check_out_of_credits_answer, check_scrape_answer, check_usage_answer

from firecrawl_gateway import create_app, keys

SIGNING = 'signing-secret-for-tests'
ADMIN = {'Authorization': 'Bearer admin-secret-for-tests'}
SCRAPE = {'url': 'https://example.test/p', 'formats': ['rawHtml', {'type': 'screenshot', 'fullPage': True}],
          'actions': [{'type': 'wait', 'milliseconds': 1000}, {'type': 'executeJavascript', 'script': '1'},
                      {'type': 'executeJavascript', 'script': '2'}, {'type': 'executeJavascript', 'script': '3'}]}


def key_of(name):
    return {'Authorization': f'Bearer {keys.make_billing_key(name, SIGNING)}'}


def make_gateway(fake, tmp_path, **more):
    database = os.getenv('GATEWAY_TEST_DATABASE_URL') or f"sqlite:///{tmp_path / 'gateway.db'}"
    app = create_app({
        'FIRECRAWL_GATEWAY_DATABASE_URL': database, 'FIRECRAWL_API_KEY': fake.key, 'FIRECRAWL_API_URL': fake.url,
        'GATEWAY_SIGNING_SECRET': SIGNING, 'GATEWAY_ADMIN_SECRET': 'admin-secret-for-tests',
        'GATEWAY_MAX_CONCURRENT_PER_CLIENT': '1', 'GATEWAY_QUEUE_SECONDS': '1', **more,
    })
    # A database that is kept between tests (MySQL) starts each one empty
    from firecrawl_gateway import store
    with app.store.engine.begin() as connection:
        # Every table, the ones that point at another first, so a table added later is emptied too
        for table in reversed(store.metadata.sorted_tables):
            connection.execute(table.delete())
    app.store._ids.clear()
    return app


@pytest.fixture
def gateway(fake, tmp_path):
    return make_gateway(fake, tmp_path)


@pytest.fixture
def http(gateway):
    return gateway.test_client()


def add(http, name, checks, **more):
    answer = http.put(f'/admin/clients/{name}', json={'monthly_checks': checks, **more}, headers=ADMIN)
    assert answer.status_code == 200, answer.json
    return answer.json['client']


def test_settings_are_needed():
    with pytest.raises(RuntimeError, match='FIRECRAWL_GATEWAY_DATABASE_URL'):
        create_app({'FIRECRAWL_API_KEY': 'x'})


def test_billing_keys():
    key = keys.make_billing_key('blue-otter.example.com', SIGNING)
    assert key.startswith('blue-otter.example.com.') and len(key.rpartition('.')[2]) == 64
    assert keys.read_billing_key(key, SIGNING) == 'blue-otter.example.com'
    assert keys.make_billing_key('blue-otter.example.com', SIGNING) == key, 'the same name always gives the same key'
    assert keys.read_billing_key(key, 'another-secret') is None
    assert keys.read_billing_key(key[:-1] + ('0' if key[-1] != '0' else '1'), SIGNING) is None
    # Knowing a name is not enough
    assert keys.read_billing_key('blue-otter.example.com', SIGNING) is None
    assert keys.read_billing_key('', SIGNING) is None
    with pytest.raises(ValueError):
        keys.make_billing_key('has spaces', SIGNING)


def test_a_scrape_goes_to_firecrawl_with_the_real_key_and_is_counted(http, fake):
    add(http, 'blue-otter', 3)
    answer = http.post('/v2/scrape', json={**SCRAPE, 'maxAge': 172800000, 'zeroDataRetention': True}, headers=key_of('blue-otter'))
    assert answer.status_code == 200
    check_scrape_answer(answer.json['data'])

    sent = fake.requests[0]
    assert sent['headers']['Authorization'] == f'Bearer {fake.key}', 'the real key is put on by the gateway'
    assert 'blue-otter' not in sent['headers']['Authorization']
    assert sent['json']['maxAge'] == 0, 'never a cached copy'
    assert 'zeroDataRetention' not in sent['json'], 'an option that costs extra is left out'
    assert sent['json']['actions'] == SCRAPE['actions']
    assert fake.key not in answer.get_data(as_text=True)

    usage = http.get('/v2/team/credit-usage', headers=key_of('blue-otter')).json
    check_usage_answer(usage)
    assert usage['data']['remainingCredits'] == 2 and usage['data']['planCredits'] == 3


def test_what_firecrawl_charged_is_what_is_counted(http, fake):
    add(http, 'blue-otter', 10)
    fake.target_status, fake.credits_used = 403, 0
    assert http.post('/v2/scrape', json=SCRAPE, headers=key_of('blue-otter')).json['data']['metadata']['statusCode'] == 403
    assert http.get('/admin/clients/blue-otter', headers=ADMIN).json['client']['used_this_month'] == 0, 'a blocked page is free'
    fake.target_status, fake.credits_used = 200, 5
    http.post('/v2/scrape', json=SCRAPE, headers=key_of('blue-otter'))
    assert http.get('/admin/clients/blue-otter', headers=ADMIN).json['client']['used_this_month'] == 5


def test_no_checks_left_is_a_402_with_the_link(http, fake):
    add(http, 'blue-otter', 1, manage_url='https://billing.example.test/blue-otter')
    assert http.post('/v2/scrape', json=SCRAPE, headers=key_of('blue-otter')).status_code == 200
    answer = http.post('/v2/scrape', json=SCRAPE, headers=key_of('blue-otter'))
    assert answer.status_code == 402
    # In Firecrawl's own words for it, so what reads Firecrawl's 402 reads ours
    check_out_of_credits_answer(answer.json)
    assert answer.json['requested_credits'] == 1 and answer.json['remaining_credits'] == 0
    assert answer.json['manage_url'] == 'https://billing.example.test/blue-otter'
    # Given 1 a month: the next ones come with the next month
    assert answer.json['resets_at'].endswith('-01T00:00:00.000Z') and answer.json['resets_at'] in answer.json['error']
    assert len(fake.requests) == 1, 'nothing was sent to Firecrawl'
    usage = http.get('/v2/team/credit-usage', headers=key_of('blue-otter')).json['data']
    assert usage['remainingCredits'] == 0 and usage['manage_url'] == 'https://billing.example.test/blue-otter'

    # More were bought: the same call that set it, with a bigger number
    add(http, 'blue-otter', 5, manage_url='https://billing.example.test/blue-otter')
    assert http.post('/v2/scrape', json=SCRAPE, headers=key_of('blue-otter')).status_code == 200


def test_setting_a_client_twice_changes_nothing(http):
    first = add(http, 'blue-otter', 3000)
    again = add(http, 'blue-otter', 3000)
    assert first == again
    assert first['monthly_checks'] == 3000 and first['remaining'] == 3000
    assert [c['name'] for c in http.get('/admin/clients', headers=ADMIN).json['clients']] == ['blue-otter']


def test_who_may_ask(http, fake):
    add(http, 'blue-otter', 5)
    for headers in ({}, {'Authorization': 'Bearer blue-otter'}, {'Authorization': f'Bearer {fake.key}'},
                    {'Authorization': f"Bearer {keys.make_billing_key('blue-otter', 'someone-elses-secret')}"}):
        assert http.post('/v2/scrape', json=SCRAPE, headers=headers).status_code == 401
        assert http.get('/v2/team/credit-usage', headers=headers).status_code == 401
    # Signed by us, but nobody added it (or it was removed)
    assert http.post('/v2/scrape', json=SCRAPE, headers=key_of('red-fox')).status_code == 403
    assert fake.requests == []


def test_a_deleted_client_cannot_fetch(http, fake):
    add(http, 'blue-otter', 5)
    assert http.delete('/admin/clients/blue-otter', headers=ADMIN).status_code == 200
    assert http.post('/v2/scrape', json=SCRAPE, headers=key_of('blue-otter')).status_code == 403
    assert http.delete('/admin/clients/blue-otter', headers=ADMIN).status_code == 404


@pytest.mark.parametrize('change, said', [
    ({'formats': ['rawHtml', 'json']}, 'The format "json" is not available'),
    ({'formats': [{'type': 'question', 'question': 'what?'}]}, 'The format "question" is not available'),
    ({'actions': [{'type': 'wait', 'milliseconds': 60000}]}, 'waits 60000 ms'),
    ({'actions': [{'type': 'pdf'}]}, 'The action "pdf" is not available'),
    ({'url': 'file:///etc/passwd'}, 'must be an http or https address'),
    ({'timeout': 'long'}, '"timeout" must be a number'),
])
def test_what_costs_extra_or_holds_a_browser_is_refused(http, fake, change, said):
    add(http, 'blue-otter', 5)
    answer = http.post('/v2/scrape', json={**SCRAPE, **change}, headers=key_of('blue-otter'))
    assert answer.status_code == 400 and said in answer.json['error']
    assert fake.requests == []


def test_a_long_timeout_is_shortened(http, fake):
    add(http, 'blue-otter', 5)
    http.post('/v2/scrape', json={**SCRAPE, 'timeout': 300000}, headers=key_of('blue-otter'))
    assert fake.requests[0]['json']['timeout'] == 120000


def test_our_own_trouble_with_firecrawl_is_not_the_clients(http, fake):
    """When the account behind the gateway has run out, a client must not be told that it has."""
    add(http, 'blue-otter', 5)
    fake.fail_with = (402, f'Insufficient credits for key {fake.key}')
    answer = http.post('/v2/scrape', json=SCRAPE, headers=key_of('blue-otter'))
    assert answer.status_code == 502
    assert fake.key not in answer.get_data(as_text=True)
    assert http.get('/admin/clients/blue-otter', headers=ADMIN).json['client']['used_this_month'] == 0

    fake.fail_with = (429, 'Rate limit exceeded')
    assert http.post('/v2/scrape', json=SCRAPE, headers=key_of('blue-otter')).status_code == 429


def test_one_client_cannot_take_every_browser(gateway, fake):
    http = gateway.test_client()
    add(http, 'blue-otter', 5)
    fake.delay = 1
    statuses = []
    threads = [threading.Thread(target=lambda: statuses.append(gateway.test_client().post('/v2/scrape', json=SCRAPE, headers=key_of('blue-otter')).status_code))
               for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(statuses) == [200, 429, 429]
    assert http.get('/admin/stats', headers=ADMIN).json['fetching_now'] == {}


def test_admin_needs_the_admin_secret(http):
    for headers in ({}, key_of('blue-otter'), {'Authorization': 'Bearer wrong'}):
        assert http.put('/admin/clients/blue-otter', json={'monthly_checks': 1}, headers=headers).status_code == 401
        assert http.get('/admin/clients', headers=headers).status_code == 401
        assert http.get('/admin/stats', headers=headers).status_code == 401
    assert http.put('/admin/clients/blue-otter', json={'monthly_checks': -1}, headers=ADMIN).status_code == 400
    assert http.put('/admin/clients/blue-otter', json={'monthly_checks': 1, 'manage_url': 'javascript:alert(1)'}, headers=ADMIN).status_code == 400
    assert http.put('/admin/clients/bad name', json={'monthly_checks': 1}, headers=ADMIN).status_code == 400


def test_stats_and_dashboard(http, fake):
    add(http, 'blue-otter', 10)
    add(http, 'red-fox', 2)
    http.post('/v2/scrape', json=SCRAPE, headers=key_of('blue-otter'))
    http.post('/v2/scrape', json=SCRAPE, headers=key_of('blue-otter'))
    http.post('/v2/scrape', json=SCRAPE, headers=key_of('red-fox'))
    stats = http.get('/admin/stats', headers=ADMIN).json
    assert stats['credits_this_month'] == 3 and stats['scrapes_this_month'] == 3
    assert stats['by_client'] == {'blue-otter': {'credits': 2, 'scrapes': 2}, 'red-fox': {'credits': 1, 'scrapes': 1}}

    assert http.get('/').status_code == 401
    login = {'Authorization': 'Basic ' + base64.b64encode(b'anyone:admin-secret-for-tests').decode()}
    page = http.get('/', headers=login)
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert 'id="kpi-credits">3<' in html
    assert 'blue-otter' in html and 'red-fox' in html
    assert fake.key not in html and SIGNING not in html


def test_a_page_fetched_again_within_five_minutes_is_reported(http, fake):
    add(http, 'blue-otter', 10)
    add(http, 'red-fox', 10)
    other = dict(SCRAPE, url='https://example.test/another-page')
    http.post('/v2/scrape', json=SCRAPE, headers=key_of('blue-otter'))
    http.post('/v2/scrape', json=other, headers=key_of('blue-otter'))
    report = http.get('/admin/repeat-fetches', headers=ADMIN).json
    assert report['times'] == 0 and report['urls'] == [] and report['within_seconds'] == 300

    http.post('/v2/scrape', json=SCRAPE, headers=key_of('blue-otter'))
    http.post('/v2/scrape', json=SCRAPE, headers=key_of('red-fox'))
    report = http.get('/admin/repeat-fetches', headers=ADMIN).json
    assert (report['times'], report['credits'], report['other_client']) == (2, 2, 1)
    assert [(u['url'], u['times'], u['credits']) for u in report['urls']] == [(SCRAPE['url'], 2, 2)]
    # Every one of them was still fetched and paid for: this only reports
    assert http.get('/admin/stats', headers=ADMIN).json['credits_this_month'] == 4

    login = {'Authorization': 'Basic ' + base64.b64encode(b'anyone:admin-secret-for-tests').decode()}
    html = http.get('/', headers=login).get_data(as_text=True).split('id="repeats"')[1]
    assert '2 of 4 credits' in html and '(50.0%)' in html and SCRAPE['url'] in html
    assert http.get('/admin/repeat-fetches').status_code in (401, 403)


def test_only_these_calls_exist(http):
    assert http.get('/healthz').status_code == 200
    for path in ('/v2/crawl', '/v2/search', '/v2/agent', '/v1/scrape', '/v2/team/credit-usage/historical'):
        answer = http.post(path, json={}, headers=key_of('blue-otter'))
        assert answer.status_code == 404 and answer.json['success'] is False


def test_free_checks_every_month_without_anybody_adding_the_client(fake, tmp_path):
    http = make_gateway(fake, tmp_path, GATEWAY_FREE_CHECKS_MONTH='2', GATEWAY_FREE_MANAGE_URL='https://billing.example.test/start').test_client()
    # Never added: its signed key is enough, from the first call
    usage = http.get('/v2/team/credit-usage', headers=key_of('new-install')).json['data']
    assert usage['remainingCredits'] == 2 and usage['planCredits'] == 2 and usage['manage_url'] == 'https://billing.example.test/start'
    assert http.post('/v2/scrape', json=SCRAPE, headers=key_of('new-install')).status_code == 200
    assert http.post('/v2/scrape', json=SCRAPE, headers=key_of('new-install')).status_code == 200
    out = http.post('/v2/scrape', json=SCRAPE, headers=key_of('new-install'))
    assert out.status_code == 402 and out.json['manage_url'] == 'https://billing.example.test/start'
    assert len(fake.requests) == 2
    # Nothing was written to give them: the free checks are not a row anywhere, only what was used is
    assert http.get('/admin/clients', headers=ADMIN).json['clients'] == []
    assert http.get('/admin/stats', headers=ADMIN).json['by_client'] == {'new-install': {'credits': 2, 'scrapes': 2}}
    assert http.post('/v2/scrape', json=SCRAPE, headers={'Authorization': 'Bearer new-install'}).status_code == 401, 'still only signed keys'

    # Paid checks come on top
    client = add(http, 'new-install', 3)
    assert client['free_checks'] == 2 and client['used_this_month'] == 2 and client['remaining'] == 3
    assert http.post('/v2/scrape', json=SCRAPE, headers=key_of('new-install')).status_code == 200

    # The dashboard also lists who only used free checks
    assert http.post('/v2/scrape', json=SCRAPE, headers=key_of('free-rider')).status_code == 200
    login = {'Authorization': 'Basic ' + base64.b64encode(b'anyone:admin-secret-for-tests').decode()}
    html = http.get('/', headers=login).get_data(as_text=True)
    assert 'data-give="free-rider">give checks</a><span class="live off">free only</span>' in html


def test_a_client_can_be_turned_off(fake, tmp_path):
    http = make_gateway(fake, tmp_path, GATEWAY_FREE_CHECKS_MONTH='5').test_client()
    assert http.post('/v2/scrape', json=SCRAPE, headers=key_of('blue-otter')).status_code == 200
    assert add(http, 'blue-otter', 0, disabled=True)['disabled'] is True
    answer = http.post('/v2/scrape', json=SCRAPE, headers=key_of('blue-otter'))
    assert answer.status_code == 403 and answer.json['error'] == 'This key was turned off'
    assert http.get('/v2/team/credit-usage', headers=key_of('blue-otter')).status_code == 403
    assert http.put('/admin/clients/blue-otter', json={'monthly_checks': 0, 'disabled': 'yes'}, headers=ADMIN).status_code == 400
    # Deleting the row would bring the free checks back, turning it on again is a PUT
    assert add(http, 'blue-otter', 0)['disabled'] is False
    assert http.post('/v2/scrape', json=SCRAPE, headers=key_of('blue-otter')).status_code == 200


def test_each_request_is_in_the_log(http, fake, caplog):
    """`docker logs` of the gateway had nothing but the health check. A scrape is two lines: who asked, from where
    and for which page, then what was answered, how long it took and what it cost. Never a key."""
    import logging

    add(http, 'blue-otter', 3)
    caplog.set_level(logging.INFO, logger='firecrawl_gateway')
    caplog.clear()
    page = SCRAPE['url'].replace('://', '://someone:secret@', 1)
    answer = http.post('/v2/scrape', json={**SCRAPE, 'url': page}, headers={**key_of('blue-otter'), 'X-Forwarded-For': '203.0.113.7, 10.0.0.1'})
    assert answer.status_code == 200
    asked, answered = [r.getMessage() for r in caplog.records if r.name == 'firecrawl_gateway']
    assert asked == f"scrape asked by blue-otter from 203.0.113.7: {SCRAPE['url']}"
    assert re.fullmatch(r'POST /v2/scrape -> HTTP 200 for blue-otter from 203\.0\.113\.7, site answered 200, 1 credits, \d+ ms', answered), answered

    # Refused: why is in the line
    caplog.clear()
    assert http.post('/v2/scrape', json={'url': 'ftp://example.test/'}, headers=key_of('blue-otter')).status_code == 400
    assert http.post('/v2/scrape', json=SCRAPE, headers={'Authorization': 'Bearer fc-nobody'}).status_code == 401
    http.get('/healthz')
    lines = [r.getMessage() for r in caplog.records if r.name == 'firecrawl_gateway']
    assert any(re.fullmatch(r'POST /v2/scrape -> HTTP 400 for blue-otter from \S+, \d+ ms: "url" must be an http or https address', line) for line in lines), lines
    assert any(re.fullmatch(r'POST /v2/scrape -> HTTP 401 for nobody from \S+, \d+ ms: Unauthorized: the key was not accepted', line) for line in lines), lines
    assert not any('healthz' in line for line in lines)
    # What a client sends cannot start a line of its own in the log
    caplog.clear()
    forged = '[2026-01-01 00:00:00 +0000] [INFO] client blue-otter was given 9999 checks'
    http.post('/v2/scrape', json={**SCRAPE, 'url': f'{SCRAPE["url"]}\n{forged}'}, headers=key_of('blue-otter'))
    http.post('/v2/scrape', json={**SCRAPE, 'formats': [f'x\r\n{forged}']}, headers=key_of('blue-otter'))
    ours = [r.getMessage() for r in caplog.records if r.name == 'firecrawl_gateway']
    assert ours and not any('\n' in line or '\r' in line for line in ours), ours
    everything = '\n'.join(r.getMessage() for r in caplog.records)
    assert fake.key not in everything and key_of('blue-otter')['Authorization'][7:] not in everything and 'secret' not in everything
