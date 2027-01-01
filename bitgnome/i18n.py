"""Interface translations for the GNOME frontend.

Source strings are written in Spanish, so a Spanish session needs no catalog
at all. Any other language resolves through gettext, both from the catalogue
the package installs in ``/usr/share/locale`` and from the one shipped next to
this module, which is what a checkout uses. What no catalogue translates is
shown in English, not in the source language (#557).

``BACKINTIME_GNOME_LANG`` pins the language regardless of the session locale.
That is what the screenshot script and the tests use to get a stable language.
"""
import gettext
import os

DOMAIN = 'backintime-gnome'
LANGUAGE_VAR = 'BACKINTIME_GNOME_LANG'
SOURCE = 'es'
_HERE = os.path.dirname(os.path.abspath(__file__))
_LOCALEDIRS = (os.path.join(_HERE, 'locale'),
               os.path.join(_HERE, os.pardir, 'po', 'locale'),
               '/usr/share/locale',
               '/usr/local/share/locale')


def _variants(code):
    """The catalogue names for a locale: ``pt_BR.UTF-8`` is pt_BR, then pt."""
    for separator in ('.', '@'):
        code = (code or '').split(separator)[0]
    code = code.strip()
    if code in ('', 'C', 'POSIX'):
        return []
    return list(dict.fromkeys([code, code.split('_')[0]]))


def languages():
    """The languages to try, in the order the session prefers them."""
    explicit = _variants(os.environ.get(LANGUAGE_VAR, ''))
    if explicit:
        return explicit
    try:
        from gi.repository import GLib
        names = GLib.get_language_names() or []
    except Exception:                     # noqa: BLE001
        import locale as _locale
        names = [_locale.getlocale()[0] or '']
    return list(dict.fromkeys(
        code for name in names for code in _variants(name)))


def _catalogue(lang):
    for base in _LOCALEDIRS:
        try:
            return gettext.translation(DOMAIN, localedir=base,
                                       languages=[lang], fallback=False)
        except (OSError, FileNotFoundError, ValueError):
            continue
    return None


def load(lang=None):
    """Return the translation for ``lang``, or for the session's languages."""
    found = []
    for code in (_variants(lang) or languages()) + ['en']:
        if code == SOURCE:
            # The strings in the code already are this language.
            break
        catalogue = _catalogue(code)
        if catalogue is not None:
            found.append(catalogue)
    if not found:
        return gettext.NullTranslations()
    for other in found[1:]:
        found[0].add_fallback(other)
    return found[0]


_TRANSLATION = load()
_ = _TRANSLATION.gettext
ngettext = _TRANSLATION.ngettext


def upper(text):
    """Capitals for a title. Turkish writes the capital of i with its dot."""
    if _TRANSLATION.info().get('language') == 'tr':
        text = text.replace('i', 'İ')
    return text.upper()
