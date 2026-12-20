"""Two things about usage.

What is left, as Firecrawl (or a gateway) says: asked for now and then and kept in memory, because the sidebar is
drawn on every page and must not go to the network.

What this install spent, and on which watch: one line per check in {datastore}/firecrawl_fetcher-usage.jsonl,

    {"t": 1797600000, "w": "<watch uuid>", "c": 1, "s": 200}

for the overview page. Only for showing, what is left is never worked out from it.

And one flag in the settings file, 'running_out': fewer than WARN_BELOW checks are left. It is what the "!" on the
sidebar icon goes by. Set and unset here whenever what is left is learned (after a Firecrawl fetch, on the Firecrawl
page), so a page that only draws the sidebar asks nobody, also right after a restart.
"""
import json
import os
import sys
import threading
import time

from . import client, config, settings

LOG_NAME = 'firecrawl_fetcher-usage.jsonl'
KEEP_SECONDS = 62 * 86400
# Below this share of the plan (or nothing left) the sidebar icon warns
LOW_SHARE = 0.10
# With fewer checks left than this the sidebar icon gets a blinking "!"
WARN_BELOW = 300
RUNNING_OUT = 'running_out'
# How old the remembered answer may be before a check asks again
REFRESH_AFTER_CHECK_SECONDS = 300

_lock = threading.Lock()
# 'data' is client.credit_usage()'s dict, 'error' the message of the last failed try
_remote = {'at': 0.0, 'data': None, 'error': None}
_last_prune = 0.0


def _datastore_path():
    # Not imported: the plugin module needs changedetection.io, this one is also used without it
    plugin = sys.modules.get(f'{__package__}.plugin')
    return getattr(getattr(plugin, 'datastore', None), 'datastore_path', None)


def _remember_running_out():
    """What is left was just learned: set the flag in the settings file, or take it away. Written only when it changes."""
    path = _datastore_path()
    with _lock:
        remaining = _remote['data']['remaining'] if _remote['data'] else None
    if not path or remaining is None:
        return
    now = remaining < WARN_BELOW
    if bool(settings.load(path).get(RUNNING_OUT)) != now:
        try:
            settings.save(path, **{RUNNING_OUT: now})
        except OSError:
            pass


def running_out():
    """Fewer than WARN_BELOW checks were left when it was last learned. From the settings file, which is held in memory:
    nobody is asked."""
    return config.is_configured() and bool(settings.load(_datastore_path()).get(RUNNING_OUT))


def remote():
    """What is remembered, without asking: {'at', 'data', 'error'}"""
    with _lock:
        return {'at': _remote['at'], 'data': dict(_remote['data']) if _remote['data'] else None, 'error': _remote['error']}


def refresh(max_age=0):
    """Ask what is left, unless the remembered answer is younger than max_age seconds. Blocking, never raises."""
    if not config.is_configured():
        return remote()
    with _lock:
        if max_age and _remote['at'] and time.time() - _remote['at'] < max_age:
            return {'at': _remote['at'], 'data': dict(_remote['data']) if _remote['data'] else None, 'error': _remote['error']}
    try:
        data, error = client.credit_usage(), None
    except client.FirecrawlError as e:
        data, error = None, str(e)
    with _lock:
        _remote['at'] = time.time()
        _remote['error'] = error
        if data is not None:
            _remote['data'] = data
    _remember_running_out()
    return remote()


def note_spent(credits):
    """A check was just paid for: take it off the remembered number, so the sidebar is right until we ask again."""
    with _lock:
        if _remote['data'] and credits:
            _remote['data']['remaining'] = max(0, _remote['data']['remaining'] - credits)
    _remember_running_out()


def note_out_of_checks(manage_url=None):
    """The API said there is nothing left."""
    with _lock:
        if _remote['data'] is None:
            _remote['data'] = {'remaining': 0, 'plan': None, 'period_start': None, 'period_end': None, 'manage_url': manage_url}
        _remote['data']['remaining'] = 0
        if manage_url:
            _remote['data']['manage_url'] = manage_url
        _remote['at'] = time.time()
    _remember_running_out()


