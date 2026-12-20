"""Everything the plugin can be told, all of it from environment variables. Read each time, so tests can change them."""
import os
import re
import sys

from .i18n import N_

DEFAULT_API_URL = 'https://api.firecrawl.dev'
FIRECRAWL_SITE = 'https://www.firecrawl.dev'
# Where "Get a Firecrawl key" and "Get more checks" send somebody who uses Firecrawl directly: the project's link in
# Firecrawl's affiliate programme (https://www.firecrawl.dev/affiliates). The page says that it is one.
SIGNUP_URL = 'https://firecrawl.link/leigh'

# name, what it is for, required. Shown on the overview page when the key is missing
ENV_VARS = (
    # What each one is for is translated where it is shown, with url= the default address (plugin.py)
    ('FIRECRAWL_API_KEY', N_('Your Firecrawl API key (starts with fc-).'), True),
    ('FIRECRAWL_API_URL', N_('Where the Firecrawl API is. Default %(url)s. Change it for a self-hosted Firecrawl or a gateway.'), False),
    ('FIRECRAWL_COUNTRY', N_('Two letter country to fetch from, for example US or DE. Default: Firecrawl decides. '
                             'A country chosen on the Firecrawl page comes first.'), False),
    ('FIRECRAWL_PROXY', N_('basic, enhanced or auto. Default: Firecrawl decides.'), False),
    ('FIRECRAWL_WAIT_MS', N_('Milliseconds to let the page settle before it is read. Default 2000.'), False),
    ('FIRECRAWL_FALLBACK_STATUS_CODES', N_('For example "403,429": a check that gets one of these from another fetcher is retried with Firecrawl. '
                                           'Default: off.'), False),
)


# What a Firecrawl key looks like. Checked before a key that was typed in is sent anywhere or saved
KEY_FORMAT = re.compile(r'fc-[A-Za-z0-9_-]{8,200}')


def is_gateway_install():
    """The install was given a gateway's BILLING_KEY and no Firecrawl key of its own: the only kind that can enter
    one on the Firecrawl page."""
    return bool((os.getenv('BILLING_KEY') or '').strip()) and not (os.getenv('FIRECRAWL_API_KEY') or '').strip()


def _page_settings():
    """What was saved on the Firecrawl page, {} when this runs without changedetection.io."""
    from . import settings
    # Not imported here: the plugin module needs changedetection.io, this one is also used without it
    plugin = sys.modules.get(f'{__package__}.plugin')
    path = getattr(getattr(plugin, 'datastore', None), 'datastore_path', None)
    return settings.load(path)


def own_key():
    """The Firecrawl key that was entered on the Firecrawl page of a gateway install, '' when there is none."""
    if not is_gateway_install():
        return ''
    return str(_page_settings().get('own_api_key') or '').strip()


def api_key():
    """BILLING_KEY is what a gateway install is given instead of a real Firecrawl key, it is sent the same way.
    A key entered on the Firecrawl page comes first."""
    return own_key() or (os.getenv('FIRECRAWL_API_KEY') or os.getenv('BILLING_KEY') or '').strip()


def api_url():
    # Somebody's own key is for Firecrawl itself and is never sent to the gateway
    if own_key():
        return DEFAULT_API_URL
    return (os.getenv('FIRECRAWL_API_URL') or DEFAULT_API_URL).strip().rstrip('/')


def is_default_api():
    return api_url() == DEFAULT_API_URL


def signup_url():
    """Every link to Firecrawl on the plugin's pages."""
    return SIGNUP_URL


def is_configured():
    return bool(api_key())


def masked_key():
    """Enough of the key to recognise it, never the key."""
    key = api_key()
    if not key:
        return ''
    # A gateway key is "<name>.<signature>": the name is not secret, the signature is
    name, dot, _signature = key.rpartition('.')
    if dot and name:
        return f'{name}.••••'
    return f'{key[:5]}••••{key[-2:]}' if len(key) > 12 else '••••'


def country_code(value):
    """'it ' -> 'IT'. None for anything that is not two letters."""
    value = str(value or '').strip().upper()
    return value if len(value) == 2 and value.isascii() and value.isalpha() else None


def env_country():
    return country_code(os.getenv('FIRECRAWL_COUNTRY'))


def page_country():
    """The country that was set on the Firecrawl page, None when there is none."""
    return country_code(_page_settings().get('country'))


def country():
    """Where Firecrawl fetches from: the country set on the Firecrawl page, else FIRECRAWL_COUNTRY, else None and
    Firecrawl decides."""
    return page_country() or env_country()


def proxy():
    value = (os.getenv('FIRECRAWL_PROXY') or '').strip().lower()
    return value if value in ('basic', 'enhanced', 'auto') else None


def wait_ms():
    value = (os.getenv('FIRECRAWL_WAIT_MS') or '').strip()
    return int(value) if value.isdigit() else 2000


def fallback_status_codes():
    """'403, 429' -> {403, 429}. Empty: Firecrawl is only used by watches that have it as their fetch method.
    Only whole HTTP status codes (100 to 599) are taken from the text, whatever else is in it is left out: they are
    numbers when they reach a page or a log."""
    return {int(code) for code in re.findall(r'(?<![0-9])[1-5][0-9]{2}(?![0-9])', os.getenv('FIRECRAWL_FALLBACK_STATUS_CODES') or '')}
