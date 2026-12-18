"""A stand-in for the two calls of the Firecrawl API that this project uses, answering in Firecrawl's own shape.

The shapes are from a real answer (see contract.py, the same checks run against the real API in tests/live), so when
the live test fails this fake is out of date in the same place.
"""
import json
import threading
import time

from flask import Flask, Response, jsonify, request
from werkzeug.serving import make_server

# The smallest PNG there is
PNG = (b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89'
       b'\x00\x00\x00\rIDATx\x9cc\xf8\xff\xff?\x00\x05\xfe\x02\xfe\xa75\x81\x84\x00\x00\x00\x00IEND\xaeB`\x82')
PAGE = '<html><head><title>Fake shop</title></head><body><h1>A product</h1><span class="price">$12.00</span></body></html>'
XPATH = json.dumps({'size_pos': [{'xpath': '/html/body/h1', 'width': 200, 'height': 30, 'left': 8, 'top': 8, 'tagName': 'h1'}], 'browser_width': 1280})


class FakeFirecrawl:
    """Run it: `with FakeFirecrawl() as fake:`, talk to fake.url, then look at fake.requests."""

    def __init__(self, key='fc-real-key'):
        self.key = key
        # Change these in a test to get another answer
        self.target_status = 200
        self.html = PAGE
        self.credits_used = 1
        # Given back when the request asks for the 'product' format
        self.product = None
        self.fail_with = None  # (http status, error text)
        # Nothing left: the 402 that Firecrawl gives, see contract.check_out_of_credits_answer
        self.out_of_credits = False
        self.resets_at = '2027-01-01T00:00:00.000Z'
        self.delay = 0
        self.remaining, self.plan = 640, 1000
        self.manage_url = None
        # Every scrape that arrived: {'headers', 'json'}
        self.requests = []
        self.app = self._make_app()

    def _make_app(self):
        app = Flask(__name__)
        fake = self

        def unauthorized():
            return request.headers.get('Authorization') != f'Bearer {fake.key}'

        @app.get('/blocked/<path:anything>')
        def blocked(anything):
            """Not Firecrawl's: a site that refuses whoever asks it directly, to fetch with another fetch method"""
            return 'Access denied', 403

        @app.post('/v2/scrape')
        def scrape():
            body = request.get_json(silent=True) or {}
            fake.requests.append({'headers': dict(request.headers), 'json': body})
            if fake.delay:
                time.sleep(fake.delay)
            if unauthorized():
                return jsonify({'success': False, 'error': 'Unauthorized: Invalid token'}), 401
            if fake.out_of_credits:
                answer = {'success': False, 'code': 'insufficient_credits', 'requested_credits': 1, 'remaining_credits': 0,
                          'error': 'Insufficient credits to perform this request: it can use up to 1 credits and your team has 0 left'
                                   + (f', with plan credits resetting at {fake.resets_at}' if fake.resets_at else '')
                                   + '. For more credits, you can upgrade your plan at https://firecrawl.dev/pricing or try changing the '
                                     'request limit to a lower value.'}
                if fake.resets_at:
                    answer['resets_at'] = fake.resets_at
                if fake.manage_url:
                    answer['manage_url'] = fake.manage_url
                return jsonify(answer), 402
            if fake.fail_with:
                answer = {'success': False, 'error': fake.fail_with[1]}
                if fake.manage_url:
                    answer['manage_url'] = fake.manage_url
                return jsonify(answer), fake.fail_with[0]
            data = {
                'rawHtml': fake.html,
                'metadata': {'title': 'Fake shop', 'sourceURL': body.get('url'), 'url': body.get('url'), 'statusCode': fake.target_status,
                             'contentType': 'text/html', 'proxyUsed': 'basic', 'creditsUsed': fake.credits_used, 'concurrencyLimited': False},
            }
            if 'product' in body.get('formats', []) and fake.product:
                data['product'] = fake.product
            if any((f.get('type') if isinstance(f, dict) else f) == 'screenshot' for f in body.get('formats', [])):
                data['screenshot'] = request.host_url + 'screenshot.png'
            scripts = [a for a in body.get('actions', []) if a.get('type') == 'executeJavascript']
            if scripts:
                # What the three scripts of the plugin give back, in their order
                values = ['ok', XPATH, 'Possibly in stock'][:len(scripts)]
                data['actions'] = {'screenshots': [], 'scrapes': [], 'pdfs': [],
                                   'javascriptReturns': [{'type': 'string', 'value': v} for v in values],
                                   'outcomes': [{'index': i, 'type': a['type'], 'status': 'applied', 'durationMs': 1} for i, a in enumerate(body['actions'])]}
            return jsonify({'success': True, 'data': data})

        @app.get('/v2/team/credit-usage')
        def credit_usage():
            if unauthorized():
                return jsonify({'success': False, 'error': 'Unauthorized: Invalid token'}), 401
            return jsonify({'success': True, 'data': {'remainingCredits': fake.remaining, 'planCredits': fake.plan,
                                                      'billingPeriodStart': '2027-01-01T00:00:00Z', 'billingPeriodEnd': '2027-01-31T23:59:59Z'}})

        @app.get('/screenshot.png')
        def screenshot():
            return Response(PNG, mimetype='image/png')

        return app

    def __enter__(self):
        self.server = make_server('127.0.0.1', 0, self.app, threaded=True)
        self.url = f'http://127.0.0.1:{self.server.server_port}'
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *_):
        self.server.shutdown()


def serve(app):
    """Any Flask app on a free local port: (server, url). server.shutdown() when done."""
    server = make_server('127.0.0.1', 0, app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f'http://127.0.0.1:{server.server_port}'
