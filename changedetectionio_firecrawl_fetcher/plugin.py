"""What changedetection.io loads: the hooks, and the plugin's two pages."""
import os
import random
import re
import threading
import time

from changedetectionio.plugin_api import hookimpl
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from . import config, usage

PLUGIN_ID = 'firecrawl_fetcher'
# Fetcher names must start with 'html_', this is what is stored in a watch's 'fetch_backend'
FETCHER_NAME = 'html_firecrawl'
FLAME_FILE = 'firecrawl-flame.svg'
README_URL = 'https://github.com/dgtlmoon/changedetection.io-firecrawl-fetcher#readme'

# Set at startup by changedetection.io (inject_datastore_into_plugins)
datastore = None

blueprint = Blueprint(PLUGIN_ID, __name__, template_folder='templates')

# Firecrawl's flame, as they publish it (https://www.firecrawl.dev/brand), placed in the 24x24 box of the sidebar icons.
# The dot is ours: it is drawn when checks are running out.
_FLAME_PATH = ('M166.862 90.7716C155.812 94.0514 147.483 101.471 141.383 109.53C140.073 111.26 137.343 109.96 137.863 107.841C149.543 59.8136 '
               '134.113 19.896 86.0157 0.247269C83.5758 -0.752669 81.0359 1.43719 81.6759 3.99704C103.555 91.8416 11.5294 84.432 23.1588 '
               '184.016C23.3588 185.726 21.4389 186.896 20.039 185.896C15.6792 182.766 10.8095 176.236 7.46963 171.647C6.48968 170.297 4.36978 '
               '170.677 3.9198 172.287C1.25994 181.906 0 190.965 0 199.965C0 234.963 17.9891 265.771 45.2177 283.63C46.7777 284.65 48.7776 '
               '283.19 48.2476 281.4C46.8477 276.7 46.0577 271.74 45.9977 266.611C45.9977 263.461 46.1977 260.241 46.6877 257.241C47.8276 '
               '249.702 50.4475 242.522 54.8473 235.983C69.9365 213.334 100.185 191.455 95.3552 161.747C95.0453 159.867 97.2651 158.627 98.6651 '
               '159.917C119.974 179.386 124.194 205.575 120.694 229.063C120.394 231.103 122.954 232.193 124.244 230.593C127.504 226.513 131.483 '
               '222.933 135.813 220.244C136.893 219.574 138.333 220.084 138.743 221.284C141.153 228.293 144.733 234.873 148.113 241.452C152.152 '
               '249.362 154.302 258.391 153.962 267.951C153.792 272.6 153.022 277.1 151.732 281.38C151.182 283.19 153.162 284.7 154.752 '
               '283.66C182.001 265.801 200 234.993 200 199.975C200 187.806 197.87 175.876 193.84 164.697C185.391 141.248 163.952 123.64 169.372 '
               '93.0815C169.632 91.6216 168.282 90.3517 166.862 90.7716Z')
_DOT = {'low': '#f5a524', 'out': '#e5484d', 'setup': '#8b8d98'}


def sidebar_svg(level):
    dot = f'<circle cx="19.5" cy="4.5" r="4" fill="{_DOT[level]}" stroke="none"/>' if level in _DOT else ''
    # The sidebar gives its outline icons a white stroke and a glow when their page is open. This one is a filled
    # brand mark in its own colour, both would show as white specks around the flame
    return ('<svg class="action-icon action-icon--filled firecrawl-fetcher-icon" viewBox="0 0 24 24" aria-hidden="true" '
            'style="stroke: none; filter: none;">'
            f'<path transform="translate(4.25 1) scale(0.0775)" d="{_FLAME_PATH}" fill="#FA5D19" stroke="none"/>{dot}</svg>')


def _number(n):
    return f'{n:,}'


def _when(epoch):
    return time.strftime('%Y-%m-%d %H:%M', time.localtime(epoch)) if epoch else ''


