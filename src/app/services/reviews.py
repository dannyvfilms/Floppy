"""Published reviews: a note is a review once its owner publishes it (#2449).

The note text stays on the existing tracking row (Movie, TV, Season,
Episode plays, Music, Album/Artist trackers, Podcast and the rest) so the
existing Markdown editor, rewatch association, rating and dates are the
review's content with no second copy to drift. This module is the one
place that knows every note-bearing row, resolves a durable review link
back to its row, and decides who may see it. Visibility is enforced here
on the server; templates only render what this module hands them.
"""

import re
import uuid

from django.urls import reverse
from django.utils.translation import gettext, gettext_noop

from app import image_cache
from app.models import (
    TV,
    AlbumTracker,
    Anime,
    ArtistTracker,
    BasicMedia,
    BoardGame,
    Book,
    Comic,
    ComicIssue,
    Episode,
    Game,
    Manga,
    Movie,
    Music,
    Podcast,
    PodcastShowTracker,
    Season,
    Video,
)
from app.models.choices import MediaTypes, ReviewVisibility
from users.templatetags.user_tags import user_date_format

# Every model whose `notes` field can be published as a review, keyed by a
# stable kind slug used for display labels and owner manage links.
REVIEW_MODELS = [
    ("movie", Movie),
    ("tv", TV),
    ("season", Season),
    ("episode", Episode),
    ("anime", Anime),
    ("manga", Manga),
    ("game", Game),
    ("boardgame", BoardGame),
    ("book", Book),
    ("comic", Comic),
    ("comicissue", ComicIssue),
    ("basicmedia", BasicMedia),
    ("music", Music),
    ("album", AlbumTracker),
    ("artist", ArtistTracker),
    ("podcast", Podcast),
    ("podcastshow", PodcastShowTracker),
    ("video", Video),
]

KIND_LABELS = {
    "movie": gettext_noop("Movie"),
    "tv": gettext_noop("TV Show"),
    "season": gettext_noop("TV Season"),
    "episode": gettext_noop("Episode"),
    "anime": gettext_noop("Anime"),
    "manga": gettext_noop("Manga"),
    "game": gettext_noop("Game"),
    "boardgame": gettext_noop("Board Game"),
    "book": gettext_noop("Book"),
    "comic": gettext_noop("Comic"),
    "comicissue": gettext_noop("Comic Issue"),
    "basicmedia": gettext_noop("Media"),
    "music": gettext_noop("Music"),
    "album": gettext_noop("Album"),
    "artist": gettext_noop("Artist"),
    "podcast": gettext_noop("Podcast"),
    "podcastshow": gettext_noop("Podcast Show"),
    "video": gettext_noop("Video"),
}

LINK_VISIBLE = (ReviewVisibility.PUBLIC, ReviewVisibility.UNLISTED)
SORT_CHOICES = ("newest", "oldest", "highest", "title")
MEDIA_TYPE_LABELS = dict(MediaTypes.choices)


def kind_of(entry):
    """Return the registry kind slug for a note-bearing entry."""
    for kind, model in REVIEW_MODELS:
        if isinstance(entry, model):
            return kind
    return ""


def owner_of(entry):
    """Return the user whose note this is (episodes belong via their season)."""
    user = getattr(entry, "user", None)
    if user is not None:
        return user
    season = getattr(entry, "related_season", None)
    return season.user if season is not None else None


def item_of(entry):
    """Return the catalog item behind an entry, when it has one."""
    item = getattr(entry, "item", None)
    if item is not None:
        return item
    season = getattr(entry, "related_season", None)
    return getattr(season, "item", None) if season is not None else None


def entry_title(entry):
    """Return the display title for an entry across every hierarchy."""
    item = item_of(entry)
    if item is not None and getattr(entry, "item", None) is not None:
        return item.title
    album = getattr(entry, "album", None)
    if album is not None:
        return album.title
    artist = getattr(entry, "artist", None)
    if artist is not None:
        return artist.name
    show = getattr(entry, "show", None)
    if show is not None:
        return show.title
    if item is not None:
        # An episode play whose own item is missing still carries its
        # season's title; the episode number hangs off the play's item
        # when there is one.
        season = getattr(entry, "related_season", None)
        number = getattr(season, "season_number", None) if season else None
        return f"{item.title} — Season {number}" if number else item.title
    return str(entry)


def entry_image(entry):
    """Return the stored artwork value for an entry (may be empty)."""
    item = item_of(entry)
    if item is not None:
        return item.image or ""
    for related in ("album", "artist", "show"):
        target = getattr(entry, related, None)
        if target is not None:
            return getattr(target, "image", "") or ""
    return ""


def entry_media_type(entry):
    """Return the media-type slug a review belongs to for filtering."""
    item = item_of(entry)
    if item is not None and getattr(item, "media_type", None):
        return item.media_type
    return {
        "album": "music",
        "artist": "music",
        "music": "music",
        "podcastshow": "podcast",
        "podcast": "podcast",
    }.get(kind_of(entry), kind_of(entry))


