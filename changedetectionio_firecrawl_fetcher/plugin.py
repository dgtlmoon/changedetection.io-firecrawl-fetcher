"""What changedetection.io loads: the hooks, and the plugin's two pages."""
import os
import random
import re
import threading
import time

from changedetectionio.plugin_api import hookimpl
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from . import client, config, hosts, i18n, settings, usage
from .i18n import _, ngettext

PLUGIN_ID = 'firecrawl_fetcher'
# Fetcher names must start with 'html_', this is what is stored in a watch's 'fetch_backend'
FETCHER_NAME = 'html_firecrawl'
# The group for watches that were switched automatically, see add_to_group()
GROUP_NAME = 'Firecrawl'
FLAME_FILE = 'firecrawl-flame.svg'
# Built from styles/scss, see styles/package.json
STYLES_FILE = 'firecrawl-fetcher.css'
README_URL = 'https://github.com/dgtlmoon/changedetection.io-firecrawl-fetcher#readme'

# Set at startup by changedetection.io (inject_datastore_into_plugins)
datastore = None

blueprint = Blueprint(PLUGIN_ID, __name__, template_folder='templates')


@blueprint.context_processor
def _translations():
    """On the plugin's own pages `_()` asks the plugin's catalog first, then changedetection.io's (i18n.py). It gives a
    plain string as the app's `_()` does, so base.html around the page is drawn as on every other page."""
    return {'_': _}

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


# Checks are running out: a red bubble with "!" in the place of the dot. That it blinks is in the stylesheet
# (styles/scss/_sidebar.scss)
_WARN = ('<g class="firecrawl-fetcher-warn"><circle cx="20" cy="4" r="5.5" fill="#e5484d" stroke="none"/>'
         '<rect x="19.2" y="0.8" width="1.6" height="4.3" rx="0.8" fill="#fff" stroke="none"/>'
         '<rect x="19.2" y="5.9" width="1.6" height="1.6" rx="0.8" fill="#fff" stroke="none"/></g>')


def sidebar_svg(level, warn=False):
    dot = _WARN if warn else f'<circle cx="20" cy="3.5" r="4" fill="{_DOT[level]}" stroke="none"/>' if level in _DOT else ''
    # A red "!" on an orange flame is hard to make out: the flame goes grey under it
    flame = '#999' if warn else '#FA5D19'
    # The sidebar gives its outline icons a white stroke and a glow when their page is open. This one is a filled
    # brand mark in its own colour, both would show as white specks around the flame
    return ('<svg class="action-icon action-icon--filled firecrawl-fetcher-icon" viewBox="0 0 24 24" aria-hidden="true" '
            'style="stroke: none; filter: none; overflow: visible;">'
            # The flame is narrow: as tall as the box it was 4px smaller than the icons around it. It is drawn a little
            # over the top and bottom of the box, which is as wide as theirs then
            f'<path transform="translate(2.55 -1.4) scale(0.0945)" d="{_FLAME_PATH}" fill="{flame}" stroke="none"/>{dot}</svg>')


def _number(n):
    return f'{n:,}'


def _when(epoch):
    return time.strftime('%Y-%m-%d %H:%M', time.localtime(epoch)) if epoch else ''


def _day(epoch, format):
    """A day of the usage log (they are UTC days) as a date in the language of the page: 'full' is
    "Sunday, 20 December 2026" or "Sonntag, 20. Dezember 2026", Babel knows how each language writes it."""
    from datetime import datetime, timezone

    from babel.dates import format_date
    day = datetime.fromtimestamp(epoch, tz=timezone.utc).date()
    try:
        return format_date(day, format=format, locale=i18n.locale() or 'en_GB')
    except Exception:
        return format_date(day, format=format, locale='en_GB')


def _period_end(value):
    """'2027-01-31T23:59:59Z' -> '31 January 2027' as the language of the page writes it, or what was sent when it is not a date."""
    from datetime import datetime
    try:
        return _day(datetime.fromisoformat(str(value).replace('Z', '+00:00')).timestamp(), 'long')
    except ValueError:
        return str(value or '')


