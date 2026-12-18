"""The plugin's own client talking to a running gateway, which talks to the fake: what a hosted install does."""
import pytest

from changedetectionio_firecrawl_fetcher import client, config, usage
from fake_firecrawl import serve
from firecrawl_gateway import create_app, keys

SIGNING = 'signing-secret-for-tests'
ADMIN = {'Authorization': 'Bearer admin-secret-for-tests'}


@pytest.fixture
def through_gateway(fake, tmp_path, firecrawl_env):
    app = create_app({'FIRECRAWL_GATEWAY_DATABASE_URL': f"sqlite:///{tmp_path / 'gateway.db'}", 'FIRECRAWL_API_KEY': fake.key, 'FIRECRAWL_API_URL': fake.url,
                      'GATEWAY_SIGNING_SECRET': SIGNING, 'GATEWAY_ADMIN_SECRET': 'admin-secret-for-tests'})
    server, url = serve(app)
    # What the install is given: where the gateway is, and its billing key in place of a Firecrawl key
    firecrawl_env.delenv('FIRECRAWL_API_KEY')
    firecrawl_env.setenv('FIRECRAWL_API_URL', url)
    firecrawl_env.setenv('BILLING_KEY', keys.make_billing_key('blue-otter', SIGNING))
    yield app.test_client()
    server.shutdown()


def test_a_check_and_then_running_out(through_gateway, fake):
    admin = through_gateway
    admin.put('/admin/clients/blue-otter', json={'monthly_checks': 1, 'manage_url': 'https://billing.example.test/blue-otter'}, headers=ADMIN)

    assert client.credit_usage() == {'remaining': 1, 'plan': 1, 'period_start': client.credit_usage()['period_start'],
                                     'period_end': client.credit_usage()['period_end'], 'manage_url': 'https://billing.example.test/blue-otter'}
    assert config.masked_key() == 'blue-otter.••••'

    body = client.build_scrape_request('https://example.test/p', xpath_js='async (o) => "x"', instock_js='async () => "y"')
    page = client.read_scrape(client.scrape(body))
    assert 'A product' in page['html'] and '"size_pos"' in page['xpath_data'] and page['credits_used'] == 1
    assert fake.requests[0]['headers']['Authorization'] == f'Bearer {fake.key}'

    with pytest.raises(client.FirecrawlOutOfChecks) as e:
        client.scrape(body)
    assert e.value.manage_url == 'https://billing.example.test/blue-otter'
    # The same words as with Firecrawl itself, the gateway answers in Firecrawl's shape
    assert str(e.value) == f'Out of Firecrawl credits, more on {e.value.resets_at[:10]}' and e.value.resets_at.endswith('-01T00:00:00.000Z')
    assert len(fake.requests) == 1

    usage.refresh()
    assert usage.level() == 'out' and usage.remote()['data']['manage_url'] == 'https://billing.example.test/blue-otter'
