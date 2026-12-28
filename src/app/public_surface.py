"""Request paths a signed-out visitor needs to see a shared list.

A public or link-shared list page is only the HTML at ``/list/<slug>``. Its
styles, scripts, translations and cover art come from other paths. A gateway
that sits in front of Floppy (Cloudflare Zero Trust, Authelia forward auth,
an nginx ``auth_request``) has to let all of them through, or the page loads
unstyled or with broken posters.

This is the single list of those paths. ``manage.py floppy_public_paths``
prints it, the deployment guide points at it, and a test loads a public list
page anonymously and fails if the page starts using a path that is not here.
"""

from __future__ import annotations

# Paths are prefixes: ``/static/`` covers everything below it.
PUBLIC_LIST_PATHS: tuple[tuple[str, str], ...] = (
    ("/list/", "the list page and its /rss and /json feeds"),
    ("/static/", "CSS, JavaScript, icons and the logo"),
    ("/jsi18n/", "translation script loaded in the page head"),
    ("/image-cache/", "cached cover art"),
    ("/covers/", "covers uploaded to this server"),
    ("/serviceworker.js", "service worker"),
    ("/site.webmanifest", "installed app manifest"),
)


def public_list_prefixes() -> tuple[str, ...]:
    """Return just the path prefixes."""
    return tuple(path for path, _purpose in PUBLIC_LIST_PATHS)
