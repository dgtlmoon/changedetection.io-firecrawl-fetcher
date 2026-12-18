FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY firecrawl_gateway ./firecrawl_gateway

RUN useradd --system --no-create-home gateway
USER gateway

EXPOSE 80
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1/healthz', timeout=4)"

# One process: who is fetching right now is counted in memory. The threads are the requests that wait for Firecrawl,
# the timeout is longer than the longest scrape
# No control socket: gunicorn would put it in the home folder, which this user does not have, and nothing here uses it
CMD ["gunicorn", "--workers", "1", "--threads", "128", "--worker-class", "gthread", "--timeout", "400", \
     "--bind", "0.0.0.0:80", "--access-logfile", "-", "--no-control-socket", "firecrawl_gateway.wsgi:app"]
