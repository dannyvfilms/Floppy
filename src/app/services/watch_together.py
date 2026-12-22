"""Watching together: invite people to an entry and copy it once they agree.

The entry's owner picks people on the Track form. Each of them gets their own
copy (title, status, dates and source, never the score or notes) after saying
yes, or straight away from someone they chose to always accept.
"""

import logging
from datetime import timedelta

from django.apps import apps
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from app.models import (
    Episode,
    MediaTypes,
    MoviePlay,
    Season,
    SharedWatch,
    Status,
    TrustedWatcher,
)

logger = logging.getLogger(__name__)

# Two people rarely press save at the same minute. Plays of one title closer
# than this are the same evening, so the copy links to the existing play.
SAME_WATCH = timedelta(hours=12)
PEOPLE_LIMIT = 20
MAX_PEOPLE = 50
# A listen has no Track form entry of its own to share.
UNSHARED_TYPES = frozenset({MediaTypes.MUSIC.value, MediaTypes.PODCAST.value})
TAG_PREFIX = "With "


def shareable_users(user):
    """Return the accounts ``user`` may pick: the same ones a list can be shared with."""
    return (
        get_user_model()
        .objects.filter(is_active=True, is_demo=False, is_test_account=False)
        .exclude(pk=user.pk)
    )


def _recent_ids(user):
    ids = []
    rows = SharedWatch.objects.filter(Q(sender=user) | Q(recipient=user)).values_list(
        "sender_id", "recipient_id"
    )[:100]
    for sender_id, recipient_id in rows:
        other = recipient_id if sender_id == user.pk else sender_id
        if other not in ids:
            ids.append(other)
    return ids


def _person_payloads(user, people, recent=()):
    trusted_by = set(
        TrustedWatcher.objects.filter(
            person=user, user_id__in=[person.pk for person in people]
        ).values_list("user_id", flat=True)
    )
    return [
        {
            "id": person.pk,
            "name": person.username,
            "recent": person.pk in recent,
            "always": person.pk in trusted_by,
        }
        for person in people
    ]


def search_people(user, query=""):
    """Return a short list of people: recent ones first, then by name."""
    candidates = shareable_users(user)
    if query:
        candidates = candidates.filter(username__icontains=query)
    recent = _recent_ids(user)
    first = {person.pk: person for person in candidates.filter(pk__in=recent)}
    people = [first[pk] for pk in recent if pk in first][:PEOPLE_LIMIT]
    rest = candidates.exclude(pk__in=recent).order_by("username")
    people += list(rest[: PEOPLE_LIMIT - len(people)])
    return _person_payloads(user, people, recent)


def _own_watch(entry):
    """Return the single watch ``entry`` stands for.

    A movie tracker shows its latest watch. Once it has plays, that play is what
    is shared, so each viewing keeps its own people.
    """
    if entry._meta.model_name == "movie" and entry.end_date:
        return entry.plays.filter(end_date=entry.end_date).order_by("-id").first() or entry
    return entry


def _entry_q(entry):
    query = Q(entry_type=entry._meta.model_name, entry_id=entry.pk)
    if entry._meta.model_name == "movieplay":
        # Shared while the movie had one watch and no plays: it belongs to the play of that date.
        same_watch = Q(entry_type="movie", entry_id=entry.movie_id)
        if entry.movie.plays.exclude(pk=entry.pk).exists():
            same_watch &= Q(end_date=entry.end_date)
        query |= same_watch
    return query


def form_people(user, media_type, entry=None):
    """Return the Track form's With field, or None when there is nobody to pick."""
    if media_type in UNSHARED_TYPES or not shareable_users(user).exists():
        return None
    selected = []
    if entry is not None and entry.pk:
        shares = SharedWatch.objects.filter(_entry_q(_own_watch(entry)), sender=user)
        selected = list(
            get_user_model().objects.filter(pk__in=shares.values("recipient_id")).order_by("username")
        )
    return {"selected": _person_payloads(user, selected)}


def own_entry(user, entry_type, entry_id):
    """Return one of ``user``'s entries by its type and id, or None."""
    owner = {"episode": "related_season__user", "movieplay": "movie__user"}
    allowed = {value for value in MediaTypes.values if value not in UNSHARED_TYPES} | {"movieplay"}
    if entry_type not in allowed:
        return None
    model = apps.get_model("app", entry_type)
    return model.objects.filter(**{owner.get(entry_type, "user"): user}, pk=entry_id).first()