def _watch_uses_firecrawl(watch):
    backend = watch.get('fetch_backend') or 'system'
    if backend == 'system' and datastore:
        backend = datastore.data['settings']['application'].get('fetch_backend')
    return backend == FETCHER_NAME


def plugin_version():
    """The installed version of this plugin, '' when it runs from a folder that was never installed."""
    from importlib.metadata import PackageNotFoundError, version
    try:
        return version('changedetection.io-firecrawl-fetcher')
    except PackageNotFoundError:
        return ''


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
        'plugin_version': plugin_version(),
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
        'env_vars': [(name, _(what, url=config.DEFAULT_API_URL), needed) for name, what, needed in config.ENV_VARS],
        'fallback_codes': sorted(fallback_codes()),
        'fallback_from_env': bool(config.fallback_status_codes()),
        'country': config.country(),
        'page_country': config.page_country(),
        'env_country': config.env_country(),
        'countries': countries(),
        'firecrawl_site': config.FIRECRAWL_SITE,
        'signup_url': config.signup_url(),
            # Said on the page only when it shows such a link
        'signup_is_referral': config.signup_url() != config.FIRECRAWL_SITE
                              and (config.is_default_api() or not config.is_configured() or config.is_gateway_install()),
        # An install that was given a gateway can enter a Firecrawl key of its own, for more checks
        'gateway_install': config.is_gateway_install(),
        'own_key_set': bool(config.own_key()),
        'readme_url': README_URL,
        # The watch list, only the watches that are fetched with Firecrawl
        'watches_url': url_for('watchlist.index', browser=FETCHER_NAME),
        'flame_url': url_for('static_content', group='plugin', filename=FLAME_FILE),
        'number': _number,
    }


def fallback_codes():
    """The status codes after which a check of another fetch method is tried again with Firecrawl. Off until asked
    for: by the switch on the Firecrawl page (403, or the codes of FIRECRAWL_FALLBACK_STATUS_CODES), and until
    that switch was ever saved by the environment variable alone."""
    switch = settings.load(datastore.datastore_path if datastore else None).get('auto_when_blocked')
    from_env = config.fallback_status_codes()
    if switch is None:
        return from_env
    return (from_env or {403}) if switch else set()


def add_to_group():
    """Is a watch that is switched automatically also put in the "Firecrawl" group? On for who switches the automatic
    switch on from now on. Where that was already on before this setting existed, nothing changes until it is saved."""
    saved = settings.load(datastore.datastore_path if datastore else None).get('add_to_group')
    return not fallback_codes() if saved is None else bool(saved)


def use_product_data():
    """The switch on the Firecrawl page: ask Firecrawl for its product data too, and use its price and stock for a
    restock watch whose page says neither itself. On until switched off."""
    return bool(settings.load(datastore.datastore_path if datastore else None).get('use_product_data', True))


@hookimpl
def get_itemprop_availability_override(fetcher_name, fetcher_instance):
    """changedetection.io found no price or stock in the page's own data (Amazon has none): what Firecrawl read of
    the product in the same fetch. Only for a page that Firecrawl fetched."""
    if fetcher_name != FETCHER_NAME or not use_product_data():
        return None
    found = client.price_of(getattr(fetcher_instance, 'product', None))
    if found:
        from loguru import logger
        logger.debug(f"Firecrawl product data used for the price: {found}")
    return found


# In Babel's list of territories and not a country that Firecrawl can be asked for: groups of countries, parts of one,
# and codes that are not in ISO 3166-1
_NOT_COUNTRIES = frozenset(('AC', 'CP', 'CQ', 'DG', 'EA', 'EU', 'EZ', 'IC', 'QO', 'TA', 'UN', 'XA', 'XB', 'XK', 'ZZ'))
_countries = {}


