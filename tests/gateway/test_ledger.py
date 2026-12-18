"""The ledger: what is given, when it runs out, what is spent first and what rolls over."""
import threading
from datetime import datetime

import pytest
from test_gateway import ADMIN, SCRAPE, key_of, make_gateway

import firecrawl_gateway
from firecrawl_gateway import store as ledger

JAN, FEB, MAR, APR = (datetime(2027, month, 10, 12, 0, 0) for month in (1, 2, 3, 4))


@pytest.fixture
def at(monkeypatch):
    """at(moment): the gateway thinks it is that moment"""
    def set_now(moment):
        monkeypatch.setattr(firecrawl_gateway, 'utcnow', lambda: moment)
        # When a client is made
        monkeypatch.setattr(ledger, 'utcnow', lambda: moment)
    return set_now


def scrape(http, name):
    return http.post('/v2/scrape', json=SCRAPE, headers=key_of(name)).status_code


def left(http, name):
    return http.get('/v2/team/credit-usage', headers=key_of(name)).json['data']['remainingCredits']


def grants_of(http, name):
    return {g['reference']: g for g in http.get(f'/admin/clients/{name}/grants', headers=ADMIN).json['grants']}


def test_the_free_checks_are_one_row_a_month_and_do_not_roll_over(fake, tmp_path, at):
    http = make_gateway(fake, tmp_path, GATEWAY_FREE_CHECKS_MONTH='3').test_client()
    at(JAN)
    assert left(http, 'otter') == 3
    assert scrape(http, 'otter') == 200 and scrape(http, 'otter') == 200
    assert left(http, 'otter') == 1
    mine = grants_of(http, 'otter')
    assert list(mine) == ['free:2027-01'], 'asked for many times, given once'
    assert mine['free:2027-01']['amount'] == 3 and mine['free:2027-01']['left'] == 1 and mine['free:2027-01']['expires_at'] == '2027-02-01T00:00:00Z'

    at(FEB)
    assert left(http, 'otter') == 3, 'a new month, the one that was left in January is gone'
    assert list(grants_of(http, 'otter')) == ['free:2027-02']


