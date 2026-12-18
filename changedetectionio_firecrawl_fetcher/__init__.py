"""Firecrawl as a fetch method for changedetection.io, for the sites that block other browsers.

Set FIRECRAWL_API_KEY, pick "Firecrawl" as the fetch method of a watch. The sidebar icon opens an overview: what is
left, what was spent and on which watches, and what to set when the key is missing. See the README.

    plugin.py    the hooks and pages, what changedetection.io loads
    fetcher.py   the fetch method
    client.py    the two calls to the Firecrawl API
    usage.py     what is left, and what this install spent
    config.py    the environment variables
"""