def entry_date(entry):
    """Return the consumption date (falling back to when it was touched)."""
    return (
        getattr(entry, "end_date", None)
        or getattr(entry, "updated_at", None)
        or getattr(entry, "created_at", None)
    )


def is_review(entry):
    """Return whether an entry currently holds review text worth addressing."""
    if entry is None:
        return False
    if getattr(entry, "rating_only", False):
        return False
    return bool((getattr(entry, "notes", "") or "").strip())


def find_review(review_uuid):
    """Resolve a durable review link to its entry across every tracker.

    Returns None when nothing (with review text) owns the uuid, so a
    cleared or never-published note 404s instead of leaking a row.
    """
    for _kind, model in REVIEW_MODELS:
        manager = model.all_objects if model is Episode else model.objects
        entry = manager.filter(review_uuid=review_uuid).select_related().first()
        if entry is not None and is_review(entry):
            return entry
    return None


def visible_to(entry, viewer):
    """Return whether `viewer` may open this review's link.

    The owner always may. Anyone else — including anonymous visitors,
    matching how public lists and profiles already work — may open a
    public or unlisted review; private reviews 404 for everyone else.
    """
    if not is_review(entry):
        return False
    if (
        viewer is not None
        and getattr(viewer, "is_authenticated", False)
        and owner_of(entry) == viewer
    ):
        return True
    return entry.review_visibility in LINK_VISIBLE


def reviews_for_user(user, visibilities=None):
    """Collect a user's reviews across every tracker model.

    `visibilities` narrows to the given set (public only for profile
    visitors); the owner passes None to manage all of theirs.
    """
    entries = []
    for _kind, model in REVIEW_MODELS:
        manager = model.all_objects if model is Episode else model.objects
        queryset = manager.filter(user=user) if model is not Episode else (
            manager.filter(related_season__user=user)
        )
        if visibilities is not None:
            queryset = queryset.filter(review_visibility__in=visibilities)
        queryset = queryset.exclude(notes="").select_related()
        entries.extend(entry for entry in queryset if is_review(entry))
    return entries