def parse_people(value):
    """Return person ids from a posted "1,2" or a JSON list; None when absent."""
    if value is None:
        return None
    parts = value if isinstance(value, (list, tuple)) else str(value).split(",")
    return {int(part) for part in parts if str(part).strip().isdigit()}


def _item_and_show(entry):
    item = entry.movie.item if isinstance(entry, MoviePlay) else entry.item
    if isinstance(entry, Episode):
        return item, entry.related_season.related_tv.item
    if isinstance(entry, Season):
        return item, entry.related_tv.item
    return item, None


def share_entry(user, entry, people):
    """Make ``people`` (ids, or None to leave as is) the ones ``entry`` is shared with.

    Someone newly added is invited, or gets their copy at once if they always
    accept ``user``. Removing someone withdraws an unanswered invitation and
    forgets the link; a copy they already have is theirs to keep.
    """
    if people is None or entry is None:
        return
    entry = _own_watch(entry)
    item, show = _item_and_show(entry)
    if item.media_type in UNSHARED_TYPES:
        return
    movie = entry.movie if isinstance(entry, MoviePlay) else entry
    existing = SharedWatch.objects.filter(_entry_q(entry), sender=user)
    already = set(existing.values_list("recipient_id", flat=True))
    existing.exclude(recipient_id__in=people).delete()
    added = list(shareable_users(user).filter(pk__in=people - already)[:MAX_PEOPLE])
    trusting = set(
        TrustedWatcher.objects.filter(person=user, user__in=added).values_list("user_id", flat=True)
    )
    for person in added:
        share, _ = SharedWatch.objects.get_or_create(
            sender=user,
            recipient=person,
            entry_type=entry._meta.model_name,
            entry_id=entry.pk,
            defaults={
                "item": item,
                "library_item": show,
                "status": getattr(movie, "status", None) or Status.COMPLETED.value,
                "start_date": getattr(movie, "start_date", None),
                "end_date": entry.end_date if hasattr(entry, "end_date") else None,
                "entry_source": getattr(entry, "entry_source", "") or "",
            },
        )
        if person.pk in trusting:
            _copy_later(share.pk)


def _copy_later(share_id):
    from app.tasks_watch_together import copy_shared_watch_task

    transaction.on_commit(lambda: copy_shared_watch_task.delay(share_id))


def pending(user):
    """Return the invitations waiting for ``user``."""
    return (
        SharedWatch.objects.filter(recipient=user, state=SharedWatch.State.PENDING)
        .select_related("sender", "item", "library_item")
    )


def answer(share, *, accept, always=False):
    """Record the recipient's answer; accepting copies the entry to their library.

    ``always`` also accepts everything else waiting from the same person. Those
    copies run in the background, since each may have to load its title.
    """
    if not accept:
        SharedWatch.objects.filter(pk=share.pk, state=SharedWatch.State.PENDING).update(
            state=SharedWatch.State.DECLINED, answered_at=timezone.now()
        )
        return
    copy_share(share.pk)
    if always:
        TrustedWatcher.objects.get_or_create(user=share.recipient, person=share.sender)
        for share_id in pending(share.recipient).filter(sender=share.sender).values_list("pk", flat=True):
            _copy_later(share_id)


def copy_share(share_id):
    """Copy one invitation into the recipient's library, once."""
    with transaction.atomic():
        share = (
            SharedWatch.objects.select_for_update(of=("self",))
            .select_related("sender", "recipient", "item", "library_item")
            .filter(pk=share_id, state=SharedWatch.State.PENDING)
            .first()
        )
        if share is None:
            return
        if share.item.media_type == MediaTypes.EPISODE.value:
            _copy_episode(share)
        else:
            _copy_entry(share)
        share.state = SharedWatch.State.ACCEPTED
        share.answered_at = timezone.now()
        share.save(update_fields=["state", "answered_at"])
    logger.info("Shared watch %s copied to user %s", share.pk, share.recipient_id)


def _same_watch(queryset, share):
    """Whether the recipient already logged this: nearby in time, or undated like it."""
    if share.end_date is None:
        return queryset.exists()
    return queryset.filter(
        end_date__range=(share.end_date - SAME_WATCH, share.end_date + SAME_WATCH)
    ).exists()