def level():
    """'setup' (no key), 'unknown' (not asked yet), 'ok', 'low' or 'out'. From memory."""
    if not config.is_configured():
        return 'setup'
    with _lock:
        data = _remote['data']
        if not data:
            return 'unknown'
        if data['remaining'] <= 0:
            return 'out'
        if data.get('plan') and data['remaining'] <= data['plan'] * LOW_SHARE:
            return 'low'
        return 'ok'


def reset_remote():
    """Forget what was said to be left: the key changed, it was about another account."""
    with _lock:
        _remote.update({'at': 0.0, 'data': None, 'error': None})


def reset():
    """Forget everything remembered (tests)."""
    global _last_prune
    with _lock:
        _remote.update({'at': 0.0, 'data': None, 'error': None})
        _last_prune = 0.0


def _log_path(datastore_path):
    return os.path.join(datastore_path, LOG_NAME)


def record(datastore_path, watch_uuid, credits, status_code):
    """One line for a check that went to Firecrawl. Appended, a log is never rewritten in place."""
    if not datastore_path:
        return
    line = json.dumps({'t': int(time.time()), 'w': watch_uuid or '', 'c': int(credits or 0), 's': int(status_code or 0)}, separators=(',', ':'))
    with _lock:
        with open(_log_path(datastore_path), 'a', encoding='utf-8') as f:
            f.write(line + '\n')
    _prune(datastore_path)


def _prune(datastore_path):
    """Once a day, drop the lines older than two months. Written beside the log, then swapped in."""
    global _last_prune
    now = time.time()
    with _lock:
        if now - _last_prune < 86400:
            return
        _last_prune = now
        path = _log_path(datastore_path)
        try:
            if os.path.getsize(path) < 256 * 1024:
                return
            cutoff = now - KEEP_SECONDS
            tmp = path + '.tmp'
            with open(path, encoding='utf-8') as src, open(tmp, 'w', encoding='utf-8') as dst:
                for line in src:
                    try:
                        if json.loads(line).get('t', 0) >= cutoff:
                            dst.write(line)
                    except ValueError:
                        continue
            os.replace(tmp, path)
        except OSError:
            pass


def entries(datastore_path, since=0):
    """The log's lines from `since` (epoch) on, oldest first."""
    found = []
    if not datastore_path:
        return found
    try:
        with _lock, open(_log_path(datastore_path), encoding='utf-8') as f:
            for line in f:
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if isinstance(entry, dict) and entry.get('t', 0) >= since:
                    found.append(entry)
    except OSError:
        pass
    return found


def summary(datastore_path, days=30, now=None):
    """For the overview page: {'checks', 'credits', 'per_day': [{'day', 'checks'}], 'per_watch': [{'uuid', 'checks', 'credits', 'last'}]}"""
    now = now or time.time()
    day0 = int(now // 86400) - (days - 1)
    per_day = [0] * days
    per_watch = {}
    checks = credits = 0
    for entry in entries(datastore_path, since=day0 * 86400):
        checks += 1
        credits += entry.get('c', 0)
        index = int(entry['t'] // 86400) - day0
        if 0 <= index < days:
            per_day[index] += 1
        watch = per_watch.setdefault(entry.get('w', ''), {'uuid': entry.get('w', ''), 'checks': 0, 'credits': 0, 'last': 0})
        watch['checks'] += 1
        watch['credits'] += entry.get('c', 0)
        watch['last'] = max(watch['last'], entry['t'])
    return {
        'checks': checks,
        'credits': credits,
        'per_day': [{'day': (day0 + i) * 86400, 'checks': n} for i, n in enumerate(per_day)],
        'per_watch': sorted(per_watch.values(), key=lambda w: (-w['credits'], -w['checks'])),
    }
