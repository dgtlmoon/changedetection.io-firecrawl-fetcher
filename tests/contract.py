"""What this project reads from the Firecrawl API. Checked against the fake (every push) and against the real API
(tests/live), so the two cannot drift apart without a test saying so."""
import json


def check_scrape_answer(data, with_scripts=True):
    """`data` of a scrape answer that asked for rawHtml, a screenshot and the three scripts."""
    assert isinstance(data.get('rawHtml'), str) and data['rawHtml'].strip(), 'no rawHtml'
    assert str(data.get('screenshot', '')).startswith('http'), 'the screenshot is not a link'
    metadata = data['metadata']
    assert isinstance(metadata['statusCode'], int), 'no statusCode of the site'
    assert isinstance(metadata['creditsUsed'], int), 'no creditsUsed'
    if with_scripts:
        returns = data['actions']['javascriptReturns']
        assert len(returns) == 3, f'{len(returns)} script answers, not 3'
        assert returns[0]['value'] == 'ok'
        elements = json.loads(returns[1]['value'])
        assert elements['size_pos'] and 'xpath' in elements['size_pos'][0], 'no map of elements'
        assert isinstance(elements['browser_width'], int)
        assert isinstance(returns[2]['value'], str), 'no in stock text'


def check_usage_answer(answer):
    assert answer['success'] is True
    data = answer['data']
    assert isinstance(data['remainingCredits'], (int, float))
    assert 'planCredits' in data
    assert 'billingPeriodEnd' in data
