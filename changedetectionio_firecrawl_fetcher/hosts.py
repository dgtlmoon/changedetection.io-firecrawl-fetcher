"""The sites that always go through Firecrawl: {datastore}/firecrawl-hosts.txt, written by whoever runs the install.

One hostname pattern per line, with * and ? as wildcards, # starts a comment:

    *.amazon.*
    www.costco.com

"*.example.com" is also example.com itself. No file, nothing happens. It is read again when it changes, a check only
looks at the file's time."""
import fnmatch
import os
import threading
from urllib.parse import urlsplit

FILE_NAME = 'firecrawl-hosts.txt'
MAX_PATTERNS = 2000
_lock = threading.Lock()
# file path -> (mtime, patterns)
_read = {}


def parse(text):
    patterns = []
    for line in text.splitlines():
        pattern = line.split('#', 1)[0].strip().lower()
        # Somebody pasted an address: only its hostname counts
        if '://' in pattern:
            pattern = pattern.split('://', 1)[1]
        pattern = pattern.split('/', 1)[0]
        if pattern and pattern not in patterns:
            patterns.append(pattern)
    return patterns[:MAX_PATTERNS]


def patterns(datastore_path):
    if not datastore_path:
        return []
    path = os.path.join(datastore_path, FILE_NAME)
    try:
        mtime = os.stat(path).st_mtime_ns
    except OSError:
        return []
    with _lock:
        known = _read.get(path)
        if not known or known[0] != mtime:
            try:
                with open(path, encoding='utf-8', errors='replace') as f:
                    known = (mtime, parse(f.read()))
            except OSError:
                known = (mtime, [])
            _read[path] = known
        return list(known[1])


def hostname(url):
    try:
        return (urlsplit(url or '').hostname or '').lower()
    except ValueError:
        return ''


def matching(url, datastore_path):
    """The pattern that the address' hostname matches, or None."""
    host = hostname(url)
    if not host:
        return None
    for pattern in patterns(datastore_path):
        if fnmatch.fnmatchcase(host, pattern) or (pattern.startswith('*.') and host == pattern[2:]):
            return pattern
    return None
