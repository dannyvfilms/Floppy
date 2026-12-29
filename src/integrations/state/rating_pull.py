"""Bring a provider's ratings into Floppy without overwriting either side.

Provider adapters supply ``list_ratings``, ``read_rating``, ``normalize_rating``
and ``resolve_external_id``; this module owns the comparison. Each title is
compared with the last rating both sides agreed on (``RatingSyncBaseline``):

* only the provider changed: the change is brought in;
* only Floppy changed: nothing is brought in (the edit is already queued out);
* both changed, or they differ and never agreed: a conflict for the user.

Ratings are the only thing written. No tracker is created or deleted, and no
status, progress, date or note changes.
"""

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import models, transaction
from django.db.models import Q
from django.db.models.functions import Coalesce
from django.utils import timezone

from app import cache_utils
from app.models import MediaTypes
from app.services.episode_scores import rate_episode
from integrations.mal_sync import suppress_per_item_push
from integrations.models import (
    CAPABILITY_RATING_PULL,
    CAPABILITY_RATING_PUSH,
    OutboundDeliveryStatus,
    RatingSyncBaseline,
    RatingSyncEdit,
    SyncBinding,
    SyncDirection,
)
from integrations.state import rated_rows, registry
from integrations.state.outbound import enqueue_rating_change

# Each confirmation is one provider request; the rest wait for the next run.
MAX_CLEAR_CHECKS = 200
# For services with no rating list, each title is one request per run.
MAX_ITEM_READS = 500

COMPARE = "compare"
IMPORT = "import"
EXPORT = "export"
MERGE = "merge"
AUTOMATIC = "automatic"
MODES = (COMPARE, IMPORT, EXPORT, MERGE, AUTOMATIC)

SAME = "same"
PULL = "pull"
CLEAR = "clear"
PUSH = "push"
CONFLICT = "conflict"


def can_pull(binding):
    """Return whether the user approved bringing ratings in."""
    return binding.allows(SyncDirection.INBOUND.value, CAPABILITY_RATING_PULL)


def can_push(binding):
    """Return whether the user approved sending ratings out."""
    return binding.allows(SyncDirection.OUTBOUND.value, CAPABILITY_RATING_PUSH)


def _by_rating_time(rows):
    """Order rows by when their rating was last set, newest first."""
    return rows.annotate(rating_time=Coalesce("scored_at", "created_at")).order_by(
        "-rating_time", "-pk"
    )


def latest_rating(user, item):
    """Return (known, score) from the latest edit, including durable clears."""
    latest = (
        _by_rating_time(
            rated_rows.rows(user, item).filter(rated_rows.RATED)
        )
        .values("score", "rating_time")
        .first()
    )
    edit = RatingSyncEdit.objects.filter(user=user, item=item).first()
    if edit and (latest is None or edit.edited_at >= latest["rating_time"]):
        return True, edit.score
    return (True, latest["score"]) if latest else (False, None)


def classify(*, known, local, remote, baseline):
    """Decide what one title needs. ``local``/``remote`` are provider-scale."""
    if local == remote:
        return SAME
    if baseline is not None and baseline.synced:
        local_changed = local != baseline.score
        remote_changed = remote != baseline.score
        if local_changed and remote_changed:
            return CONFLICT
        if local_changed:
            return PUSH
        return CLEAR if remote is None else PULL
    if remote is None:
        return PUSH if local is not None else SAME
    # A rating Floppy never had is safe to bring in; anything else is a choice.
    return PULL if not known else CONFLICT


def _apply_local(user, item, score):
    """Write only the rating, with none of a tracker save's other effects."""
    rows = rated_rows.rows(user, item)
    # A rating import must not push this title's status or progress anywhere.
    if item.media_type == MediaTypes.EPISODE.value:
        for row in {play.related_season_id: play for play in rows}.values():
            rate_episode(row.related_season, item.episode_number, score, item=item)
    else:
        rated = rows.filter(rated_rows.RATED)
        row = _by_rating_time(rated).first() or rows.order_by("-pk").first()
        if row is None:
            return False
        row.score = score
        # Model.save, not Media.save: the tracker save also merges and deletes
        # planning rows and can move progress, which a rating import must not.
        fields = ["score", "scored_at"]
        if any(field.name == "updated_at" for field in row._meta.fields):
            fields.append("updated_at")
        with suppress_per_item_push():
            models.Model.save(row, update_fields=fields)
    if score is None:
        # A clear can delete a rating-only row, so record that it happened.
        RatingSyncEdit.objects.update_or_create(
            user=user, item=item, defaults={"score": None, "edited_at": timezone.now()}
        )
    cache_utils.clear_library_view_caches(user.pk, media_types=(item.media_type,))
    return True


