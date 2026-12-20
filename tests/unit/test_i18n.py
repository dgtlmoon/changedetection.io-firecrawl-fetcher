"""The plugin's own translations: the catalogs that are shipped, and what `_()` gives where there is no page."""
import pathlib
import re

from babel.messages import mofile, pofile

from changedetectionio_firecrawl_fetcher import i18n

TRANSLATIONS = pathlib.Path(i18n.DIRECTORY)
PLACEHOLDER = re.compile(r'%\((\w+)\)s')


def catalogs():
    found = sorted(TRANSLATIONS.glob(f'*/LC_MESSAGES/{i18n.DOMAIN}.po'))
    assert found, 'no language is shipped'
    return found


def as_pairs(catalog):
    """A plural is a list in one and a tuple in the other"""
    def flat(value):
        return value if isinstance(value, str) else tuple(value)
    return {flat(m.id): flat(m.string) for m in catalog if m.id}


def test_without_a_page_the_text_is_the_english_one():
    """A check in a worker, a log line: no page, so no language."""
    assert i18n.locale() == ''
    assert i18n.gettext('Checks per day') == 'Checks per day'
    assert i18n.gettext('%(number)s left', number=42) == '42 left'
    # No variables: a "%" is a "%"
    assert i18n.gettext('100% of it') == '100% of it'
    assert i18n.ngettext('%(day)s: %(num)s check', '%(day)s: %(num)s checks', 1, day='Monday') == 'Monday: 1 check'
    assert i18n.ngettext('%(day)s: %(num)s check', '%(day)s: %(num)s checks', 3, day='Monday') == 'Monday: 3 checks'
    assert i18n.N_('needed') == 'needed'


def test_each_language_is_whole_and_keeps_the_placeholders():
    """Every text of the template is in each language, translated, with the same %(names)s: a missing one would be a
    KeyError on the page, for that language only."""
    template = pofile.read_po((TRANSLATIONS / f'{i18n.DOMAIN}.pot').open('rb'))
    wanted = {m.id if isinstance(m.id, str) else m.id[0] for m in template if m.id}
    assert len(wanted) > 90
    for path in catalogs():
        language = path.parent.parent.name
        catalog = pofile.read_po(path.open('rb'), locale=language)
        assert not catalog.fuzzy, language
        have = {}
        for message in catalog:
            if message.id:
                assert not message.fuzzy, (language, message.id)
                ids = [message.id] if isinstance(message.id, str) else list(message.id)
                strings = [message.string] if isinstance(message.string, str) else list(message.string)
                assert all(strings), (language, message.id)
                for string in strings:
                    assert set(PLACEHOLDER.findall(string)) <= set(PLACEHOLDER.findall(' '.join(ids))), (language, message.id)
                    # What is left after the placeholders has no "%" that the formatting would trip over
                    assert '%' not in PLACEHOLDER.sub('', string), (language, message.id)
                have[ids[0]] = strings
        assert set(have) == wanted, (language, wanted ^ set(have))


def test_the_compiled_catalog_is_the_translated_one():
    """The .mo is what is read: it is the .po, compiled. `python setup.py compile_catalog` after a change."""
    for path in catalogs():
        language = path.parent.parent.name
        translated = pofile.read_po(path.open('rb'), locale=language)
        compiled = mofile.read_mo(path.with_suffix('.mo').open('rb'))
        assert as_pairs(compiled) == as_pairs(translated), language
