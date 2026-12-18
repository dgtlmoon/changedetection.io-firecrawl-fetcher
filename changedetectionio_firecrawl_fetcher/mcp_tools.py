"""The plugin's two MCP tools (register_mcp_tools hook), for an assistant that is asked why a monitor has nothing new
or where the credits went:

- firecrawl_status: is it set up, how many credits are left and when more come
- firecrawl_usage: which monitors used how many, per day, and how long what is left lasts at that rate

Both only read. Neither fetches a page: a tool that did would let an assistant spend credits on addresses that are
not monitors.
"""
import time

USAGE_DAYS_DEFAULT = 30
USAGE_DAYS_MAX = 60
USAGE_MONITORS_MAX = 100
# The rate that "lasts until" is worked out from
RATE_DAYS = 7


def _day(epoch):
    return time.strftime('%Y-%m-%d', time.gmtime(epoch))


def _uses_firecrawl(ctx, watch, fetcher_name):
    backend = watch.get('fetch_backend')
    if backend in (None, '', 'system'):
        backend = ctx.datastore.data['settings']['application'].get('fetch_backend')
    return backend == fetcher_name


def firecrawl_status(ctx, args, watch):
    from . import config, plugin, usage

    auto_codes = sorted(plugin.fallback_codes())
    monitors = sum(1 for w in ctx.watches() if _uses_firecrawl(ctx, w, plugin.FETCHER_NAME))
    result = {'configured': config.is_configured(), 'monitors_using_firecrawl': monitors, 'auto_switch_on': auto_codes}
    if not result['configured']:
        return ("Firecrawl is not set up here: there is no API key (FIRECRAWL_API_KEY). Monitors that have Firecrawl as their "
                "fetch method fail until there is one."), result

    # Ask again when what is remembered is older than a minute
    remote = usage.refresh(max_age=60)
    data = remote['data'] or {}
    result.update({
        'level': usage.level(), 'credits_left': data.get('remaining'), 'credits_in_plan': data.get('plan'),
        'more_credits_at': data.get('period_end'), 'manage_url': data.get('manage_url'), 'lookup_error': remote['error'],
    })

    if data.get('remaining') is None:
        text = f"Firecrawl is set up, but what is left could not be read: {remote['error'] or 'not asked yet'}."
    else:
        left = f"{data['remaining']:,}" + (f" of {data['plan']:,}" if data.get('plan') else '')
        text = f"Firecrawl: {left} credits left"
        if result['level'] == 'out':
            text = "Out of Firecrawl credits: monitors on Firecrawl are still checked, and fail with that as their error, until there are more"
        elif result['level'] == 'low':
            text += ' (running low)'
        if data.get('period_end'):
            text += f", more on {str(data['period_end'])[:10]}"
        text += '.'
        if remote['error']:
            text += f" That is the last answer that came, asking again failed: {remote['error']}."
    if data.get('manage_url'):
        text += f" More can be had at {data['manage_url']}."
    text += f" {monitors} monitor{'' if monitors == 1 else 's'} use{'s' if monitors == 1 else ''} it."
    text += (f" A monitor on another fetch method that is answered {' or '.join(str(c) for c in auto_codes)} is tried again through Firecrawl."
             if auto_codes else " Only the monitors that have it as their fetch method use it.")
    return text, result


