"""What a client may ask Firecrawl for through the gateway.

A scrape costs one credit, unless the request asks for one of the extras that cost four or more each. So a request
is rebuilt from the options listed here and everything else is left out, and a format that costs extra is refused
with a message that says so.
"""

# Passed on as they are sent
ALLOWED_OPTIONS = ('headers', 'location', 'mobile', 'viewport', 'proxy', 'onlyMainContent', 'includeTags', 'excludeTags', 'blockAds',
                   'removeBase64Images', 'skipTlsVerification')
# One credit for any number of these
ALLOWED_FORMATS = ('rawHtml', 'html', 'markdown', 'links', 'screenshot', 'product')
ALLOWED_ACTIONS = ('wait', 'executeJavascript', 'scroll', 'click', 'write', 'press')
MAX_ACTIONS = 20


class Refused(Exception):
    """The request is not passed on, the message goes back to the client."""


def clean_scrape_body(body, max_timeout_ms, max_wait_ms):
    """The request to send to Firecrawl for what the client sent, or Refused."""
    if not isinstance(body, dict):
        raise Refused('The request body must be a JSON object')
    url = body.get('url')
    if not isinstance(url, str) or not url.startswith(('http://', 'https://')):
        raise Refused('"url" must be an http or https address')

    # Never a copy from Firecrawl's cache: it costs the same and can be two days old
    clean = {'url': url, 'maxAge': 0}

    formats = body.get('formats', ['rawHtml'])
    if not isinstance(formats, list) or not formats:
        raise Refused('"formats" must be a list')
    for entry in formats:
        name = entry.get('type') if isinstance(entry, dict) else entry
        if name not in ALLOWED_FORMATS:
            raise Refused(f'The format "{name}" is not available here, use any of: {", ".join(ALLOWED_FORMATS)}')
    clean['formats'] = formats

    timeout = body.get('timeout', 60_000)
    if not isinstance(timeout, (int, float)) or isinstance(timeout, bool) or timeout <= 0:
        raise Refused('"timeout" must be a number of milliseconds')
    clean['timeout'] = int(min(timeout, max_timeout_ms))

    waiting = 0
    wait_for = body.get('waitFor')
    if wait_for is not None:
        if not isinstance(wait_for, (int, float)) or isinstance(wait_for, bool) or wait_for < 0:
            raise Refused('"waitFor" must be a number of milliseconds')
        clean['waitFor'] = int(wait_for)
        waiting += int(wait_for)

    actions = body.get('actions')
    if actions is not None:
        if not isinstance(actions, list) or len(actions) > MAX_ACTIONS:
            raise Refused(f'"actions" must be a list of at most {MAX_ACTIONS}')
        for action in actions:
            if not isinstance(action, dict) or action.get('type') not in ALLOWED_ACTIONS:
                kind = action.get('type') if isinstance(action, dict) else action
                raise Refused(f'The action "{kind}" is not available here, use any of: {", ".join(ALLOWED_ACTIONS)}')
            if action['type'] == 'wait':
                milliseconds = action.get('milliseconds', 0)
                if not isinstance(milliseconds, (int, float)) or isinstance(milliseconds, bool) or milliseconds < 0:
                    raise Refused('A wait action needs "milliseconds"')
                waiting += int(milliseconds)
        clean['actions'] = actions

    # A browser that only waits is a browser nobody else can use
    if waiting > max_wait_ms:
        raise Refused(f'The request waits {waiting} ms in total, the most here is {max_wait_ms} ms')

    for option in ALLOWED_OPTIONS:
        if option in body:
            clean[option] = body[option]
    return clean
