"""Everything the plugin can be told, all of it from environment variables. Read each time, so tests can change them."""
import os

DEFAULT_API_URL = 'https://api.firecrawl.dev'
FIRECRAWL_SITE = 'https://www.firecrawl.dev'
# Where "Get a Firecrawl key" and "Get more checks" send somebody who uses Firecrawl directly: the project's link in
# Firecrawl's affiliate programme (https://www.firecrawl.dev/affiliates). The page says that it is one.
SIGNUP_URL = 'https://firecrawl.link/leigh'

# name, what it is for, required. Shown on the overview page when the key is missing
ENV_VARS = (
    ('FIRECRAWL_API_KEY', 'Your Firecrawl API key (starts with fc-).', True),
    ('FIRECRAWL_API_URL', f'Where the Firecrawl API is. Default {DEFAULT_API_URL}. Change it for a self-hosted Firecrawl or a gateway.', False),
    ('FIRECRAWL_COUNTRY', 'Two letter country to fetch from, for example US or DE. Default: Firecrawl decides.', False),
    ('FIRECRAWL_PROXY', 'basic, enhanced or auto. Default: Firecrawl decides.', False),
    ('FIRECRAWL_WAIT_MS', 'Milliseconds to let the page settle before it is read. Default 2000.', False),
    ('FIRECRAWL_FALLBACK_STATUS_CODES', 'For example "403,429": a check that gets one of these from another fetcher is retried with Firecrawl. '
                                        'Default: off.', False),
)


def api_key():
    """BILLING_KEY is what a gateway install is given instead of a real Firecrawl key, it is sent the same way."""
    return (os.getenv('FIRECRAWL_API_KEY') or os.getenv('BILLING_KEY') or '').strip()


def api_url():
    return (os.getenv('FIRECRAWL_API_URL') or DEFAULT_API_URL).strip().rstrip('/')


def is_default_api():
    return api_url() == DEFAULT_API_URL


def signup_url():
    """Not through a gateway or a self-hosted Firecrawl: there a key from firecrawl.dev is of no use, and whoever runs
    it says where more checks come from."""
    return SIGNUP_URL if is_default_api() else FIRECRAWL_SITE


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


def country():
    value = (os.getenv('FIRECRAWL_COUNTRY') or '').strip().upper()
    return value if len(value) == 2 and value.isalpha() else None


def proxy():
    value = (os.getenv('FIRECRAWL_PROXY') or '').strip().lower()
    return value if value in ('basic', 'enhanced', 'auto') else None


def wait_ms():
    value = (os.getenv('FIRECRAWL_WAIT_MS') or '').strip()
    return int(value) if value.isdigit() else 2000


def fallback_status_codes():
    """'403, 429' -> {403, 429}. Empty: Firecrawl is only used by watches that have it as their fetch method."""
    return {int(c) for c in (os.getenv('FIRECRAWL_FALLBACK_STATUS_CODES') or '').replace(',', ' ').split() if c.isdigit()}
