"""Tag from Plex playlists: choose a server and playlists, then preview.

Every reply is JSON for the shared provider Import tab (web and native); a
refusal is ``{"error": ...}`` so both show it where the person is. Nothing
here writes to Floppy or to Plex.
"""

from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.http import JsonResponse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_POST

from integrations import plex as plex_api
from integrations import plex_playlist_tags
from integrations.models import PlexAccount
from integrations.safe_fetch import UnsafeUrlError

# Long enough to cover a request that hits the web worker's timeout.
PREVIEW_LOCK_SECONDS = 300


def _error(message):
    return JsonResponse({"error": str(message)})


def _reply(request, action):
    """Reply with ``action(account)``, or say why Plex could not be read."""
    account = PlexAccount.objects.filter(user=request.user).first()
    if account is None or not account.plex_token:
        return _error(_("Connect Plex first."))
    try:
        return JsonResponse(action(account))
    except plex_playlist_tags.PlaylistTagsError as error:
        return _error(error)
    except plex_api.PlexAuthError:
        return _error(_("Plex rejected the saved token. Reconnect Plex."))
    except (plex_api.PlexClientError, UnsafeUrlError):
        return _error(_("Plex could not be reached. Try again."))


@login_required
@require_GET
def targets(request):
    """Return the saved servers that have a music library."""
    return _reply(
        request,
        lambda account: {"servers": plex_playlist_tags.list_servers(account)},
    )


@login_required
@require_POST
def playlists(request):
    """Return the chosen server's audio playlists."""
    return _reply(
        request,
        lambda account: {
            "playlists": plex_playlist_tags.list_playlists(
                account, request.POST.get("machine_identifier", "")
            ),
        },
    )


@login_required
@require_POST
def preview(request):
    """Return how the ticked playlists match the user's music. Writes nothing."""
    ids = [
        value
        for value in request.POST.get("playlists", "").split(",")
        if value.strip()
    ]
    lock = f"plex_playlist_tags:{request.user.pk}"
    if not cache.add(lock, 1, timeout=PREVIEW_LOCK_SECONDS):
        return _error(_("A preview is already running. Wait for it to finish."))
    try:
        return _reply(
            request,
            lambda account: _payload(
                plex_playlist_tags.build_preview(
                    request.user,
                    account,
                    request.POST.get("machine_identifier", ""),
                    ids,
                )
            ),
        )
    finally:
        cache.delete(lock)


def _payload(previews):
    return {
        "playlists": [
            {
                "title": item.title,
                "total": item.total,
                "matched": [
                    {
                        "title": title,
                        "reason": "; ".join(
                            " · ".join(
                                part
                                for part in (track.title, track.artist, track.album)
                                if part
                            )
                            for track in tracks
                        ),
                    }
                    for title, tracks in item.matched
                ],
                "unmatched": [{"title": title} for title in item.unmatched],
                "unclear": [{"title": title} for title in item.unclear],
            }
            for item in previews
        ],
    }