def _copy_episode(share):
    from app.fork_services_episode import resolve_or_create_season

    item = share.item
    watched = Episode.objects.filter(related_season__user=share.recipient, item=item)
    if _same_watch(watched, share):
        return
    season = resolve_or_create_season(
        share.recipient,
        item.media_id,
        item.source,
        item.season_number,
        library_media_type=item.library_media_type or "",
    )
    season.watch(
        item.episode_number,
        share.end_date,
        external_id=f"shared-watch:{share.pk}",
        episode_item=item,
        status=share.status,
        start_date=share.start_date,
        entry_source=share.entry_source,
    )


def _copy_entry(share):
    model = apps.get_model("app", share.item.media_type)
    entries = model.objects.filter(user=share.recipient, item=share.item)
    finished = entries.filter(status=Status.COMPLETED.value)
    if share.status == Status.COMPLETED.value:
        if _same_watch(finished, share):
            return
        if share.end_date and share.item.media_type == MediaTypes.MOVIE.value and _same_watch(
            MoviePlay.objects.filter(movie__in=entries), share
        ):
            return
        if share.item.media_type == MediaTypes.VIDEO.value and _repeat_video(entries.first(), share):
            return
        open_entry = entries.exclude(
            status__in=[Status.COMPLETED.value, Status.DROPPED.value]
        ).order_by("-id").first()
    else:
        open_entry = entries.filter(status=Status.PLANNING.value).order_by("-id").first()
        # Whatever they already say about the title stands.
        if open_entry is None and entries.exists():
            return
        if open_entry is not None and share.status == Status.PLANNING.value:
            return
    # Shows and seasons hold one row per person, so a finished one is never repeated here.
    one_row = share.item.media_type in {MediaTypes.TV.value, MediaTypes.SEASON.value}
    if one_row and open_entry is None and entries.exists():
        return
    entry = open_entry or model(user=share.recipient, item=share.item)
    entry.status = share.status
    if hasattr(entry, "entry_source") and share.entry_source and not entry.entry_source:
        entry.entry_source = share.entry_source
    if one_row:
        entry._pending_end_date = share.end_date
    else:
        entry.start_date = entry.start_date or share.start_date
        entry.end_date = share.end_date
        if entry.start_date and entry.end_date and entry.start_date > entry.end_date:
            entry.start_date = share.start_date
    entry.save()


def _repeat_video(video, share):
    """Add the watch as a play when the recipient already has the video.

    A video keeps one entry per person and lists its viewings as plays. Returns
    whether the invitation is settled.
    """
    if video is None:
        return False
    if share.end_date is None:
        # Nothing to date a play with: an unfinished entry is completed as usual.
        return video.status in {Status.COMPLETED.value, Status.DROPPED.value}
    if _same_watch(video.plays, share):
        return True
    video.upsert_play(
        f"shared-watch:{share.pk}", max(video.length_seconds, video.progress), share.end_date
    )
    if video.status != Status.COMPLETED.value:
        video.status = Status.COMPLETED.value
        video.save(update_fields=["status"])
    return True


def shared_item_ids(user, name):
    """Return the items ``user`` logged with the person called ``name``, shows included."""
    shares = SharedWatch.objects.filter(
        Q(sender=user, recipient__username__iexact=name)
        | Q(recipient=user, sender__username__iexact=name, state=SharedWatch.State.ACCEPTED)
    )
    return shares.values("item_id"), shares.exclude(library_item=None).values("library_item_id")


def people_tags(user):
    """Return the "With Sam" filters, offered beside the person's own tags."""
    rows = SharedWatch.objects.filter(
        Q(sender=user) | Q(recipient=user, state=SharedWatch.State.ACCEPTED)
    ).order_by()
    names = {
        recipient if sender_id == user.pk else sender
        for sender_id, sender, recipient in rows.values_list(
            "sender_id", "sender__username", "recipient__username"
        ).distinct()
    }
    return [f"{TAG_PREFIX}{name}" for name in sorted(names, key=str.casefold)]


def tagged_q(user, tag, field="pk"):
    """Match items by a tag: one the user made, or a person they watched with."""
    from app.models import ItemTag

    query = Q(
        **{f"{field}__in": ItemTag.objects.filter(tag__user=user, tag__name__iexact=tag).values("item_id")}
    )
    if tag.casefold().startswith(TAG_PREFIX.casefold()):
        items, shows = shared_item_ids(user, tag[len(TAG_PREFIX):].strip())
        query |= Q(**{f"{field}__in": items}) | Q(**{f"{field}__in": shows})
    return query