def excerpt_text(notes, limit=220):
    """Strip Markdown/HTML to a plain-text excerpt safe for previews."""
    text = notes or ""
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"(?m)^\s{0,3}#{1,6}\s*", "", text)
    text = re.sub(r"(?m)^\s*>\s?", "", text)
    text = re.sub(r"(?m)^\s*(?:[-+*]|\d+\.)\s+", "", text)
    text = re.sub(r"[*_`~]", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > limit:
        text = text[: limit - 1].rsplit(" ", 1)[0] + "…"
    return text


def review_context(entry):
    """Build the presentation dict every review surface renders from."""
    owner = owner_of(entry)
    contains_spoilers = bool(getattr(entry, "review_contains_spoilers", False))
    score = getattr(entry, "score", None)
    return {
        "entry": entry,
        "kind": kind_of(entry),
        "kind_label": KIND_LABELS.get(kind_of(entry), ""),
        "title": entry_title(entry),
        "image": entry_image(entry),
        "media_type": entry_media_type(entry),
        "score": score,
        "score_display": (
            str(int(score)) if score is not None and score == int(score) else (
                str(score) if score is not None else ""
            )
        ),
        "date": entry_date(entry),
        "visibility": entry.review_visibility,
        "visibility_label": str(ReviewVisibility(entry.review_visibility).label),
        "contains_spoilers": contains_spoilers,
        "author_username": owner.username if owner else "",
        # Spoiler text never enters list/metadata payloads; the detail
        # page asks the reader to reveal it explicitly instead.
        "excerpt": "" if contains_spoilers else excerpt_text(entry.notes),
        "notes": entry.notes,
        "review_uuid": entry.review_uuid,
    }


def set_review_publication(entry, visibility, contains_spoilers):
    """Publish, unlist or unpublish a note, keeping its durable uuid."""
    if visibility not in ReviewVisibility.values:
        message = f"Unknown review visibility: {visibility!r}"
        raise ValueError(message)
    if visibility != ReviewVisibility.PRIVATE and not is_review(entry):
        message = "A review needs note text before it can be published."
        raise ValueError(message)
    if not getattr(entry, "review_uuid", None):
        entry.review_uuid = uuid.uuid4()
    entry.review_visibility = visibility
    entry.review_contains_spoilers = bool(contains_spoilers)
    entry.save(
        update_fields=["review_visibility", "review_contains_spoilers", "review_uuid"]
    )
    return entry


def remove_review(entry):
    """Delete the review link; the private note itself stays in the library.

    Rotating the uuid kills every previously shared link for good, where
    unpublishing (private) keeps the same address usable by the owner.
    """
    entry.review_visibility = ReviewVisibility.PRIVATE
    entry.review_contains_spoilers = False
    entry.review_uuid = uuid.uuid4()
    entry.save(
        update_fields=["review_visibility", "review_contains_spoilers", "review_uuid"]
    )
    return entry


def review_path(entry):
    """Return the link to a shared review, or nothing while it is private."""
    if not is_review(entry) or entry.review_visibility not in LINK_VISIBLE:
        return ""
    return reverse("review_detail", kwargs={"review_uuid": entry.review_uuid})


def form_payload(entry):
    """Return the sharing state the tracking form edits next to a note."""
    return {
        "visibility": getattr(entry, "review_visibility", ReviewVisibility.PRIVATE),
        "spoilers": bool(getattr(entry, "review_contains_spoilers", False)),
        "url": review_path(entry) if entry is not None else "",
    }


def form_labels():
    """Return the translated copy for the shared sharing section."""
    return {
        "title": gettext("Sharing"),
        "visibility": gettext("Visibility"),
        "private": gettext("Private"),
        "unlisted": gettext("Unlisted"),
        "public": gettext("Public"),
        "spoilers": gettext("Spoilers"),
        "share": gettext("Share link"),
        "copied": gettext("Link copied"),
        "shareFailed": gettext("Couldn't share"),
        "privateHelp": gettext("Only you can read this note."),
        "unlistedHelp": gettext("Anyone with the link can read it."),
        "publicHelp": gettext(
            "Anyone with the link can read it. It also appears on your profile."
        ),
        "emptyHelp": gettext("Write a note to share it."),
    }


def assign_submitted(entry, data):
    """Set the sharing choice posted alongside a note, if the form sent one.

    Every tracking form calls this from `save()`, so the note and who can read
    it are written together. A cleared note falls back to private.
    """
    visibility = data.get("review_visibility")
    if visibility not in ReviewVisibility.values:
        return False
    if not is_review(entry):
        visibility = ReviewVisibility.PRIVATE
    entry.review_visibility = visibility
    entry.review_contains_spoilers = str(
        data.get("review_contains_spoilers", "")
    ).lower() in ("1", "on", "true")
    return True


def list_props(reviews, viewer, *, show_visibility):
    """Serialize review contexts for the shared browsable list.

    Spoiler text never reaches the excerpt, so searching cannot reveal it.
    """
    cards = []
    for review in reviews:
        meta = [gettext(review["kind_label"])]
        if review["date"]:
            meta.append(str(user_date_format(review["date"], viewer)))
        if review["score_display"]:
            meta.append(f"★ {review['score_display']}")
        badges = []
        if show_visibility:
            badges.append(review["visibility_label"])
        if review["contains_spoilers"]:
            badges.append(gettext("Contains spoilers"))
        image = review["image"]
        cards.append(
            {
                "id": str(review["review_uuid"]),
                "href": reverse(
                    "review_detail", kwargs={"review_uuid": review["review_uuid"]}
                ),
                "title": review["title"],
                "meta": " · ".join(meta),
                "badges": badges,
                "excerpt": review["excerpt"],
                "image": image_cache.rewrite_image_url(image) if image else "",
                "type": review["media_type"],
                "typeLabel": str(MEDIA_TYPE_LABELS.get(review["media_type"], "")),
                "date": review["date"].timestamp() if review["date"] else None,
                "score": float(review["score"]) if review["score"] is not None else None,
            }
        )
    return cards


def list_labels():
    """Return the translated copy for the review list."""
    return {
        "search": gettext("Search"),
        "type": gettext("Type"),
        "sort": gettext("Sort"),
        "allTypes": gettext("All types"),
        "newest": gettext("Newest"),
        "oldest": gettext("Oldest"),
        "highest": gettext("Top rated"),
        "title": gettext("Title"),
        "noMatches": gettext("No matching reviews"),
    }


def apply_reviews_query(entries, query="", media_type="", sort="newest"):
    """Filter and sort review presentation dicts for the browse surface."""
    results = list(entries)
    if media_type and media_type != "all":
        results = [r for r in results if r["media_type"] == media_type]
    if query:
        needle = query.casefold()
        results = [
            r
            for r in results
            if needle in r["title"].casefold() or needle in r["notes"].casefold()
        ]
    if sort == "oldest":
        results.sort(
            key=lambda r: (
                r["date"] is None,
                r["date"].timestamp() if r["date"] else 0,
                r["title"].casefold(),
            )
        )
    elif sort == "highest":
        results.sort(
            key=lambda r: (
                r["score"] is None,
                -(r["score"] or 0),
                r["title"].casefold(),
            )
        )
    elif sort == "title":
        results.sort(key=lambda r: r["title"].casefold())
    else:  # newest first; undated reviews settle by title so order is stable
        results.sort(
            key=lambda r: (
                r["date"] is None,
                -(r["date"].timestamp() if r["date"] else 0),
                r["title"].casefold(),
            )
        )
    return results