def firecrawl_usage(ctx, args, watch):
    from . import plugin, usage

    days = args.get('days') or USAGE_DAYS_DEFAULT
    now = time.time()
    path = ctx.datastore.datastore_path
    # Only the monitors this access token may see, and the ones that were deleted are not anybody's any more
    visible = {w.get('uuid'): w for w in ctx.watches()}
    if watch is not None:
        visible = {watch.get('uuid'): watch}

    since = (int(now // 86400) - (days - 1)) * 86400
    per_watch, per_day = {}, {}
    for entry in usage.entries(path, since=since):
        if entry.get('w') not in visible:
            continue
        row = per_watch.setdefault(entry['w'], {'checks': 0, 'credits': 0, 'last': 0})
        row['checks'] += 1
        row['credits'] += entry.get('c', 0)
        row['last'] = max(row['last'], entry['t'])
        day = per_day.setdefault(_day(entry['t']), {'checks': 0, 'credits': 0})
        day['checks'] += 1
        day['credits'] += entry.get('c', 0)

    monitors = []
    for uuid, row in sorted(per_watch.items(), key=lambda item: (-item[1]['credits'], -item[1]['checks'])):
        w = visible[uuid]
        monitors.append({'uuid': uuid, 'title': w.label, 'url': w.get('url'), 'checks': row['checks'], 'credits': row['credits'],
                         'last_check': _day(row['last']), 'last_error': w.get('last_error') or None})
    checks = sum(m['checks'] for m in monitors)
    credits = sum(m['credits'] for m in monitors)
    result = {'days': days, 'checks': checks, 'credits': credits, 'total_monitors': len(monitors),
              'monitors': monitors[:USAGE_MONITORS_MAX],
              'per_day': [{'day': day, **per_day[day]} for day in sorted(per_day)]}

    lines = [f"{checks:,} checks through Firecrawl in the last {days} days used {credits:,} credits, by {len(monitors)} monitor"
             f"{'' if len(monitors) == 1 else 's'}" + (f" (showing {USAGE_MONITORS_MAX})" if len(monitors) > USAGE_MONITORS_MAX else '') + '.']
    if not monitors:
        lines.append("Nothing was fetched through Firecrawl" + (" for this monitor." if watch is not None else
                     f". A monitor uses it when its fetch method is '{plugin.FETCHER_NAME}'."))

    # How long what is left lasts. Only for every monitor of the install: the credits are shared by all of them
    if watch is None and ctx.tags is None and monitors:
        recent = sum(e.get('c', 0) for e in usage.entries(path, since=now - RATE_DAYS * 86400))
        per_day_now = recent / RATE_DAYS
        left = (usage.remote()['data'] or {}).get('remaining')
        result['credits_per_day'] = round(per_day_now, 1)
        if left is not None and per_day_now > 0:
            result['credits_left'] = left
            result['lasts_until'] = _day(now + left / per_day_now * 86400)
            lines.append(f"At the rate of the last {RATE_DAYS} days ({per_day_now:.1f} credits a day) the {left:,} credits that are left last until "
                         f"about {result['lasts_until']}.")
        elif per_day_now > 0:
            lines.append(f"The last {RATE_DAYS} days used {per_day_now:.1f} credits a day. What is left is in firecrawl_status.")

    for m in monitors[:USAGE_MONITORS_MAX]:
        line = f"- {m['title']} | {m['credits']:,} credits in {m['checks']:,} checks | last {m['last_check']} | uuid {m['uuid']}"
        if m['last_error']:
            line += f" | last check failed: {m['last_error']}"
        lines.append(line)
    # Titles can be a page's own <title>, and an error can quote a page
    from changedetectionio.blueprint.mcp.tools import UNTRUSTED_NOTE
    return (UNTRUSTED_NOTE + '\n' if monitors else '') + '\n'.join(lines), result


def tools():
    from changedetectionio.blueprint.mcp.tools import WATCH_ARGUMENT
    return [
        {'name': 'firecrawl_status', 'title': 'Firecrawl credits',
         'description': "Whether the Firecrawl fetch method (for sites that block other browsers) is set up, how many Firecrawl credits "
                        "are left, when more come and how many monitors use it. Look here when a monitor's error says it is out of "
                        "Firecrawl credits, or before moving monitors to Firecrawl.",
         'kind': 'read', 'input_schema': {}, 'open_world': True, 'handler': firecrawl_status},
        {'name': 'firecrawl_usage', 'title': 'Firecrawl usage',
         'description': "Which monitors used how many Firecrawl credits, in how many checks, per monitor and per day, and how long the "
                        "credits that are left last at the rate of the last week. One check is one credit for most pages, so a monitor "
                        "that is checked often is what uses them up. Give 'watch' for one monitor.",
         'kind': 'read',
         'input_schema': {'watch': WATCH_ARGUMENT,
                          'days': {'type': 'integer', 'minimum': 1, 'maximum': USAGE_DAYS_MAX,
                                   'description': f'How many days back, default {USAGE_DAYS_DEFAULT}. The log keeps about {USAGE_DAYS_MAX}.'}},
         'handler': firecrawl_usage},
    ]