def test_the_free_grant_is_given_once_to_many_requests_at_the_same_moment(fake, tmp_path):
    app = make_gateway(fake, tmp_path, GATEWAY_FREE_CHECKS_MONTH='5')
    now = ledger.utcnow()
    threads = [threading.Thread(target=lambda: app.store.ensure_grants('otter', now, free_checks=5)) for _ in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert app.store.balance('otter', now) == {'given': 5, 'left': 5}
    # And the database itself refuses the second one
    assert app.store.grant('otter', 5, 'free', f'free:{ledger.period_of(now)}', ledger.period_of(now)) is False


def test_paid_checks_roll_over_one_month_and_the_oldest_are_spent_first(fake, tmp_path, at):
    http = make_gateway(fake, tmp_path).test_client()
    at(JAN)
    assert http.put('/admin/clients/otter', json={'monthly_checks': 3}, headers=ADMIN).status_code == 200
    assert scrape(http, 'otter') == 200
    assert left(http, 'otter') == 2

    at(FEB)
    assert left(http, 'otter') == 5, "February's 3 and the 2 that January left"
    assert scrape(http, 'otter') == 200
    mine = grants_of(http, 'otter')
    assert mine['plan:2027-01']['left'] == 1 and mine['plan:2027-02']['left'] == 3, 'taken from what runs out first'
    assert mine['plan:2027-01']['expires_at'] == '2027-03-01T00:00:00Z' and mine['plan:2027-02']['expires_at'] == '2027-04-01T00:00:00Z'

    at(MAR)
    assert left(http, 'otter') == 6, "March's 3 and February's 3: January's last one ran out"
    assert set(grants_of(http, 'otter')) == {'plan:2027-02', 'plan:2027-03'}


def test_a_month_without_any_request_rolls_over_too(fake, tmp_path, at):
    http = make_gateway(fake, tmp_path).test_client()
    at(JAN)
    http.put('/admin/clients/otter', json={'monthly_checks': 4}, headers=ADMIN)
    assert left(http, 'otter') == 4
    at(MAR)
    assert left(http, 'otter') == 8, "nothing was asked in February, its checks are still there in March. January's are not"
    assert set(grants_of(http, 'otter')) == {'plan:2027-02', 'plan:2027-03'}


def test_no_rolling_over_when_it_is_set_to_one_month(fake, tmp_path, at):
    http = make_gateway(fake, tmp_path, GATEWAY_PAID_CHECKS_LAST_MONTHS='1').test_client()
    at(JAN)
    http.put('/admin/clients/otter', json={'monthly_checks': 4}, headers=ADMIN)
    assert left(http, 'otter') == 4
    at(FEB)
    assert left(http, 'otter') == 4


def test_no_checks_for_the_months_before_the_client_was_made(fake, tmp_path):
    http = make_gateway(fake, tmp_path).test_client()
    http.put('/admin/clients/otter', json={'monthly_checks': 4}, headers=ADMIN)
    assert left(http, 'otter') == 4, 'made this month: nothing rolled over from last month'


def test_free_checks_are_spent_before_paid_ones(fake, tmp_path, at):
    http = make_gateway(fake, tmp_path, GATEWAY_FREE_CHECKS_MONTH='1').test_client()
    at(JAN)
    http.put('/admin/clients/otter', json={'monthly_checks': 2}, headers=ADMIN)
    assert left(http, 'otter') == 3
    assert scrape(http, 'otter') == 200
    mine = grants_of(http, 'otter')
    assert mine['free:2027-01']['left'] == 0 and mine['plan:2027-01']['left'] == 2


def test_a_raised_plan_gives_the_difference_now_and_a_lowered_one_takes_nothing_back(fake, tmp_path, at):
    http = make_gateway(fake, tmp_path).test_client()
    at(JAN)
    http.put('/admin/clients/otter', json={'monthly_checks': 2}, headers=ADMIN)
    assert left(http, 'otter') == 2
    http.put('/admin/clients/otter', json={'monthly_checks': 5}, headers=ADMIN)
    assert left(http, 'otter') == 5
    http.put('/admin/clients/otter', json={'monthly_checks': 5}, headers=ADMIN)
    assert left(http, 'otter') == 5, 'the same number again gives nothing'
    http.put('/admin/clients/otter', json={'monthly_checks': 1}, headers=ADMIN)
    assert left(http, 'otter') == 5
    at(FEB)
    assert left(http, 'otter') == 6, "January's 5 rolled over, February is the first month with 1"


def test_a_top_up_is_given_once_however_often_it_is_sent(fake, tmp_path, at):
    http = make_gateway(fake, tmp_path).test_client()
    at(JAN)
    http.put('/admin/clients/otter', json={'monthly_checks': 0}, headers=ADMIN)
    assert scrape(http, 'otter') == 402
    body = {'amount': 2, 'reference': 'payment-8812', 'comment': 'x' * 200}
    first = http.post('/admin/clients/otter/grants', json=body, headers=ADMIN).json
    assert first['granted'] is True and first['grant']['source'] == 'topup' and first['grant']['expires_at'] == '2027-03-01T00:00:00Z'
    assert first['grant']['comment'] == 'x' * 80, 'a comment is cut to what the column holds'
    again = http.post('/admin/clients/otter/grants', json={**body, 'amount': 999}, headers=ADMIN).json
    assert again['granted'] is False and again['grant']['amount'] == 2
    assert left(http, 'otter') == 2

    forever = http.post('/admin/clients/otter/grants', json={'amount': 1, 'reference': 'goodwill-1', 'months': 0, 'source': 'adjustment'}, headers=ADMIN).json
    assert forever['grant']['expires_at'] is None
    at(APR)
    assert left(http, 'otter') == 1, 'the top-up ran out, what has no end date did not'

    for bad in ({'amount': 0, 'reference': 'a'}, {'amount': -5, 'reference': 'a'}, {'amount': 1}, {'amount': 1, 'reference': 'plan:2027-01'},
                {'amount': 1, 'reference': 'a', 'months': -1}, {'amount': 1, 'reference': 'a', 'source': 'free'}, {'amount': 1, 'reference': 'a', 'comment': 5}):
        assert http.post('/admin/clients/otter/grants', json=bad, headers=ADMIN).status_code == 400, bad
    assert http.post('/admin/clients/otter/grants', json=body).status_code == 401


def test_a_page_that_costs_more_than_is_left_is_written_down_in_full(fake, tmp_path, at):
    app = make_gateway(fake, tmp_path)
    http = app.test_client()
    at(JAN)
    http.put('/admin/clients/otter', json={'monthly_checks': 2}, headers=ADMIN)
    fake.credits_used = 5
    assert scrape(http, 'otter') == 200
    assert left(http, 'otter') == 0
    assert scrape(http, 'otter') == 402
    with app.store.engine.connect() as connection:
        rows = connection.execute(ledger.usages.select().order_by(ledger.usages.c.id)).mappings().all()
    assert [(r['credits'], r['grant_id'] is None) for r in rows] == [(2, False), (3, True)]
    assert len({r['scrape'] for r in rows}) == 1
    stats = http.get('/admin/stats', headers=ADMIN).json
    assert stats['by_client'] == {'otter': {'credits': 5, 'scrapes': 1}}, 'what Firecrawl charged, and one page'


# What goes wrong in billing systems, each one tried here


def test_many_requests_at_once_cannot_spend_more_than_is_left(fake, tmp_path):
    app = make_gateway(fake, tmp_path, GATEWAY_MAX_CONCURRENT_PER_CLIENT='20')
    http = app.test_client()
    http.put('/admin/clients/otter', json={'monthly_checks': 3}, headers=ADMIN)
    fake.delay = 0.5
    statuses = []
    threads = [threading.Thread(target=lambda: statuses.append(scrape(app.test_client(), 'otter'))) for _ in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(statuses) == [200] * 3 + [402] * 9
    assert len(fake.requests) == 3, 'the nine were refused before anything was fetched for them'
    assert left(http, 'otter') == 0


def test_the_last_second_of_a_month_and_the_first_of_the_next(fake, tmp_path, at):
    http = make_gateway(fake, tmp_path, GATEWAY_FREE_CHECKS_MONTH='2', GATEWAY_PAID_CHECKS_LAST_MONTHS='1').test_client()
    at(datetime(2027, 12, 31, 23, 59, 59))
    assert scrape(http, 'otter') == 200
    assert left(http, 'otter') == 1
    assert grants_of(http, 'otter')['free:2027-12']['expires_at'] == '2028-01-01T00:00:00Z'
    at(datetime(2028, 1, 1, 0, 0, 0))
    assert left(http, 'otter') == 2, 'at 00:00:00 the old month is over, also from December to January'
    assert list(grants_of(http, 'otter')) == ['free:2028-01']


def test_a_page_asked_for_before_midnight_and_answered_after_is_taken_from_the_new_month(fake, tmp_path, monkeypatch):
    app = make_gateway(fake, tmp_path, GATEWAY_FREE_CHECKS_MONTH='2')
    moments = iter([datetime(2027, 1, 31, 23, 59, 59)] + [datetime(2027, 2, 1, 0, 0, 5)] * 20)
    monkeypatch.setattr(firecrawl_gateway, 'utcnow', lambda: next(moments))
    assert scrape(app.test_client(), 'otter') == 200
    with app.store.engine.connect() as connection:
        row = connection.execute(ledger.usages.select()).mappings().one()
    assert row['grant_id'] == app.store.get_grant('otter', 'free:2027-02')['id'], 'not written down without a grant'
    assert app.store.balance('otter', datetime(2027, 2, 1, 0, 0, 6)) == {'given': 2, 'left': 1}


def test_what_firecrawl_says_it_charged_cannot_give_checks(fake, tmp_path, at):
    app = make_gateway(fake, tmp_path)
    http = app.test_client()
    at(JAN)
    http.put('/admin/clients/otter', json={'monthly_checks': 10}, headers=ADMIN)
    for said, taken in ((-5, 0), (0, 0), (1.2, 2), (None, 1), ('7', 1), (True, 1)):
        before = left(http, 'otter')
        fake.credits_used = said
        assert scrape(http, 'otter') == 200
        assert before - left(http, 'otter') == taken, f'Firecrawl said {said!r}'


def test_nothing_is_spent_when_firecrawl_fails(fake, tmp_path, at):
    http = make_gateway(fake, tmp_path).test_client()
    at(JAN)
    http.put('/admin/clients/otter', json={'monthly_checks': 2}, headers=ADMIN)
    fake.fail_with = (500, 'broken')
    assert scrape(http, 'otter') == 500
    fake.fail_with = (402, 'the gateway itself has no credits')
    assert scrape(http, 'otter') == 502, 'never told that it ran out because the gateway did'
    fake.fail_with = None
    assert left(http, 'otter') == 2
    assert http.get('/admin/stats', headers=ADMIN).json['fetching_now'] == {}, 'and nothing stays counted as being fetched'


def test_deleting_a_client_and_making_it_again_gives_nothing_twice(fake, tmp_path, at):
    http = make_gateway(fake, tmp_path, GATEWAY_FREE_CHECKS_MONTH='1').test_client()
    at(JAN)
    http.put('/admin/clients/otter', json={'monthly_checks': 2}, headers=ADMIN)
    for _ in range(3):
        assert scrape(http, 'otter') == 200
    assert scrape(http, 'otter') == 402
    assert http.delete('/admin/clients/otter', headers=ADMIN).status_code == 200
    http.put('/admin/clients/otter', json={'monthly_checks': 2}, headers=ADMIN)
    assert left(http, 'otter') == 0 and scrape(http, 'otter') == 402, 'the same month: what was given and spent is still on record'
    at(FEB)
    assert left(http, 'otter') == 3


def test_no_monthly_checks_for_the_time_before_there_was_a_plan(fake, tmp_path, at):
    http = make_gateway(fake, tmp_path, GATEWAY_FREE_CHECKS_MONTH='1').test_client()
    at(JAN)
    http.put('/admin/clients/free-then-paid', json={'monthly_checks': 0}, headers=ADMIN)
    http.put('/admin/clients/off-then-on', json={'monthly_checks': 5}, headers=ADMIN)
    assert left(http, 'off-then-on') == 6
    http.put('/admin/clients/off-then-on', json={'monthly_checks': 5, 'disabled': True}, headers=ADMIN)

    at(MAR)
    http.put('/admin/clients/free-then-paid', json={'monthly_checks': 5}, headers=ADMIN)
    assert left(http, 'free-then-paid') == 6, "March's 5 and the free one: February was not paid for, nothing rolls over from it"
    http.put('/admin/clients/off-then-on', json={'monthly_checks': 5}, headers=ADMIN)
    assert left(http, 'off-then-on') == 6, 'turned off in February: no checks for it afterwards'

    at(APR)
    assert left(http, 'free-then-paid') == 11 and left(http, 'off-then-on') == 11, "from then on it rolls over as for anybody"


def test_the_same_raise_sent_twice_at_the_same_moment_is_given_once(fake, tmp_path):
    app = make_gateway(fake, tmp_path)
    http = app.test_client()
    http.put('/admin/clients/otter', json={'monthly_checks': 2}, headers=ADMIN)
    assert left(http, 'otter') == 2
    threads = [threading.Thread(target=lambda: app.test_client().put('/admin/clients/otter', json={'monthly_checks': 9}, headers=ADMIN)) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert left(http, 'otter') == 9
    # Down and up again does not give it a second time either
    http.put('/admin/clients/otter', json={'monthly_checks': 1}, headers=ADMIN)
    http.put('/admin/clients/otter', json={'monthly_checks': 9}, headers=ADMIN)
    assert left(http, 'otter') == 9


def test_a_top_up_for_a_name_that_is_not_a_client_is_refused(fake, tmp_path):
    http = make_gateway(fake, tmp_path, GATEWAY_FREE_CHECKS_MONTH='1').test_client()
    answer = http.post('/admin/clients/ottre/grants', json={'amount': 500, 'reference': 'payment-1'}, headers=ADMIN)
    assert answer.status_code == 404, 'a typo in the name must not look like it worked'
    for too_much in (100_000_001, 10 ** 30):
        http.put('/admin/clients/otter', json={'monthly_checks': 1}, headers=ADMIN)
        assert http.post('/admin/clients/otter/grants', json={'amount': too_much, 'reference': 'payment-2'}, headers=ADMIN).status_code == 400
        assert http.put('/admin/clients/otter', json={'monthly_checks': too_much}, headers=ADMIN).status_code == 400


def test_one_clients_checks_are_not_anothers(fake, tmp_path, at):
    http = make_gateway(fake, tmp_path).test_client()
    at(JAN)
    http.put('/admin/clients/otter', json={'monthly_checks': 1}, headers=ADMIN)
    http.put('/admin/clients/otter-2', json={'monthly_checks': 4}, headers=ADMIN)
    # The same reference for two clients is two grants
    for name in ('otter', 'otter-2'):
        assert http.post(f'/admin/clients/{name}/grants', json={'amount': 1, 'reference': 'payment-1'}, headers=ADMIN).json['granted'] is True
    assert scrape(http, 'otter') == 200 and scrape(http, 'otter') == 200 and scrape(http, 'otter') == 402
    assert left(http, 'otter-2') == 5


def test_whatever_happens_no_grant_is_spent_past_what_it_gave(fake, tmp_path):
    """Two years of made-up months for a few clients, then the books are checked row by row."""
    import random
    random.seed(20270101)
    app = make_gateway(fake, tmp_path)
    st = app.store
    names = ['a', 'b', 'c']
    plan = {'a': 30, 'b': 0, 'c': 7}
    spent = dict.fromkeys(names, 0)
    for month in range(24):
        for day in (1, 9, 17, 28):
            now = ledger.add_months(datetime(2027, 1, 1), month).replace(day=day, hour=random.randint(0, 23))
            for name in names:
                if random.random() < 0.15:
                    plan[name] = random.choice([0, 5, 30, 60])
                st.ensure_grants(name, now, free_checks=3, monthly_checks=plan[name], since=datetime(2027, 1, 1), paid_months=random.choice([1, 2, 3]))
                if random.random() < 0.2:
                    st.grant(name, random.randint(1, 20), 'topup', f'pay-{month}-{day}', ledger.period_of(now), ledger.add_months(ledger.month_of(now)[0], 2))
                for _ in range(random.randint(0, 25)):
                    before = st.balance(name, now)['left']
                    if before <= 0:
                        break
                    cost = random.choice([0, 1, 1, 1, 2, 5])
                    st.spend(name, cost, now=now)
                    spent[name] += cost
                    assert st.balance(name, now)['left'] == max(0, before - cost)
    with st.engine.connect() as connection:
        grants = {g['id']: g for g in connection.execute(ledger.grants.select()).mappings()}
        usages = connection.execute(ledger.usages.select()).mappings().all()
    taken = {}
    for u in usages:
        if u['grant_id'] is not None:
            g = grants[u['grant_id']]
            assert g['client_id'] == u['client_id'], "taken from another client's grant"
            assert g['expires_at'] is None or u['at'] < g['expires_at'], 'taken from a grant that had run out'
            taken[g['id']] = taken.get(g['id'], 0) + u['credits']
    assert taken and all(0 < amount <= grants[g]['amount'] for g, amount in taken.items()), 'a grant was spent past what it gave'
    for name in names:
        assert sum(u['credits'] for u in usages if u['client_id'] == st.client_id(name)) == spent[name], 'every credit that was spent is on record, once'
    assert len({(g['client_id'], g['reference']) for g in grants.values()}) == len(grants)


def test_checks_are_given_on_the_dashboard(fake, tmp_path, at):
    import base64
    import re
    http = make_gateway(fake, tmp_path).test_client()
    at(JAN)
    login = {'Authorization': 'Basic ' + base64.b64encode(b'anyone:admin-secret-for-tests').decode()}
    page = http.get('/', headers=login).get_data(as_text=True)
    token = re.search(r'name="token" value="([0-9a-f]{64})"', page).group(1)
    reference = re.search(r'name="reference" value="(dashboard:[0-9a-f]{32})"', page).group(1)
    form = {'token': token, 'reference': reference, 'name': 'new-otter', 'amount': '25', 'months': '0', 'comment': 'sorry for the outage'}

    assert http.post('/grant', data=form).status_code == 401, 'not without the password'
    assert http.post('/grant', data={**form, 'token': 'f' * 64}, headers=login).status_code == 400, "not from a form on somebody else's page"
    assert http.get('/admin/clients', headers=ADMIN).json['clients'] == []

    answer = http.post('/grant', data=form, headers=login)
    assert answer.status_code == 303 and 'done=new-otter+was+given+25+checks' in answer.headers['Location']
    assert 'new-otter was given 25 checks' in http.get(answer.headers['Location'], headers=login).get_data(as_text=True)
    assert left(http, 'new-otter') == 25, 'the client was made, its key works'
    mine = grants_of(http, 'new-otter')[reference]
    assert mine['source'] == 'adjustment' and mine['comment'] == 'sorry for the outage' and mine['expires_at'] is None

    # The back button, a double click, a reload of the form
    again = http.post('/grant', data=form, headers=login)
    assert 'already+has+these' in again.headers['Location'] and left(http, 'new-otter') == 25

    for bad in ({'amount': '0'}, {'amount': 'lots'}, {'amount': '100000001'}, {'name': 'bad name'}, {'name': ''}, {'months': '-1'}, {'reference': 'plan:2027-01'}):
        answer = http.post('/grant', data={**form, 'reference': 'dashboard:' + 'a' * 32, **bad}, headers=login)
        assert answer.status_code == 303 and 'error=' in answer.headers['Location'], bad
    assert left(http, 'new-otter') == 25
    assert '<b>hello</b>' not in http.get('/?done=<b>hello</b>', headers=login).get_data(as_text=True), 'what is shown back is escaped'


def test_every_fetch_that_fails_is_in_the_fetch_error_log(fake, tmp_path, at, monkeypatch):
    import base64

    import requests
    app = make_gateway(fake, tmp_path)
    http = app.test_client()
    at(JAN)
    http.put('/admin/clients/otter', json={'monthly_checks': 9}, headers=ADMIN)

    fake.fail_with = (500, f'broken, and the key is {fake.key}')
    assert scrape(http, 'otter') == 500
    fake.fail_with = (402, 'Insufficient credits')
    assert scrape(http, 'otter') == 502
    fake.fail_with = None

    real_post = requests.post
    for error in (requests.ReadTimeout('no answer'), requests.ConnectTimeout('no connection'), requests.ConnectionError('refused')):
        def post(*args, _error=error, **kwargs):
            raise _error
        monkeypatch.setattr(requests, 'post', post)
        assert scrape(http, 'otter') == 502
    monkeypatch.setattr(requests, 'post', real_post)
    assert scrape(http, 'otter') == 200, 'a page that arrived is not in the log'

    rows = http.get('/admin/fetch-errors', headers=ADMIN).json['fetch_errors']
    assert [(r['kind'], r['maybe_charged'], r['upstream_status']) for r in reversed(rows)] == [
        ('upstream_error', False, 500), ('gateway_refused', False, 402),
        ('timeout', True, None), ('timeout', False, None), ('unreachable', False, None)]
    assert all(r['client'] == 'otter' and r['url'] == SCRAPE['url'] and r['provider'] == 'firecrawl' for r in rows)
    assert fake.key not in str(rows) and '[key]' in rows[-1]['message'], 'the real key is never written to the log'
    assert left(http, 'otter') == 8, 'none of the five cost the client anything'

    only = http.get('/admin/fetch-errors?maybe_charged=1', headers=ADMIN).json['fetch_errors']
    assert [r['kind'] for r in only] == ['timeout']
    assert http.get('/admin/fetch-errors').status_code == 401
    assert http.get('/admin/stats', headers=ADMIN).json['fetch_errors_this_month'] == {
        'by_kind': {'upstream_error': 1, 'gateway_refused': 1, 'timeout': 2, 'unreachable': 1}, 'maybe_charged': 1}

    login = {'Authorization': 'Basic ' + base64.b64encode(b'anyone:admin-secret-for-tests').decode()}
    page = http.get('/', headers=login).get_data(as_text=True)
    assert 'maybe charged</span>' in page and '1 fetch this month: sent to Firecrawl and no answer came back' in page


def test_the_fetch_error_log_forgets_after_three_months_and_never_breaks_a_request(fake, tmp_path, monkeypatch):
    from datetime import timedelta
    app = make_gateway(fake, tmp_path)
    now = ledger.utcnow()
    monkeypatch.setattr(ledger, 'utcnow', lambda: now - timedelta(days=120))
    app.store.log_fetch_error('otter', 'timeout')
    monkeypatch.setattr(ledger, 'utcnow', lambda: now)
    app.store.log_fetch_error('otter', 'unreachable')
    assert [r['kind'] for r in app.store.fetch_errors()] == ['unreachable']
    # A database that is gone while the log is written
    monkeypatch.setattr(app.store, 'engine', None)
    app.store.log_fetch_error('otter', 'timeout')


def test_a_grant_is_taken_back_after_a_refund(fake, tmp_path, at):
    import base64
    import re
    http = make_gateway(fake, tmp_path).test_client()
    at(JAN)
    http.put('/admin/clients/otter', json={'monthly_checks': 2}, headers=ADMIN)
    http.put('/admin/clients/fox', json={'monthly_checks': 2}, headers=ADMIN)
    bought = http.post('/admin/clients/otter/grants', json={'amount': 10, 'reference': 'payment-1', 'months': 0}, headers=ADMIN).json['grant']['id']
    # Monthly checks run out first: three scrapes take 2 of those and 1 of what was bought
    for _ in range(3):
        assert scrape(http, 'otter') == 200
    assert left(http, 'otter') == 9

    assert http.delete(f'/admin/clients/otter/grants/{bought}').status_code == 401
    assert http.delete(f'/admin/clients/fox/grants/{bought}', headers=ADMIN).status_code == 404, "not through another client's name"
    answer = http.delete(f'/admin/clients/otter/grants/{bought}', json={'comment': 'refunded, order 77'}, headers=ADMIN).json
    assert answer['credits_taken_back'] == 9 and answer['left'] == 0
    assert scrape(http, 'otter') == 402
    assert http.delete(f'/admin/clients/otter/grants/{bought}', headers=ADMIN).status_code == 404, 'once'

    listed = http.get('/admin/clients/otter/grants', headers=ADMIN).json
    assert 'payment-1' not in [g['reference'] for g in listed['grants']]
    assert [(c['reference'], c['amount'], c['credits'], c['comment']) for c in listed['cancelled']] == [('payment-1', 10, 9, 'refunded, order 77')]
    # The one check that was spent from it is still on record as spent, and the reference stays used
    assert http.get('/admin/stats', headers=ADMIN).json['by_client']['otter'] == {'credits': 3, 'scrapes': 3}
    assert http.post('/admin/clients/otter/grants', json={'amount': 10, 'reference': 'payment-1'}, headers=ADMIN).json['granted'] is False
    at(FEB)
    assert left(http, 'otter') == 2, "next month's own checks are there as always"

    # The same on the dashboard: the client's page has a button for each grant
    login = {'Authorization': 'Basic ' + base64.b64encode(b'anyone:admin-secret-for-tests').decode()}
    assert '/client/otter' in http.get('/', headers=login).get_data(as_text=True)
    page = http.get('/client/otter', headers=login).get_data(as_text=True)
    assert 'refunded, order 77' in page and http.get('/client/otter').status_code == 401 and http.get('/client/nobody', headers=login).status_code == 404
    token = re.search(r'name="token" value="([0-9a-f]{64})"', page).group(1)
    # Listed in the order they are spent: January's monthly checks (used up) and then February's
    plan = re.findall(r'name="grant_id" value="(\d+)"', page)[-1]
    assert http.post('/client/otter/cancel-grant', data={'grant_id': plan, 'token': 'f' * 64}, headers=login).status_code == 400
    assert http.post('/client/otter/cancel-grant', data={'grant_id': plan, 'token': token}).status_code == 401
    done = http.post('/client/otter/cancel-grant', data={'grant_id': plan, 'token': token, 'comment': 'chargeback'}, headers=login)
    assert done.status_code == 303 and 'done=Cancelled' in done.headers['Location'] and left(http, 'otter') == 0
    again = http.post('/client/otter/cancel-grant', data={'grant_id': plan, 'token': token}, headers=login)
    assert 'error=' in again.headers['Location']
    assert left(http, 'fox') == 4, "nobody else's: January's that rolled over and February's"


def test_the_database_itself_refuses_rows_that_point_at_nothing(fake, tmp_path):
    """Foreign keys, on MySQL and on SQLite: the ledger cannot hold a row for a client or a grant that is not there,
    and nothing that a row points at can be deleted."""
    from sqlalchemy.exc import IntegrityError
    app = make_gateway(fake, tmp_path)
    st, now = app.store, ledger.utcnow()
    st.grant('otter', 5, 'topup', 'payment-1', ledger.period_of(now))
    st.spend('otter', 1, now=now)
    grant_id, client_id = st.get_grant('otter', 'payment-1')['id'], st.client_id('otter')
    attempts = (
        ledger.usages.insert().values(client_id=999999, scrape='x', at=now, credits=1),
        ledger.usages.insert().values(client_id=client_id, grant_id=999999, scrape='x', at=now, credits=1),
        ledger.grants.insert().values(client_id=999999, amount=1, source='topup', reference='r', period='2027-01', created_at=now),
        ledger.cancelled.insert().values(grant_id=999999, client_id=client_id, at=now, credits=0),
        ledger.fetch_errors.insert().values(client_id=999999, at=now, kind='timeout', provider='firecrawl', maybe_charged=False),
        ledger.grants.delete().where(ledger.grants.c.id == grant_id),
        ledger.clients.delete().where(ledger.clients.c.id == client_id),
    )
    for statement in attempts:
        with pytest.raises(IntegrityError):
            with st.engine.begin() as connection:
                connection.execute(statement)
    assert st.balance('otter', now) == {'given': 5, 'left': 4}


def test_what_a_request_asks_the_database_is_answered_from_an_index(fake, tmp_path):
    """The usages table gets tall. On MySQL: neither question that every request asks reads the table from end to end."""
    app = make_gateway(fake, tmp_path)
    st, now = app.store, ledger.utcnow()
    if st.engine.dialect.name != 'mysql':
        pytest.skip('EXPLAIN is read for MySQL only')
    from sqlalchemy import text
    for n in range(40):
        st.grant(f'c{n % 4}', 50, 'topup', f'p{n}', ledger.period_of(now))
        st.spend(f'c{n % 4}', 3, now=now)
    client_id, grant_id = st.client_id('c1'), st.get_grant('c1', 'p1')['id']
    questions = {
        'open grants of a client': f"SELECT * FROM firecrawl_gateway_credit_grants WHERE client_id = {client_id} AND (expires_at IS NULL OR expires_at > NOW())",
        'spent from a grant': f"SELECT grant_id, SUM(credits) FROM firecrawl_gateway_credit_usages WHERE grant_id IN ({grant_id}) GROUP BY grant_id",
        'usage of a client in a period': f"SELECT SUM(credits) FROM firecrawl_gateway_credit_usages WHERE client_id = {client_id} AND at >= '2020-01-01' AND at < '2099-01-01'",
    }
    with st.engine.connect() as connection:
        for what, sql in questions.items():
            plan = connection.execute(text('EXPLAIN ' + sql)).mappings().all()
            assert all(row['key'] for row in plan), f'{what}: no index used, {plan}'
            assert all(row['type'] != 'ALL' for row in plan), f'{what}: reads the whole table, {plan}'
