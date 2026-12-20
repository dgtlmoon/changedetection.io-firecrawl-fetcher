"""The plugin's own translations: translations/<language>/LC_MESSAGES/firecrawl_fetcher.mo, shipped with it.

changedetection.io has one catalog of its own messages and no way for a plugin to add to it, and a plugin should not
be able to change the app's own wording either. So the plugin has its own catalog, under its own name, and asks it
first. What is not in it is asked of changedetection.io's catalog, which gives the English back when it has none:

- on the plugin's pages `_()` in the templates is this one (see plugin.py), and base.html, which those pages are
  drawn in, asks for the app's own messages through the same `_()`
- a word that the app already has ("Save", "Edit") needs no second translation here

The language is the one changedetection.io chose for the page. Languages are folders named as the app names them
(`de`, `pt_BR`, `zh_Hant_TW`). See translations/README.md for how to add one.
"""
import os

DOMAIN = 'firecrawl_fetcher'
DIRECTORY = os.path.join(os.path.dirname(__file__), 'translations')

# language -> its catalog, read once
_catalogs = {}


def locale():
    """The language of the page that is being drawn, '' when there is none (a check in a worker, a test without a page)."""
    try:
        from flask import has_request_context
        from flask_babel import get_locale
        return str(get_locale() or '') if has_request_context() else ''
    except Exception:
        return ''


def _catalog():
    language = locale()
    if language not in _catalogs:
        if language:
            from babel import support
            _catalogs[language] = support.Translations.load(DIRECTORY, [language], DOMAIN)
        else:
            # No page, no language: nothing to read, and nothing of changedetection.io is needed for it
            import gettext as no_language
            _catalogs[language] = no_language.NullTranslations()
    return _catalogs[language]


def _from_the_app(string, plural=None, n=None):
    """changedetection.io's own catalog, the string itself when it is not there or there is no app to ask."""
    try:
        from flask import has_request_context
        if has_request_context():
            import flask_babel
            return flask_babel.ngettext(string, plural, n) if plural is not None else flask_babel.gettext(string)
    except Exception:
        pass
    return string if plural is None or n == 1 else plural


def gettext(string, **variables):
    """`_('Checks left of %(plan)s', plan=...)`. Without variables the text is given as it is, a "%" in it is a "%"."""
    translated = _catalog().gettext(string)
    if translated == string:
        translated = _from_the_app(string)
    return translated % variables if variables else translated


def ngettext(singular, plural, n, **variables):
    """`ngettext('%(num)s check', '%(num)s checks', n)`: `num` is n unless given."""
    translated = _catalog().ngettext(singular, plural, n)
    if translated in (singular, plural):
        translated = _from_the_app(singular, plural, n)
    variables.setdefault('num', n)
    return translated % variables


def N_(string):
    """Marks a text for translation where it is written, it is translated where it is shown (`_(text)`)."""
    return string


def reset():
    """For tests"""
    _catalogs.clear()


_ = gettext
