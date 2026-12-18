"""What is set on the Firecrawl page rather than by an environment variable: {datastore}/firecrawl_fetcher-settings.json.

Held in memory after the first read, a failed fetch asks for it every time."""
import json
import os
import threading

FILE_NAME = 'firecrawl_fetcher-settings.json'
_lock = threading.Lock()
# datastore path -> settings
_loaded = {}


def load(datastore_path):
    if not datastore_path:
        return {}
    with _lock:
        if datastore_path not in _loaded:
            try:
                with open(os.path.join(datastore_path, FILE_NAME), encoding='utf-8') as f:
                    data = json.load(f)
            except (OSError, ValueError):
                data = {}
            _loaded[datastore_path] = data if isinstance(data, dict) else {}
        return dict(_loaded[datastore_path])


def save(datastore_path, **changes):
    current = load(datastore_path)
    current.update(changes)
    path = os.path.join(datastore_path, FILE_NAME)
    with _lock:
        with open(path + '.tmp', 'w', encoding='utf-8') as f:
            json.dump(current, f, indent=2)
        os.replace(path + '.tmp', path)
        _loaded[datastore_path] = current
    return dict(current)


def reset():
    """For tests"""
    with _lock:
        _loaded.clear()