def countries():
    """'IT' -> 'Italy' for every ISO 3166-1 country, by name: what "Firecrawl country" offers. The names are Babel's,
    which changedetection.io comes with, in the language of the page ('IT' -> 'Italien')."""
    language = i18n.locale() or 'en'
    if language not in _countries:
        from babel import Locale
        try:
            territories = Locale.parse(language).territories
        except Exception:
            territories = Locale('en').territories
        names = {code: name for code, name in territories.items()
                 if len(code) == 2 and code.isalpha() and code not in _NOT_COUNTRIES}
        # "Åland Islands" is with the A's and not after Zimbabwe
        import unicodedata

        def without_accents(item):
            return ''.join(c for c in unicodedata.normalize('NFKD', item[1]) if not unicodedata.combining(c)).casefold()
        _countries[language] = dict(sorted(names.items(), key=without_accents))
    return _countries[language]


def country_of(typed):
    """What was typed or picked in "Firecrawl country" -> 'IT'. As the list has it, "Italy (IT)", or only the name or
    the code, in any case. None when it is not a country of the list."""
    typed = (typed or '').strip()
    picked = re.search(r'\(([A-Za-z]{2})\)$', typed)
    code = (picked.group(1) if picked else typed).upper()
    if code in countries():
        return code
    return next((code for code, name in countries().items() if name.casefold() == typed.casefold()), None)


@blueprint.route('/settings', methods=['POST'])
def save_settings():
    if not datastore:
        abort(503)
    typed = (request.form.get('country') or '').strip()
    country = country_of(typed)
    if typed and not country:
        flash(_('That country is not in the list. Nothing was saved.'), 'error')
        return redirect(url_for(f'{PLUGIN_ID}.overview'))
    settings.save(datastore.datastore_path, auto_when_blocked=bool(request.form.get('auto_when_blocked')),
                  add_to_group=bool(request.form.get('add_to_group')),
                  use_product_data=bool(request.form.get('use_product_data')), country=country or '')
    # Sentences of their own, each one whole for a translator
    said = [_('Firecrawl now takes over when a site answers 403, and a watch it gets the page for is switched to it.') if fallback_codes()
            else _('Firecrawl is only used by the watches that have it as their fetch method.')]
    if fallback_codes() and add_to_group():
        said.append(_('It is also added to the "%(group)s" group.', group=GROUP_NAME))
    if use_product_data():
        said.append(_('Its price is used when a page has none.'))
    if config.country():
        said.append(_('Pages are fetched from %(country)s.', country=countries().get(config.country(), config.country())))
    flash(' '.join(said))
    return redirect(url_for(f'{PLUGIN_ID}.overview'))


def _key_changed():
    """Another key, so another account: what was remembered about the old one is wrong now."""
    usage.reset_remote()
    usage.refresh()


@blueprint.route('/own-key', methods=['POST'])
def save_own_key():
    """A gateway install enters a Firecrawl key of its own: its checks go to Firecrawl with that key from then on.
    The key is asked about at Firecrawl first, one that is refused is not saved. It is never shown again."""
    if not datastore:
        abort(503)
    if not config.is_gateway_install():
        abort(404)
    key = (request.form.get('api_key') or '').strip()
    if not config.KEY_FORMAT.fullmatch(key):
        flash(_('That does not look like a Firecrawl key, they start with "fc-". Nothing was saved.'), 'error')
        return redirect(url_for(f'{PLUGIN_ID}.overview'))
    try:
        client.credit_usage(key=key)
    except client.FirecrawlError as e:
        refused = e.status_code in (401, 403)
        flash((_('Firecrawl does not know that key. Nothing was saved.') if refused
               else _('The key could not be checked with Firecrawl, nothing was saved. %(why)s', why=str(e).replace(key, '[key]'))), 'error')
        return redirect(url_for(f'{PLUGIN_ID}.overview'))
    settings.save(datastore.datastore_path, own_api_key=key)
    _key_changed()
    flash(_('Your Firecrawl key is saved. Checks now go to your own Firecrawl account.'))
    return redirect(url_for(f'{PLUGIN_ID}.overview'))


@blueprint.route('/own-key/remove', methods=['POST'])
def remove_own_key():
    if not datastore:
        abort(503)
    if not config.is_gateway_install():
        abort(404)
    settings.save(datastore.datastore_path, own_api_key='')
    _key_changed()
    flash(_('Your Firecrawl key was removed. Checks are back on the ones that come with this install.'))
    return redirect(url_for(f'{PLUGIN_ID}.overview'))


