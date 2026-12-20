# Translations of the plugin

The plugin ships its own translations, apart from those of changedetection.io: one catalog for each language, named
`firecrawl_fetcher`. The language shown is the one chosen in changedetection.io. A text that has no translation here is
asked of changedetection.io's own catalog, and is shown in English when that has none either.

Everything a person reads goes through `_()`, in the templates and in the Python (`from .i18n import _`). A sentence is
kept whole, with a link or an icon inside it as a `%(name)s`, never cut around it. "Watch" is a monitor of a web page,
never a clock.

After a change to the texts, from the top of the repository:

```bash
python setup.py extract_messages   # the texts, to firecrawl_fetcher.pot
python setup.py update_catalog     # into every language's .po
python setup.py compile_catalog    # .po to the .mo that is read
```

A new language, named as changedetection.io names it (`cs`, `pt_BR`, `zh_Hant_TW`):

```bash
python setup.py init_catalog -l cs
```

Translate its `.po`, compile, and commit the `.pot`, the `.po` and the `.mo`. The options are in `setup.cfg`, the same
ones changedetection.io uses.