def _period_end(value):
    """'2027-01-31T23:59:59Z' -> '31 January 2027', or what was sent when it is not a date."""
    from datetime import datetime
    try:
        return datetime.fromisoformat(str(value).replace('Z', '+00:00')).strftime('%-d %B %Y')
    except ValueError:
        return str(value or '')


def _watch_uses_firecrawl(watch):
    backend = watch.get('fetch_backend') or 'system'
    if backend == 'system' and datastore:
        backend = datastore.data['settings']['application'].get('fetch_backend')
    return backend == FETCHER_NAME


def _page_context():
    """What every page of the plugin shows about the account."""
    remote = usage.refresh(max_age=0 if request.args.get('refresh') else 60) if config.is_configured() else usage.remote()
    data = remote['data'] or {}
    plan = data.get('plan')
    remaining = data.get('remaining')
    used_share = None
    if plan and remaining is not None:
        used_share = min(100, max(0, round((plan - remaining) / plan * 100)))
    return {
        'plugin_id': PLUGIN_ID,
        'configured': config.is_configured(),
        'level': usage.level(),
        'remaining': remaining,
        'plan': plan,
        'used': (plan - remaining) if plan and remaining is not None else None,
        'used_share': used_share,
        'period_end': _period_end(data.get('period_end')) if data.get('period_end') else None,
        'manage_url': data.get('manage_url'),
        'remote_error': remote['error'],
        'asked_at': _when(remote['at']),
        'api_url': config.api_url(),
        'is_default_api': config.api_url() == config.DEFAULT_API_URL,
        'masked_key': config.masked_key(),
        'env_vars': config.ENV_VARS,
        'fallback_codes': sorted(config.fallback_status_codes()),
        'country': config.country(),
        'firecrawl_site': config.FIRECRAWL_SITE,
        'signup_url': config.SIGNUP_URL,
        'signup_is_referral': config.SIGNUP_URL != config.FIRECRAWL_SITE,
        'readme_url': README_URL,
        'flame_url': url_for('static_content', group='plugin', filename=FLAME_FILE),
        'number': _number,
    }


@blueprint.route('/')
def overview():
    context = _page_context()
    summary = usage.summary(datastore.datastore_path if datastore else None)
    watches = []
    for row in summary['per_watch']:
        watch = datastore.data['watching'].get(row['uuid']) if datastore else None
        watches.append({'uuid': row['uuid'] if watch else None, 'label': watch.label if watch else 'A watch that was removed',
                        'checks': row['checks'], 'credits': row['credits'], 'last': _when(row['last'])})
    using = sum(1 for w in datastore.data['watching'].values() if _watch_uses_firecrawl(w)) if datastore else 0
    peak = max((d['checks'] for d in summary['per_day']), default=0) or 1
    days = [{'label': time.strftime('%-d %b', time.gmtime(d['day'])), 'checks': d['checks'], 'height': round(d['checks'] / peak * 100)}
            for d in summary['per_day']]
    return render_template(f'{PLUGIN_ID}/overview.html', summary=summary, watches=watches, days=days, using=using, **context)


@blueprint.route('/enable/<string:uuid>', methods=['GET', 'POST'])
def enable(uuid):
    """From the "Enable Firecrawl" link next to a blocked watch: says what it costs, then switches the watch over."""
    watch = datastore.data['watching'].get(uuid) if datastore else None
    if not watch:
        abort(404)
    context = _page_context()
    can_enable = context['configured'] and context['level'] != 'out'
    if request.method == 'POST':
        if not can_enable:
            abort(400)
        watch['fetch_backend'] = FETCHER_NAME
        watch.commit()
        _queue(uuid)
        flash('Firecrawl is now the fetch method of this watch, it is being checked again.')
        return redirect(url_for('watchlist.index'))
    return render_template(f'{PLUGIN_ID}/enable.html', watch=watch, uuid=uuid, can_enable=can_enable,
                           already=_watch_uses_firecrawl(watch), **context)