@blueprint.route('/')
def overview():
    context = _page_context()
    summary = usage.summary(datastore.datastore_path if datastore else None)
    watches = []
    for row in summary['per_watch']:
        watch = datastore.data['watching'].get(row['uuid']) if datastore else None
        watches.append({'uuid': row['uuid'] if watch else None, 'label': watch.label if watch else _('A watch that was removed'),
                        'checks': row['checks'], 'credits': row['credits'], 'last': _when(row['last'])})
    using = sum(1 for w in datastore.data['watching'].values() if _watch_uses_firecrawl(w)) if datastore else 0
    peak = max((d['checks'] for d in summary['per_day']), default=0) or 1
    days = [{'label': _day(d['day'], 'd MMM'), 'checks': d['checks'], 'height': round(d['checks'] / peak * 100),
             # What the tip over the bar says: the whole date in the language of the page, and how many
             'tip': ngettext('%(day)s: %(num)s check', '%(day)s: %(num)s checks', d['checks'], day=_day(d['day'], 'full'))}
            for d in summary['per_day']]
    switched = []
    for entry in reversed(settings.load(datastore.datastore_path if datastore else None).get('switched') or []):
        watch = datastore.data['watching'].get(entry.get('uuid'))
        # Only while it still is on Firecrawl: changed by hand since, it is no longer ours to show
        if watch and _watch_uses_firecrawl(watch):
            switched.append({'uuid': entry['uuid'], 'label': watch.label, 'when': _when(entry.get('at')), 'was': entry.get('was'),
                             'status_code': entry.get('status_code')})
    # firecrawl-hosts.txt: each pattern, and how many watches it sends to Firecrawl
    path = datastore.datastore_path if datastore else None
    always = {pattern: 0 for pattern in hosts.patterns(path)}
    if always:
        for w in datastore.data['watching'].values():
            pattern = hosts.matching(w.get('url'), path)
            if pattern:
                always[pattern] += 1
    return render_template(f'{PLUGIN_ID}/overview.html', summary=summary, watches=watches, days=days, using=using, switched=switched,
                           use_product_data=use_product_data(), add_to_group=add_to_group(), group_name=GROUP_NAME, always=always, hosts_file=hosts.FILE_NAME, **context)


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
    title = _('Firecrawl - for tough to fetch web-pages')
    if level == 'setup':
        badge, title = _('set up'), _('Firecrawl - not set up yet')
    elif level == 'out':
        badge, title = _('%(number)s left', number=0), _('Firecrawl - no checks left')
    elif level == 'low':
        badge, title = _('%(number)s left', number=_number(data['remaining'])), _('Firecrawl - only %(number)s checks left', number=_number(data['remaining']))
    # From the flag in the settings file: known without asking, also when nothing was asked since the start
    warn = level != 'setup' and usage.running_out()
    if warn and not badge:
        left = data.get('remaining')
        badge = _('%(number)s left', number=_number(left)) if left is not None else _('low')
        title = (_('Firecrawl - only %(number)s checks left', number=_number(left)) if left is not None
                 else _('Firecrawl - fewer than %(number)s checks left', number=usage.WARN_BELOW))
    return {
        'label': 'Firecrawl',
        'title': title,
        'endpoint': f'{PLUGIN_ID}.overview',
        'svg': sidebar_svg(level, warn=warn),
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
    return {'filename': FLAME_FILE, 'alt': 'Firecrawl', 'title': _('Fetched with Firecrawl'), 'group': 'plugin'}


@hookimpl
def register_mcp_tools():
    """firecrawl_status and firecrawl_usage, see mcp_tools.py. A changedetection.io without this hook never asks."""
    from . import mcp_tools
    return mcp_tools.tools()


@hookimpl
def plugin_static_path():
    return os.path.join(os.path.dirname(__file__), 'static')


@hookimpl
def get_html_head_extras():
    """The plugin's stylesheet, in the <head> of every page: its own pages, and the icon in the sidebar that is on all
    of them. One file that the browser keeps, with the version in its address so a new release is fetched again."""
    href = url_for('static_content', group='plugin', filename=STYLES_FILE, v=plugin_version() or None)
    return f'<link rel="stylesheet" href="{href}">'


@hookimpl
def select_fetch_backend(watch, datastore, backend_name, failed_fetch, tried):
    """Before the fetch: a watch whose site is in firecrawl-hosts.txt goes through Firecrawl, whatever its fetch method
    is. Only the fetcher: the watch's processor and everything else stay as they are.
    After a refused fetch, with the switch on: that check is retried with Firecrawl."""
    if failed_fetch is None:
        if backend_name == FETCHER_NAME or FETCHER_NAME in tried or not config.is_configured() or usage.level() == 'out':
            return None
        if hosts.matching(watch.get('url'), getattr(datastore, 'datastore_path', None)):
            return {'backend': FETCHER_NAME, 'priority': 5}
        return None
    codes = fallback_codes()
    if not codes or failed_fetch is None or backend_name == FETCHER_NAME or FETCHER_NAME in tried:
        return None
    # Nothing to pay with: leave the attempt to the next fallback in line
    if not config.is_configured() or usage.level() == 'out':
        return None
    if getattr(failed_fetch, 'status_code', None) in codes:
        # Remembered until the Firecrawl fetch of this check is over, see took_over_done()
        _taking_over[watch.get('uuid')] = {'was': backend_name, 'status_code': failed_fetch.status_code}
        return {'backend': FETCHER_NAME, 'priority': 10}
    return None


# watch uuid -> what Firecrawl is taking over from, for the check that is running now
_taking_over = {}
SWITCHED_KEPT = 200


def _put_in_group(watch):
    """Add the watch to the "Firecrawl" group, which is made when there is none. Returns the group's uuid when the watch
    was not in it yet, for switch_back(). Groups are not part of the plugin API: a change there only costs the group."""
    from loguru import logger
    try:
        # Gives the group of that name when there is one already
        group = datastore.tag_uuid_for_title(GROUP_NAME) or datastore.add_tag(GROUP_NAME)
        if not group or group in (watch.get('tags') or []):
            return None
        watch['tags'] = [*(watch.get('tags') or []), group]
        return group
    except Exception as e:
        logger.warning(f"Firecrawl: watch {watch.get('uuid')} not added to the group {GROUP_NAME}: {e}")
        return None


def took_over_done(uuid, got_the_page):
    """The Firecrawl fetch of a check is over. When it was taking over from a fetch method that a site refused and
    it got the page, the watch's own fetch method becomes Firecrawl: its next checks go straight there, without
    being refused first. When Firecrawl did not get the page either, the watch stays as it is.

    Not for a watch that reached Firecrawl by its own setting, its group or the system default: nothing was taken
    over there. What was switched is kept for the Firecrawl page, so nothing changes without being shown."""
    was = _taking_over.pop(uuid, None)
    if not was or not got_the_page or not datastore:
        return False
    watch = datastore.data['watching'].get(uuid)
    if not watch or watch.get('fetch_backend') == FETCHER_NAME:
        return False
    before = watch.get('fetch_backend')
    watch['fetch_backend'] = FETCHER_NAME
    group = _put_in_group(watch) if add_to_group() else None
    watch.commit()
    switched = settings.load(datastore.datastore_path).get('switched') or []
    switched.append({'uuid': uuid, 'at': int(time.time()), 'was': before or was['was'], 'status_code': was['status_code'], 'group': group})
    settings.save(datastore.datastore_path, switched=switched[-SWITCHED_KEPT:])
    from loguru import logger
    logger.info(f"Firecrawl: watch {uuid} was refused with {was['status_code']} and Firecrawl got the page, its fetch method is now Firecrawl")
    return True


@blueprint.route('/switch-back/<string:uuid>', methods=['POST'])
def switch_back(uuid):
    """Undo for one watch that was switched automatically: back to the fetch method it had, and out of the group that
    it was put in. A watch that was in that group before stays in it."""
    if not datastore:
        abort(503)
    switched = settings.load(datastore.datastore_path).get('switched') or []
    mine = next((entry for entry in reversed(switched) if entry.get('uuid') == uuid), None)
    watch = datastore.data['watching'].get(uuid)
    if not mine or not watch:
        abort(404)
    watch['fetch_backend'] = mine.get('was') or 'system'
    if mine.get('group') in (watch.get('tags') or []):
        watch['tags'] = [tag for tag in watch['tags'] if tag != mine['group']]
    watch.commit()
    settings.save(datastore.datastore_path, switched=[entry for entry in switched if entry.get('uuid') != uuid])
    flash(_('That watch has the fetch method it had before.'))
    return redirect(url_for(f'{PLUGIN_ID}.overview'))


@blueprint.route('/enable/<string:uuid>')
def enable(uuid):
    """Where "Enable Firecrawl" in the watch list goes: Firecrawl becomes the fetch method of that watch, it is
    checked again right away, and a message says how many credits are left to fetch with."""
    watch = datastore.data['watching'].get(uuid) if datastore else None
    if not watch:
        abort(404)
    # A link changes a watch here, so it carries the CSRF token of the session that the watch list was drawn for:
    # a link on another site can not switch a watch (and spend credits) for somebody who is logged in
    from flask_wtf.csrf import validate_csrf
    from wtforms.validators import ValidationError
    try:
        validate_csrf(request.args.get('csrf_token'))
    except ValidationError:
        flash(_('That "Enable Firecrawl" link was too old or not from this page, the watch was not changed. Please try it again.'), 'error')
        return redirect(url_for('watchlist.index'))
    if not config.is_configured() or usage.level() == 'out':
        # The link is not offered then, this is an old page or a typed address
        flash(_('Firecrawl has no key or no credits left, the watch was not changed.'), 'error')
        return redirect(url_for(f'{PLUGIN_ID}.overview'))
    if watch.get('fetch_backend') != FETCHER_NAME:
        watch['fetch_backend'] = FETCHER_NAME
        watch.commit()
    _queue(uuid)
    left = (usage.refresh(max_age=usage.REFRESH_AFTER_CHECK_SECONDS)['data'] or {}).get('remaining')
    flash(_('Firecrawl is now the fetch method of this watch, it is being checked again.')
          + (' ' + _('%(number)s Firecrawl fetch credits remaining.', number=_number(left)) if left is not None else ''))
    return redirect(url_for('watchlist.index'))


def _queue(uuid):
    """Check the watch now. The queue is not part of the plugin API, so a change there only costs the immediate recheck."""
    from loguru import logger
    try:
        from changedetectionio import queuedWatchMetaData, worker_pool
        from changedetectionio.flask_app import update_q
        worker_pool.queue_item_async_safe(update_q, queuedWatchMetaData.PrioritizedItem(priority=1, item={'uuid': uuid}))
    except Exception as e:
        logger.warning(f'Firecrawl: watch {uuid} not queued for a recheck: {e}')


# What a refused watch has as its error. Some sites give a browser they do not like no status code at all: the connection
# is broken off (Chrome's ERR_HTTP2_PROTOCOL_ERROR), or nothing ever arrives ("Browser did not finish navigating to..")
_BLOCKED = re.compile(r'\b(403|429)\b|ERR_HTTP2_PROTOCOL_ERROR|Browser did not finish')


@hookimpl
def watch_list_error_actions(watch, datastore, last_error):
    """Next to the error of a watch that a site blocked: a link to enable(), which switches that watch to Firecrawl
    and checks it again. The link has the CSRF token of this session, the hook only takes links and not forms.
    Needs a changedetection.io that has this hook, older ones never call it."""
    if not _BLOCKED.search(str(last_error or '')) or _watch_uses_firecrawl(watch):
        return None
    if not config.is_configured() or usage.level() == 'out':
        # Nothing to fetch with: the sidebar says why
        return None
    from flask_wtf.csrf import generate_csrf
    return {
        'label': _('Enable Firecrawl'),
        'title': _('Switch this watch to Firecrawl, for tough to fetch web-pages, and check it again'),
        'endpoint': f'{PLUGIN_ID}.enable',
        'endpoint_args': {'uuid': watch.get('uuid'), 'csrf_token': generate_csrf()},
        'icon': {'filename': FLAME_FILE, 'group': 'plugin', 'alt': 'Firecrawl'},
    }