def record_agreement(binding, item, score):
    """Remember that both sides now hold ``score``."""
    RatingSyncBaseline.objects.update_or_create(
        binding=binding,
        item=item,
        defaults={
            "score": score,
            "synced": True,
            "conflict": False,
            "remote_score": None,
        },
    )


def _record_conflict(binding, item, remote):
    baseline, _ = RatingSyncBaseline.objects.get_or_create(binding=binding, item=item)
    baseline.conflict = True
    baseline.remote_score = remote
    baseline.save(update_fields=["conflict", "remote_score", "updated_at"])


def _moved_since(binding, item, started):
    """Return whether this title changed after the provider list was read."""
    return (
        binding.deliveries.filter(item=item, operation="rating")
        .filter(
            Q(
                status__in=[
                    OutboundDeliveryStatus.PENDING.value,
                    OutboundDeliveryStatus.IN_FLIGHT.value,
                ]
            )
            | Q(created_at__gte=started)
        )
        .exists()
        or RatingSyncEdit.objects.filter(
            user=binding.user, item=item, edited_at__gte=started
        ).exists()
        or RatingSyncBaseline.objects.filter(
            binding=binding, item=item, updated_at__gte=started
        ).exists()
    )


def _library(user, adapter):
    """Yield (item, external_id) for tracked titles; external_id may be None."""
    for item in (
        rated_rows.items(user, adapter.media_types)
        .order_by("pk")
        .iterator(chunk_size=500)
    ):
        yield item, adapter.resolve_external_id(item)


def _read_each(binding, adapter):
    """Return ({id: score}, unknown ids) for a service with no rating list.

    Each run reads the next window of the library, so all of it gets covered.
    """
    wanted = [
        external_id
        for _, external_id in _library(binding.user, adapter)
        if external_id is not None
    ]
    cursor = f"rating_read_cursor_{binding.pk}"
    start = cache.get(cursor, 0)
    if start >= len(wanted):
        start = 0
    window = wanted[start : start + MAX_ITEM_READS]
    cache.set(cursor, start + MAX_ITEM_READS, None)
    ratings, unknown = {}, set(wanted) - set(window)
    for external_id in window:
        remote = adapter.read_rating(external_id)
        if remote is None:
            unknown.add(external_id)
        elif remote.score is not None:
            ratings[external_id] = adapter.normalize_rating(remote.score)
    return ratings, unknown


