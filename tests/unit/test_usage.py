"""What is left (remembered in memory) and what this install spent (the log). Without changedetection.io."""
import json
import os
import time

from changedetectionio_firecrawl_fetcher import usage


def test_level_follows_what_is_left(firecrawl_env, fake):
    assert usage.level() == 'unknown'
    usage.refresh()
    assert usage.level() == 'ok' and usage.remote()['data']['remaining'] == 640

    fake.remaining = 100
    assert usage.refresh(max_age=300)['data']['remaining'] == 640, 'a young answer is not asked for again'
    usage.refresh()
    assert usage.level() == 'low'

    usage.note_spent(99)
    assert usage.remote()['data']['remaining'] == 1 and usage.level() == 'low'
    usage.note_spent(5)
    assert usage.level() == 'out'

    firecrawl_env.delenv('FIRECRAWL_API_KEY')
    assert usage.level() == 'setup'


def test_out_of_checks_is_remembered_with_its_link(firecrawl_env):
    usage.note_out_of_checks('https://billing.example.test/more')
    assert usage.level() == 'out'
    assert usage.remote()['data']['manage_url'] == 'https://billing.example.test/more'


def test_a_failed_ask_keeps_the_last_number(firecrawl_env, fake):
    usage.refresh()
    firecrawl_env.setenv('FIRECRAWL_API_URL', 'http://127.0.0.1:1')
    remembered = usage.refresh()
    assert remembered['data']['remaining'] == 640
    assert 'could not be reached' in remembered['error']
    assert fake.key not in remembered['error']


def test_log_and_summary(tmp_path):
    usage.reset()
    path = str(tmp_path)
    usage.record(path, 'watch-a', 1, 200)
    usage.record(path, 'watch-a', 1, 200)
    usage.record(path, 'watch-b', 0, 403)
    lines = [json.loads(line) for line in open(os.path.join(path, usage.LOG_NAME))]
    assert [(line['w'], line['c'], line['s']) for line in lines] == [('watch-a', 1, 200), ('watch-a', 1, 200), ('watch-b', 0, 403)]

    summary = usage.summary(path)
    assert summary['checks'] == 3 and summary['credits'] == 2
    assert len(summary['per_day']) == 30 and summary['per_day'][-1]['checks'] == 3
    assert [(w['uuid'], w['checks'], w['credits']) for w in summary['per_watch']] == [('watch-a', 2, 2), ('watch-b', 1, 0)]
    assert usage.summary(str(tmp_path / 'nothing-here'))['checks'] == 0


def test_old_lines_are_dropped(tmp_path):
    usage.reset()
    path = str(tmp_path)
    old = int(time.time()) - usage.KEEP_SECONDS - 86400
    with open(os.path.join(path, usage.LOG_NAME), 'w') as f:
        for _ in range(8000):
            f.write(json.dumps({'t': old, 'w': 'gone', 'c': 1, 's': 200}) + '\n')
        f.write('not json\n')
    usage.record(path, 'watch-a', 1, 200)
    lines = open(os.path.join(path, usage.LOG_NAME)).read().splitlines()
    assert len(lines) == 1 and json.loads(lines[0])['w'] == 'watch-a'
    assert not os.path.exists(os.path.join(path, usage.LOG_NAME + '.tmp'))


def test_running_out_is_a_flag_in_the_settings_file(firecrawl_env, fake, tmp_path, monkeypatch):
    from changedetectionio_firecrawl_fetcher import settings
    monkeypatch.setattr(usage, '_datastore_path', lambda: str(tmp_path))
    file = tmp_path / settings.FILE_NAME
    assert usage.running_out() is False

    usage.refresh()
    assert usage.running_out() is False and not file.exists(), '640 left: nothing to write'

    fake.remaining = 299
    usage.refresh()
    assert usage.running_out() is True and json.loads(file.read_text())['running_out'] is True
    written = file.stat().st_mtime_ns
    usage.note_spent(1)
    assert file.stat().st_mtime_ns == written, 'only written when it changes'

    # Known without asking, also when nothing is remembered any more
    usage.reset_remote()
    settings.reset()
    assert usage.running_out() is True

    fake.remaining = 300
    usage.refresh()
    assert usage.running_out() is False and json.loads(file.read_text())['running_out'] is False
    usage.note_out_of_checks()
    assert usage.running_out() is True

    firecrawl_env.delenv('FIRECRAWL_API_KEY')
    assert usage.running_out() is False, 'no key: the icon says "set up" instead'
