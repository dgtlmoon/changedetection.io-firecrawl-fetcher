import os
import sys

import pytest

HERE = os.path.dirname(__file__)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, '..', 'gateway-proxy-server'))

FIRECRAWL_ENV = ('FIRECRAWL_API_KEY', 'FIRECRAWL_API_URL', 'FIRECRAWL_COUNTRY', 'FIRECRAWL_PROXY', 'FIRECRAWL_WAIT_MS',
                 'FIRECRAWL_FALLBACK_STATUS_CODES', 'BILLING_KEY')


@pytest.fixture
def fake():
    from fake_firecrawl import FakeFirecrawl
    with FakeFirecrawl() as fake:
        yield fake


@pytest.fixture
def firecrawl_env(monkeypatch, fake):
    """The plugin's settings, pointing at the fake. Returns monkeypatch for more."""
    from changedetectionio_firecrawl_fetcher import settings, usage
    for name in FIRECRAWL_ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv('FIRECRAWL_API_KEY', fake.key)
    monkeypatch.setenv('FIRECRAWL_API_URL', fake.url)
    usage.reset()
    settings.reset()
    yield monkeypatch
    usage.reset()
    settings.reset()
