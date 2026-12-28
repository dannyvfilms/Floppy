"""Who may open a title someone created themselves.

A manual title has no owner column and its catalog row is stored once for the
whole server, so every route that accepts an id has to ask before it reads,
links or changes one. ``ManualTitleAccessMiddleware`` (web) and
``CanOpenManualTitle`` (API) ask for every address in a URL; code that takes an
id from a request body uses the helpers here. A title the viewer may not open
answers exactly like one that does not exist. See
``docs/architecture/manual-title-access.md``.
"""

from django.apps import apps
from django.db.models import Q
from django.http import Http404

from app.models import (
    CollectionEntry,
    Item,
    MediaTypes,
    PodcastEpisode,
    PodcastShow,
    SharedWatch,
    Sources,
    WatchState,
)

SHOW_TYPES = (MediaTypes.TV.value, MediaTypes.SEASON.value, MediaTypes.EPISODE.value)


def _signed_in(user):
    return user is not None and getattr(user, "is_authenticated", False)


def _title_types(media_type):
    """Return the item types stored under one title's address."""
    if media_type in SHOW_TYPES:
        return SHOW_TYPES
    if media_type == MediaTypes.ANIME.value:
        # An anime library title is a flat entry or a show with seasons.
        return (media_type, *SHOW_TYPES)
    return (media_type,)


def title_items(media_type, media_id):
    """Return every stored row of one manual title: a show with its episodes."""
    return Item.objects.filter(
        source=Sources.MANUAL.value,
        media_id=str(media_id),
        media_type__in=_title_types(media_type),
    )


def manual_trackers(media_type, media_id):
    """Return one queryset of tracking rows per kind stored for a manual title."""
    items = title_items(media_type, media_id)
    # An episode row has no user of its own; its season row covers it.
    return [
        apps.get_model("app", kind).objects.filter(item__in=items.filter(media_type=kind))
        for kind in _title_types(media_type)
        if kind in MediaTypes.values and kind != MediaTypes.EPISODE.value
    ]


def may_use_manual_title(user, media_type, media_id):
    """Whether this viewer may add their own entry to an existing manual title.

    Manual items have no owner column: a title belongs to whoever tracks it.
    A copy in the viewer's collection also counts while nobody else tracks the
    title, so collecting another person's title by id does not open it.
    """
    trackers = manual_trackers(media_type, media_id)
    if any(rows.filter(user=user).exists() for rows in trackers):
        return True
    items = title_items(media_type, media_id)
    return (
        CollectionEntry.objects.filter(user=user, item__in=items).exists()
        and not any(rows.exists() for rows in trackers)
    )


def _first_added_by(rows, field="user"):
    # Row order, not a date: a person can edit or import dates.
    return rows.order_by("pk").values_list(field, flat=True).first()


def may_change_original(user, item):
    """Whether this viewer's edit changes the title itself, for everyone who has it.

    A manual title is its creator's. When none is recorded (an older title, or
    the account is gone), that is the first person who added it and still has
    it. Anyone else edits their own view. Provider titles always answer True.
    """
    if item.source != Sources.MANUAL.value:
        return True
    if not _signed_in(user):
        return False
    creator = item.created_by_id or _first_holder(item)
    return creator is None or creator == user.pk


def _first_holder(item):
    owner = "related_season__user" if item.media_type == MediaTypes.EPISODE.value else "user"
    return _first_added_by(
        apps.get_model("app", item.media_type).objects.filter(item=item), owner,
    ) or _first_added_by(CollectionEntry.objects.filter(item=item))


def record_creators(items):
    """Store who made these manual titles, where nobody is recorded yet."""
    for item in items:
        if item.source != Sources.MANUAL.value or item.created_by_id:
            continue
        if creator := _first_holder(item):
            Item.objects.filter(pk=item.pk, created_by=None).update(created_by=creator)
            item.created_by_id = creator


def may_change_original_show(user, show):
    """Whether this viewer manages the episodes of a manual podcast show."""
    return (
        show.source == Sources.MANUAL.value
        and _signed_in(user)
        and (show.created_by_id or _first_added_by(show.trackers.all())) == user.pk
        and show.trackers.filter(user=user).exists()
    )


def _shared_in_a_list(user, items, season_number, episode_number):
    """Whether a list this viewer can open holds the title, or what contains it.

    A listed show opens its seasons and episodes. A listed season or episode
    does not open the rest of the show.
    """
    from lists.models import LINK_VISIBLE_VISIBILITIES, CustomListItem

    address = Q(season_number__isnull=True)
    if season_number is not None:
        address |= Q(season_number=season_number, episode_number__isnull=True)
        if episode_number is not None:
            address |= Q(season_number=season_number, episode_number=episode_number)
    readable = Q(custom_list__visibility__in=LINK_VISIBLE_VISIBILITIES)
    if _signed_in(user):
        readable |= (
            Q(custom_list__owner=user)
            | Q(custom_list__collaborators=user)
            | Q(custom_list__viewers=user)
        )
    return CustomListItem.objects.filter(readable, item__in=items.filter(address)).exists()