def reconcile(binding, adapter, mode):
    """Compare one profile's ratings with the library and apply ``mode``.

    ``compare`` writes nothing. The other modes never overwrite a side that
    disagrees: those titles are recorded as conflicts.
    """
    user = binding.user
    started = timezone.now()
    baselines = {row.item_id: row for row in binding.rating_baselines.all()}
    unknown = set()
    if hasattr(adapter, "list_ratings"):
        remote_ratings = adapter.list_ratings()
    else:
        remote_ratings, unknown = _read_each(binding, adapter)
    # Other names a listed title answers to, such as a second database id.
    aliases = getattr(adapter, "aliases", {})
    rated = set(
        rated_rows.items(
            user, adapter.media_types, Q(score__isnull=False)
        ).values_list("pk", flat=True)
    )
    report = dict.fromkeys(
        ("imported", "cleared", "exported", "conflicts", "skipped", "unmatched"), 0
    )
    matched = set()
    tracked = set()
    clear_checks = 0
    for item, own_id in _library(user, adapter):
        tracked.add(item.pk)
        if own_id is None:
            report["skipped"] += item.pk in rated
            continue
        external_id = aliases.get(own_id, own_id)
        matched.add(external_id)
        if external_id in unknown:
            continue
        remote = remote_ratings.get(external_id)
        baseline = baselines.get(item.pk)
        if remote is None and baseline is None and item.pk not in rated:
            continue
        known, score = latest_rating(user, item)
        action = classify(
            known=known,
            local=adapter.normalize_rating(score),
            remote=remote,
            baseline=baseline,
        )
        if action == CLEAR and mode != COMPARE:
            # A rating missing from the list is only a clear once the provider
            # says so for that title.
            if clear_checks >= MAX_CLEAR_CHECKS:
                continue
            clear_checks += 1
            confirmed = adapter.read_rating(external_id)
            if confirmed is None or confirmed.score is not None:
                continue
        if mode == COMPARE:
            report["imported"] += action == PULL
            report["cleared"] += action == CLEAR
            report["exported"] += action == PUSH
            report["conflicts"] += action == CONFLICT
            continue
        _apply(binding, item, action, mode, score, remote, started, report, adapter)
    if mode != COMPARE:
        # A title that left the library (removed or re-matched) has no conflict
        # left to settle.
        binding.rating_baselines.exclude(item_id__in=tracked).delete()
    report["unmatched"] = len(remote_ratings.keys() - matched)
    return report


def _apply(binding, item, action, mode, score, remote, started, report, adapter):
    """Carry out one title's decision under the direct-edit lock."""
    with transaction.atomic():
        user = get_user_model().objects.select_for_update().get(pk=binding.user_id)
        binding = SyncBinding.objects.select_related("user").get(pk=binding.pk)
        if not (can_pull(binding) or can_push(binding)):
            return
        if _moved_since(binding, item, started):
            return
        current = latest_rating(user, item)[1]
        if current != score:
            return
        if action == SAME:
            record_agreement(binding, item, remote)
        elif action in (PULL, CLEAR):
            if (
                mode in (IMPORT, MERGE, AUTOMATIC)
                and can_pull(binding)
                and _apply_local(user, item, remote)
            ):
                record_agreement(binding, item, remote)
                report["imported" if action == PULL else "cleared"] += 1
        elif action == PUSH:
            if mode in (EXPORT, MERGE) and can_push(binding):
                report["exported"] += bool(
                    enqueue_rating_change(
                        user, item, current, client_kind=binding.client_kind
                    )
                )
        elif action == CONFLICT:
            _record_conflict(binding, item, remote)
            report["conflicts"] += 1


@transaction.atomic
def resolve_conflict(binding, baseline_id, keep):
    """Settle one conflict with ``keep`` = "floppy" or "provider"."""
    user = get_user_model().objects.select_for_update().get(pk=binding.user_id)
    baseline = (
        binding.rating_baselines.filter(pk=baseline_id, conflict=True)
        .select_related("item")
        .first()
    )
    if baseline is None:
        return False
    item, remote = baseline.item, baseline.remote_score
    if keep == "provider":
        sends = binding.deliveries.filter(item=item, operation="rating")
        # A send already on the wire would land after this choice: wait for it.
        if sends.filter(status=OutboundDeliveryStatus.IN_FLIGHT.value).exists():
            return False
        if not can_pull(binding) or not _apply_local(user, item, remote):
            return False
        # A queued edit still carries the score the user just turned down.
        sends.filter(status=OutboundDeliveryStatus.PENDING.value).update(
            status=OutboundDeliveryStatus.SUPERSEDED.value
        )
        record_agreement(binding, item, remote)
        return True
    if keep != "floppy":
        return False
    if not can_push(binding):
        adapter = registry.build_adapter(binding)
        if adapter is None or CAPABILITY_RATING_PUSH in adapter.CAPABILITIES:
            return False
        # This service is never written to: keeping Floppy just ends the question.
        record_agreement(binding, item, remote)
        return True
    _, score = latest_rating(user, item)
    if not enqueue_rating_change(
        user, item, score, client_kind=binding.client_kind
    ):
        return False
    # The provider still holds ``remote`` until the delivery lands.
    record_agreement(binding, item, remote)
    return True
