"""Every service ratings can be synced with, and what differs between them."""

from dataclasses import dataclass

from django.utils.translation import gettext_noop


@dataclass(frozen=True)
class RatingService:
    """The words and facts the shared pages need about one service."""

    label: str
    #: One phone line (C-ROW) about what is and is not covered.
    note: str = ""
    #: One phone line under the send switch.
    send_help: str = gettext_noop("Sends later edits, not past ones.")
    #: False where another sync already sends, or writing is not offered.
    sends: bool = True
    #: True where Floppy signs in from the rating forms themselves.
    own_login: bool = False


SERVICES = {
    "tmdb": RatingService(
        "TMDB",
        note=gettext_noop("Season ratings stay in Floppy."),
        send_help=gettext_noop("TMDB may drop rated titles from watchlist."),
    ),
    "trakt": RatingService(
        "Trakt",
        send_help=gettext_noop("Trakt may drop rated titles from watchlist."),
        own_login=True,
    ),
    "mal": RatingService(
        "MyAnimeList",
        note=gettext_noop("MyAnimeList sync already sends scores."),
        sends=False,
    ),
    "hardcover": RatingService(
        "Hardcover", note=gettext_noop("Only books in your Hardcover library.")
    ),
    "mangabaka": RatingService(
        "MangaBaka", note=gettext_noop("Only series in your MangaBaka library.")
    ),
    "mangaupdates": RatingService(
        "MangaUpdates",
        note=gettext_noop("Large libraries take several runs."),
        own_login=True,
    ),
    "musicbrainz": RatingService(
        "MusicBrainz",
        note=gettext_noop("Tracks only. Large libraries are slow."),
        own_login=True,
    ),
    "tvmaze": RatingService(
        "TVmaze",
        note=gettext_noop("Needs TVmaze Premium."),
        own_login=True,
    ),
}