def _in_podcast_library(user, media_id):
    """Whether the viewer follows the show, or listened to it, by show or episode id."""
    shows = PodcastShow.objects.filter(
        Q(podcast_uuid=str(media_id))
        | Q(pk__in=PodcastEpisode.objects.filter(episode_uuid=str(media_id)).values("show_id")),
        source=Sources.MANUAL.value,
    )
    return any(can_open_podcast_show(user, show) for show in shows)


def can_open_manual_title(
    user, media_type, media_id, season_number=None, episode_number=None,
):
    """Whether this viewer may read a manual title at this address.

    Their own library, collection, play state and lists open it, and so does
    what another person shared on purpose: a list the viewer can read, or a
    watch they were invited to. An unknown id is False too, so callers answer
    both the same way.
    """
    items = title_items(media_type, media_id)
    if _signed_in(user):
        if any(
            rows.filter(user=user).exists() for rows in manual_trackers(media_type, media_id)
        ):
            return True
        if media_type == MediaTypes.PODCAST.value and _in_podcast_library(user, media_id):
            return True
        if (
            items.filter(created_by=user).exists()
            or CollectionEntry.objects.filter(user=user, item__in=items).exists()
            or WatchState.objects.filter(user=user, item__in=items).exists()
            or SharedWatch.objects.filter(recipient=user, item__in=items)
            .exclude(state=SharedWatch.State.DECLINED)
            .exists()
        ):
            return True
    return _shared_in_a_list(user, items, season_number, episode_number)


def can_open_item(user, item):
    """Whether this viewer may open a stored item. Provider titles are public."""
    if item.source != Sources.MANUAL.value:
        return True
    return can_open_manual_title(
        user, item.media_type, item.media_id, item.season_number, item.episode_number,
    )


def openable_item(user, item_id, queryset=None):
    """Return the item with this id, or None when it is missing or not theirs to open."""
    rows = Item.objects.all() if queryset is None else queryset
    try:
        item = rows.filter(pk=item_id).first()
    except (TypeError, ValueError):
        return None
    return item if item is not None and can_open_item(user, item) else None


def openable_item_or_404(user, item_id, queryset=None):
    """Return the item with this id, or 404 the same way for missing and private."""
    item = openable_item(user, item_id, queryset)
    if item is None:
        msg = "No Item matches the given query."
        raise Http404(msg)
    return item


def library_items(user, items):
    """Leave out manual titles that are not in the viewer's own library.

    One statement, for a search over the whole catalog.
    """
    mine = Q(pk__in=CollectionEntry.objects.filter(user=user).values("item"))
    for kind in MediaTypes.values:
        owner = "related_season__user" if kind == MediaTypes.EPISODE.value else "user"
        rows = apps.get_model("app", kind).objects.filter(**{owner: user})
        mine |= Q(pk__in=rows.values("item"))
    return items.filter(~Q(source=Sources.MANUAL.value) | mine)


def openable_item_ids(user, item_ids):
    """Drop manual titles the viewer may not open from a bulk selection."""
    # A selection is nearly always the viewer's own library: settle that in one
    # query, and ask about the rest one by one.
    rows = Item.objects.filter(pk__in=item_ids)
    unproven = rows.filter(source=Sources.MANUAL.value).exclude(
        pk__in=library_items(user, rows).values("pk"),
    )
    hidden = {item.pk for item in unproven.order_by() if not can_open_item(user, item)}
    return [item_id for item_id in item_ids if item_id not in hidden]


def can_open_podcast_show(user, show):
    """Whether this viewer may open a podcast show. Feed-backed shows are public."""
    if show.source != Sources.MANUAL.value:
        return True
    if _signed_in(user) and (
        show.trackers.filter(user=user).exists()
        or show.podcast_entries.filter(user=user).exists()
    ):
        return True
    # A listed show is stored as an item under the show's own id.
    return _shared_in_a_list(
        user, title_items(MediaTypes.PODCAST.value, show.podcast_uuid), None, None,
    )


def openable_podcast_show(user, show_id):
    """Return the show with this id, or None when it is missing or not theirs to open."""
    try:
        show = PodcastShow.objects.filter(pk=show_id).first()
    except (TypeError, ValueError):
        return None
    return show if show is not None and can_open_podcast_show(user, show) else None


def openable_podcast_show_or_404(user, show_id):
    """Return the show with this id, or 404 the same way for missing and private."""
    show = openable_podcast_show(user, show_id)
    if show is None:
        msg = "No PodcastShow matches the given query."
        raise Http404(msg)
    return show


def address_is_hidden(user, address):
    """Whether a route's captured values name a manual title this viewer may not open.

    ``address`` is a URL's keyword arguments, or a form's values. Anything that
    does not name a stored manual title or item is not this check's business.
    """
    media_type = address.get("media_type") or address.get("parent_media_type")
    if "season_number" in address and not media_type:
        media_type = MediaTypes.TV.value
    if address.get("source") == Sources.MANUAL.value and address.get("media_id") and media_type:
        if media_type not in MediaTypes.values:
            return False
        return not can_open_manual_title(
            user,
            media_type,
            address["media_id"],
            _number(address.get("season_number")),
            _number(address.get("episode_number")),
        )
    item_id = address.get("item_id") or address.get("season_item_id")
    if item_id:
        item = Item.objects.filter(pk=item_id).first()
        return item is not None and not can_open_item(user, item)
    return False


def _number(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None
