"""For gunicorn: firecrawl_gateway.wsgi:app"""
from . import create_app

app = create_app()
