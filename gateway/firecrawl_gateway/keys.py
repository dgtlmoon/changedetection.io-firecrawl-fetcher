"""Billing keys: what an install sends instead of a Firecrawl key.

    <name>.<HMAC-SHA256 of the name, with the signing secret, as hex>

The name says who it is (a hostname is a good one), the signature proves that whoever holds the signing secret
gave it out. Nothing is stored for a key, the same name always gives the same key.

Make one where the installs are set up, with the same secret as the gateway has:

    GATEWAY_SIGNING_SECRET=... python -m firecrawl_gateway.keys my-hostname

or with these three lines, no need to install this package there:

    import hashlib, hmac
    signature = hmac.new(secret.encode(), name.encode(), hashlib.sha256).hexdigest()
    billing_key = f'{name}.{signature}'
"""
import hashlib
import hmac
import re

NAME_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{0,189}$')


def valid_name(name):
    return bool(isinstance(name, str) and NAME_RE.match(name))


def sign(name, secret):
    return hmac.new(secret.encode('utf-8'), name.encode('utf-8'), hashlib.sha256).hexdigest()


def make_billing_key(name, secret):
    if not valid_name(name):
        raise ValueError('A name is letters, digits, dots, dashes and underscores, at most 190 of them')
    if not secret:
        raise ValueError('The signing secret is empty')
    return f'{name}.{sign(name, secret)}'


def read_billing_key(key, secret):
    """The name in a key that was signed with this secret, otherwise None."""
    name, dot, signature = str(key or '').rpartition('.')
    if not dot or not secret or not valid_name(name):
        return None
    return name if hmac.compare_digest(signature, sign(name, secret)) else None


if __name__ == '__main__':
    import os
    import sys

    if len(sys.argv) != 2 or not os.getenv('GATEWAY_SIGNING_SECRET'):
        sys.exit('Usage: GATEWAY_SIGNING_SECRET=... python -m firecrawl_gateway.keys <name>')
    print(make_billing_key(sys.argv[1], os.environ['GATEWAY_SIGNING_SECRET']))