def _queue(uuid):
    """Check the watch now. The queue is not part of the plugin API, so a change there only costs the immediate recheck."""
    from loguru import logger
    try:
        from changedetectionio import queuedWatchMetaData, worker_pool
        from changedetectionio.flask_app import update_q
        worker_pool.queue_item_async_safe(update_q, queuedWatchMetaData.PrioritizedItem(priority=1, item={'uuid': uuid}))
    except Exception as e:
        logger.warning(f'Firecrawl: watch {uuid} not queued for a recheck: {e}')


@hookimpl
def register_blueprints(datastore):
    if config.is_configured() and not os.getenv('PYTEST_CURRENT_TEST'):
        # Ask once what is left, so the sidebar can warn before the first check. Not all installs at the same second
        timer = threading.Timer(random.uniform(5, 60), usage.refresh)
        timer.daemon = True
        timer.start()
    return {'blueprint': blueprint, 'url_prefix': '/firecrawl'}


@hookimpl
def register_sidebar_items(datastore):
    """Called on every page render: from memory only."""
    level = usage.level()
    data = usage.remote()['data'] or {}
    badge = None
    title = 'Firecrawl - fetch the sites that block other browsers'
    if level == 'setup':
        badge, title = 'set up', 'Firecrawl - not set up yet'
    elif level == 'out':
        badge, title = '0 left', 'Firecrawl - no checks left'
    elif level == 'low':
        badge, title = f"{_number(data['remaining'])} left", f"Firecrawl - only {_number(data['remaining'])} checks left"
    return {
        'label': 'Firecrawl',
        'title': title,
        'endpoint': f'{PLUGIN_ID}.overview',
        'svg': sidebar_svg(level),
        'active_prefix': f'{PLUGIN_ID}.',
        'badge': badge,
    }


@hookimpl
def register_content_fetcher():
    from .fetcher import fetcher
    return (FETCHER_NAME, fetcher)


@hookimpl
def fetcher_status_icon(fetcher_name):
    """The flame next to watches that use Firecrawl, in the watch list."""
    if fetcher_name != FETCHER_NAME:
        return None
    return {'filename': FLAME_FILE, 'alt': 'Firecrawl', 'title': 'Fetched with Firecrawl', 'group': 'plugin', 'style': 'height: 1em;'}


@hookimpl
def plugin_static_path():
    return os.path.join(os.path.dirname(__file__), 'static')


@hookimpl
def select_fetch_backend(watch, datastore, backend_name, failed_fetch, tried):
    """With FIRECRAWL_FALLBACK_STATUS_CODES set: a check that another fetcher got blocked on is retried with Firecrawl."""
    codes = config.fallback_status_codes()
    if not codes or failed_fetch is None or backend_name == FETCHER_NAME or FETCHER_NAME in tried:
        return None
    # Nothing to pay with: leave the attempt to the next fallback in line
    if not config.is_configured() or usage.level() == 'out':
        return None
    if getattr(failed_fetch, 'status_code', None) in codes:
        return {'backend': FETCHER_NAME, 'priority': 10}
    return None


_BLOCKED = re.compile(r'\b(403|429)\b')


@hookimpl
def watch_list_error_actions(watch, datastore, last_error):
    """Next to the error of a watch that a site blocked: a link to switch that watch to Firecrawl.
    Needs a changedetection.io that has this hook, older ones never call it."""
    if not _BLOCKED.search(str(last_error or '')) or _watch_uses_firecrawl(watch):
        return None
    return {
        'label': 'Enable Firecrawl',
        'title': 'Fetch this page through Firecrawl, which gets past most bot protection',
        'endpoint': f'{PLUGIN_ID}.enable',
        'endpoint_args': {'uuid': watch.get('uuid')},
        'icon': {'filename': FLAME_FILE, 'group': 'plugin', 'alt': 'Firecrawl'},
    }
