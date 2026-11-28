"""Persistence and lookup helpers for Plex and Trakt match decisions."""

import hashlib
import json
from functools import partial

from django.db import models, transaction
from django.db.models.functions import Coalesce, TruncDate

from app.models import Anime, Episode, MediaTypes, Sources, Status
from integrations.models import (
    ExternalReference,
    ExternalReferenceReviewStatus,
    JellyfinAccount,
    PlaybackReferenceDecision,
    SourcePlaybackEvent,
)

REFERENCE_METADATA_KEYS = frozenset(
    {
        "title",
        "year",
        "series_title",
        "season_number",
        "episode_number",
        "tmdb_episode_id",
        "tmdb_movie_id",
        "media_source_id",
        "rating_key",
        "guid",
    },
)
PAIR_SIZE = 2


def allowlisted_metadata(metadata):
    """Return only small, non-secret fields useful to a review screen."""
    if not isinstance(metadata, dict):
        return {}
    return {
        key: value
        for key, value in metadata.items()
        if key in REFERENCE_METADATA_KEYS
        and isinstance(value, (str, int, float, bool, type(None)))
    }


def plex_source_account(account=None, *, machine_identifier=None, payload=None):
    """Return the stable Plex server/account scope for one observation."""
    payload = payload or {}
    server = payload.get("Server") or {}
    machine_identifier = (
        machine_identifier
        or server.get("uuid")
        or server.get("machineIdentifier")
        or getattr(account, "machine_identifier", None)
        or server.get("uri")
        or "unknown-server"
    )
    account_id = (
        getattr(account, "plex_account_id", None)
        or (payload.get("Account") or {}).get("id")
        or (payload.get("Account") or {}).get("accountID")
        or getattr(account, "plex_username", None)
        or (payload.get("Account") or {}).get("title")
        or "unknown-account"
    )
    return f"{str(machine_identifier).strip()}::{str(account_id).strip()}"


def plex_identity(metadata, *, show=False):
    """Return ``(namespace, identity)`` for a stable Plex source identity."""
    if show:
        value = metadata.get("grandparentRatingKey") or metadata.get("grandparentKey")
        if value:
            return "plex_rating_key", str(value).rstrip("/").rsplit("/", 1)[-1]

    rating_key = metadata.get("ratingKey") or metadata.get("ratingkey")
    if rating_key:
        return "plex_rating_key", str(rating_key).rstrip("/").rsplit("/", 1)[-1]

    guids = metadata.get("Guid") or metadata.get("guid") or []
    if isinstance(guids, (str, dict)):
        guids = [guids]
    guid_values = [
        guid.get("id") if isinstance(guid, dict) else guid for guid in guids
    ]
    guid_values = [value for value in guid_values if isinstance(value, str)]

    for value in guid_values:
        if value.lower().startswith("plex://"):
            return "plex_guid", value

    # No ratingKey and no plex:// guid — common for a library matched
    # through an external metadata agent (see the many webhook test
    # fixtures that only carry imdb/tvdb/tmdb Guids). Without a stable
    # identity here, every event re-runs its own resolution independently
    # instead of reusing what an earlier event in the same viewing already
    # matched, and an occasional title-search drift can then attach a
    # second, unrelated show to what is really one watch. Sorting picks a
    # deterministic entry even if Plex varies the array order between
    # events for the same item. See #1181.
    provider_guids = sorted(
        value for value in guid_values if not value.lower().startswith("plex://")
    )
    if provider_guids:
        return "plex_provider_guid", provider_guids[0]

    return None


def trakt_identity(entry_data):
    """Return a stable Trakt identity from a show/movie/episode payload."""
    ids = entry_data.get("ids") or {}
    value = ids.get("trakt")
    if value not in (None, ""):
        return "trakt", str(value)
    return None


def _reference_queryset(
    user,
    integration,
    source_account,
    external_namespace,
    external_identity,
    media_type,
):
    return ExternalReference.objects.filter(
        user=user,
        integration=integration,
        source_account=source_account or "",
        external_namespace=external_namespace,
        external_identity=str(external_identity),
        media_type=media_type,
    )


def lookup_reference(
    user,
    integration,
    source_account,
    external_namespace,
    external_identity,
    media_type,
    *,
    include_show_for_episode=True,
):
    """Return the saved decision for an exact source identity."""
    if not external_identity:
        return None
    reference = _reference_queryset(
        user,
        integration,
        source_account,
        external_namespace,
        external_identity,
        media_type,
    ).select_related("matched_item", "corrected_item").first()
    if reference:
        return reference

    if include_show_for_episode and media_type == MediaTypes.EPISODE.value:
        return _reference_queryset(
            user,
            integration,
            source_account,
            external_namespace,
            external_identity,
            MediaTypes.TV.value,
        ).select_related("matched_item", "corrected_item").first()
    return None


def lookup_plex_reference(
    user, account, metadata, media_type, *, payload=None, include_parent=True,
):
    """Find an episode decision first, then its show-level decision."""
    source_account = plex_source_account(account, payload=payload)
    identity = plex_identity(metadata)
    if identity:
        reference = lookup_reference(
            user,
            "plex",
            source_account,
            *identity,
            media_type,
            include_show_for_episode=include_parent,
        )
        if reference:
            return reference
    if include_parent and media_type == MediaTypes.EPISODE.value:
        show_identity = plex_identity(metadata, show=True)
        if show_identity:
            return lookup_reference(
                user,
                "plex",
                source_account,
                *show_identity,
                MediaTypes.TV.value,
                include_show_for_episode=False,
            )
    return None


def lookup_plex_parent_reference(user, account, metadata, *, payload):
    """Resolve the real parent address without reusing an episode's identity."""
    key = metadata.get("grandparentRatingKey") or metadata.get("grandparentKey")
    guid = metadata.get("grandparentGuid")
    if key:
        namespace, value = "plex_rating_key", str(key).rstrip("/").rsplit("/", 1)[-1]
    elif isinstance(guid, str) and guid.lower().startswith("plex://show/"):
        namespace, value = "plex_guid", guid
    else:
        return None
    return lookup_reference(
        user, "plex", plex_source_account(account, payload=payload),
        namespace, value, MediaTypes.TV.value, include_show_for_episode=False,
    )


def reference_target(reference, *, source=None):
    """Return the effective, typed Item for an accepted source reference."""
    from app.services.floppy_identity import (
        PUBLIC_DETAIL_SOURCES,
        identity_for_item,
        owns_catalog_item,
    )

    if not reference or reference.review_status not in {
        ExternalReferenceReviewStatus.RESOLVED, ExternalReferenceReviewStatus.CORRECTED,
    }:
        return None
    target = reference.corrected_item
    if target is None and reference.review_status == ExternalReferenceReviewStatus.RESOLVED:
        target = reference.matched_item
    if not target or (source is not None and target.source != source):
        return None
    if target.source not in PUBLIC_DETAIL_SOURCES and not (
        target.source == Sources.MANUAL.value
        and reference.review_status == ExternalReferenceReviewStatus.CORRECTED
        and owns_catalog_item(reference.user, target.pk)
    ):
        return None
    if target.media_type == reference.media_type:
        return target
    if target.media_type == MediaTypes.ANIME.value and (
        identity := identity_for_item(target)
    ) and identity.kind == ({"tv": "show"}.get(reference.media_type, reference.media_type)):
        return target
    return None


def saved_decision(reference):
    """Return a small resolver-facing decision dictionary."""
    if reference is None:
        return None
    return {
        "ignored": reference.review_status == ExternalReferenceReviewStatus.IGNORED,
        "target": reference_target(reference),
        "episode_mapping": reference.episode_mapping or {},
        "reference": reference,
    }


def map_episode_coordinates(reference, season_number, episode_number):
    """Apply a saved source-to-destination episode mapping, if present."""
    if not reference:
        return season_number, episode_number
    mapping = (
        reference
        if isinstance(reference, dict)
        else reference.episode_mapping or {}
    )
    value = mapping.get(f"{season_number}:{episode_number}")
    if value is None:
        value = mapping.get(f"s{season_number}e{episode_number}")
    if isinstance(value, dict):
        value = (value.get("season"), value.get("episode"))
    if isinstance(value, (list, tuple)) and len(value) == PAIR_SIZE:
        try:
            return int(value[0]), int(value[1])
        except (TypeError, ValueError):
            return season_number, episode_number
    return season_number, episode_number


def save_observation(
    user,
    integration,
    source_account,
    external_namespace,
    external_identity,
    media_type,
    *,
    matched_item=None,
    metadata=None,
    needs_review=False,
):
    """Create/update a reference without replacing a user decision."""
    if not external_identity:
        return None
    defaults = {
        "matched_item": matched_item,
        "metadata": allowlisted_metadata(metadata),
        "review_status": (
            ExternalReferenceReviewStatus.NEEDS_REVIEW.value
            if needs_review
            else ExternalReferenceReviewStatus.RESOLVED.value
        ),
    }
    with transaction.atomic():
        reference, created = ExternalReference.objects.select_for_update().get_or_create(
            user=user,
            integration=integration,
            source_account=source_account or "",
            external_namespace=external_namespace,
            external_identity=str(external_identity),
            media_type=media_type,
            defaults=defaults,
        )
        if created:
            return reference

        update_fields = []
        clean_metadata = defaults["metadata"]
        conflicting_identity = False
        if integration == "trakt" and clean_metadata:
            stable_fields = (
                ("tmdb_episode_id", "season_number", "episode_number")
                if media_type == "episode"
                else ("tmdb_movie_id",)
            )
            for field in stable_fields:
                previous = reference.metadata.get(field)
                incoming = clean_metadata.get(field)
                if previous not in (None, ""):
                    if incoming not in (None, "") and str(previous) != str(incoming):
                        conflicting_identity = True
                        needs_review = True
                    clean_metadata[field] = previous
        if (
            matched_item is not None
            and not conflicting_identity
            and reference.review_status
            not in {
                ExternalReferenceReviewStatus.CORRECTED.value,
                ExternalReferenceReviewStatus.IGNORED.value,
            }
            and reference.matched_item_id != matched_item.pk
        ):
            reference.matched_item = matched_item
            update_fields.append("matched_item")
        if clean_metadata and reference.metadata != clean_metadata:
            reference.metadata = clean_metadata
            update_fields.append("metadata")
        if (
            needs_review
            and reference.review_status == ExternalReferenceReviewStatus.RESOLVED.value
        ):
            reference.review_status = ExternalReferenceReviewStatus.NEEDS_REVIEW.value
            update_fields.append("review_status")
        if update_fields:
            reference.save(update_fields=[*update_fields, "updated_at"])
            if "review_status" in update_fields:
                _publish_playback_binding(reference, reference.corrected_item_id)
        return reference


def save_correction(reference_ids, *, user, destination, episode_mapping=None, note=""):
    """Persist a correction for the selected references atomically."""
    with transaction.atomic():
        references = list(
            ExternalReference.objects.select_for_update().filter(
                user=user,
                id__in=reference_ids,
            ).order_by("pk"),
        )
        if not references:
            return 0
        for reference in references:
            old_target_id = reference.corrected_item_id
            old_status = reference.review_status
            corrected_item = destination
            if (
                reference.media_type == MediaTypes.EPISODE.value
                and destination.media_type != MediaTypes.EPISODE.value
            ):
                source_season = reference.metadata.get("season_number")
                source_episode = reference.metadata.get("episode_number")
                try:
                    destination_season, destination_episode = map_episode_coordinates(
                        episode_mapping or {},
                        int(source_season),
                        int(source_episode),
                    )
                except (TypeError, ValueError):
                    destination_season = destination_episode = None
                if destination_season is not None and destination_episode is not None:
                    destination_episode_row = (
                        Episode.objects.filter(
                            related_season__related_tv__user=user,
                            related_season__related_tv__item=destination,
                            related_season__item__season_number=destination_season,
                            item__episode_number=destination_episode,
                        )
                        .select_related("item")
                        .first()
                    )
                    if destination_episode_row is not None:
                        corrected_item = destination_episode_row.item
            reference.corrected_item = corrected_item
            reference.review_status = ExternalReferenceReviewStatus.CORRECTED.value
            reference.episode_mapping = episode_mapping or {}
            reference.decision_note = note[:500]
            reference.save(
                update_fields=[
                    "corrected_item",
                    "review_status",
                    "episode_mapping",
                    "decision_note",
                    "updated_at",
                ],
            )
            PlaybackReferenceDecision.objects.create(
                reference=reference,
                status=reference.review_status,
                target_item=corrected_item,
            )
            if (
                old_target_id != corrected_item.pk
                or old_status != reference.review_status
            ):
                _publish_playback_binding(reference, old_target_id)
        return len(references)


def set_reference_status(reference_id, *, user, status):
    """Set or clear an ignore/correction review status for one user."""
    allowed = {choice for choice, _label in ExternalReferenceReviewStatus.choices}
    if status not in allowed:
        message = "Unsupported external-reference status"
        raise ValueError(message)
    with transaction.atomic():
        reference = (
            ExternalReference.objects.select_for_update()
            .filter(user=user, pk=reference_id)
            .first()
        )
        if not reference:
            return 0
        changed = reference.review_status != status
        reference.review_status = status
        reference.save(update_fields=["review_status", "updated_at"])
        PlaybackReferenceDecision.objects.create(
            reference=reference,
            status=status,
            target_item=reference.corrected_item if status == "corrected" else None,
        )
        if changed:
            _publish_playback_binding(reference, reference.corrected_item_id)
        return 1


def _publish_playback_binding(reference, old_target_id):
    from app import history_cache, statistics_sync
    from app.services.sync_lock import publish_relationship_change

    owner_id = reference.user_id
    events = SourcePlaybackEvent.objects.filter(reference=reference, user_id=owner_id)
    source_items = set(
        events.exclude(source_item_id=None).values_list("source_item_id", flat=True)
    )
    if source_items:
        source_items.update(
            item for item in (old_target_id, reference.corrected_item_id) if item
        )
        publish_relationship_change(owner_id, sorted(source_items))
        days = {
            history_cache.history_day_key(day)
            for day in events.annotate(
                day=TruncDate(
                    Coalesce(
                        "movie_play__end_date",
                        "episode_play__end_date",
                        "episode_play__start_date",
                        "anime_play__end_date",
                    )
                )
            )
            .exclude(day=None)
            .order_by("day")
            .values_list("day", flat=True)
            .distinct()
        }
        spans = events.filter(
            anime_play__start_date__isnull=False, anime_play__end_date__isnull=False
        ).values_list("anime_play__start_date", "anime_play__end_date")
        for start, end in spans:
            days.update(history_cache.history_day_keys_for_range(start, end))
        if days:
            reason = "playback_source_binding"
            transaction.on_commit(
                partial(statistics_sync.mark_days, owner_id, days, reason=reason)
            )
            transaction.on_commit(
                partial(
                    history_cache.invalidate_history_days,
                    owner_id,
                    days,
                    reason=reason,
                    force=True,
                )
            )
    if reference.review_status in {"corrected", "resolved"}:
        transaction.on_commit(
            lambda: schedule_playback_retries(reference_id=reference.pk), robust=True
        )


def playback_source_records(actor, identity):
    """Private remote records observed at this catalog address or one of its members."""
    from app.services.floppy_identity import member_item_ids

    if not getattr(actor, "is_authenticated", False) or not actor.is_active:
        return ExternalReference.objects.none()
    members = member_item_ids(identity, actor)
    return (
        ExternalReference.objects.filter(user=actor, sourceplaybackevent__user=actor)
        .filter(
            models.Q(sourceplaybackevent__source_item_id__in=members)
            | models.Q(matched_item_id__in=members)
            | models.Q(review_status="corrected", corrected_item_id__in=members)
        )
        .distinct()
        .order_by("integration", "pk")
    )


def set_playback_source_target(actor, reference_id, target=None, *, addressed=None):
    """Correct or detach just this owner's server record and its attributed plays."""
    from app.services.floppy_identity import (
        PUBLIC_DETAIL_SOURCES,
        identity_for_item,
        owns_catalog_item,
    )

    if not getattr(actor, "is_authenticated", False) or not actor.is_active:
        raise ExternalReference.DoesNotExist
    has_event = SourcePlaybackEvent.objects.filter(
        reference_id=models.OuterRef("pk"), user=actor
    )
    with transaction.atomic():
        reference = (
            ExternalReference.objects.select_for_update()
            .filter(models.Exists(has_event))
            .get(user=actor, pk=reference_id)
        )
        if target is not None:
            identity = identity_for_item(target)
            if (
                not identity
                or identity.kind != reference.media_type
                or (
                    target.source not in PUBLIC_DETAIL_SOURCES
                    and (
                        target.source != Sources.MANUAL.value
                        or not owns_catalog_item(actor, target.pk)
                    )
                )
                or (addressed and identity.pk != addressed.pk)
            ):
                raise ExternalReference.DoesNotExist
            if (
                reference.review_status == "corrected"
                and reference.corrected_item_id == target.pk
            ):
                return False
            save_correction([reference.pk], user=actor, destination=target)
        else:
            if (
                addressed
                and not playback_source_records(actor, addressed)
                .filter(pk=reference.pk)
                .exists()
            ):
                raise ExternalReference.DoesNotExist
            if reference.review_status == "ignored":
                return False
            set_reference_status(reference.pk, user=actor, status="ignored")
    return True


def schedule_playback_retries(*, provider=None, series_id=None, reference_id=None):
    """Wake only accounts with retained events affected by this changed evidence."""
    from integrations.tasks._jellyfin_pull import retry_jellyfin_source_events

    pending = SourcePlaybackEvent.objects.filter(status="pending")
    if reference_id is not None:
        pending = pending.filter(reference_id=reference_id)
    elif provider and series_id:
        pending = pending.filter(
            candidate_provider=provider, candidate_series=series_id
        )
    else:
        return
    trakt_refs = (
        pending.filter(provider="trakt")
        .values_list("user_id", "reference_id")
        .distinct()
    )
    from integrations.tasks._jellyfin_pull import retry_trakt_source_events

    for user_id, ref_id in trakt_refs:
        retry_trakt_source_events.delay(user_id, ref_id)
    for user_id, profile, server in (
        pending.filter(provider="jellyfin")
        .values_list("user_id", "account_key", "server_key")
        .distinct()
    ):
        for account in JellyfinAccount.objects.filter(
            user_id=user_id, jellyfin_user_id=profile
        ).only("pk", "server_id", "base_url"):
            key = (
                account.server_id
                or hashlib.sha256(account.base_url.encode()).hexdigest()
            )
            if server == key:
                retry_jellyfin_source_events.delay(user_id, account.pk)


def source_playback_item_id(*, fallback):
    """Effective catalog item of a viewer's concrete MoviePlay or Episode row."""
    from app.services.floppy_identity import PUBLIC_DETAIL_SOURCES
    from app.services.sync_lock import owned_catalog_relations

    prefix = "source_event__reference__"
    private_owner = models.Q(pk__in=[])
    for model, owner in owned_catalog_relations():
        private_owner |= models.Exists(model.objects.filter(
            item_id=models.OuterRef(f"{prefix}corrected_item_id"),
            **{owner: models.OuterRef(f"{prefix}user_id")},
        ))
    permitted = models.Q(**{f"{prefix}corrected_item__source__in": PUBLIC_DETAIL_SOURCES}) | (
        models.Q(**{
            f"{prefix}corrected_item__source": Sources.MANUAL.value,
            f"{prefix}user__is_active": True,
            "source_event__user_id": models.F(f"{prefix}user_id"),
        })
        & private_owner
    )
    return models.Case(
        models.When(source_event__isnull=True, then=models.F(fallback)),
        models.When(
            source_event__reference__review_status__in=["ignored", "needs_review"],
            then=models.Value(None),
        ),
        models.When(
            permitted & models.Q(
                source_event__reference__review_status="corrected",
                source_event__reference__corrected_item__floppy_identity__kind=models.F(
                    "source_event__reference__media_type"
                ),
            ),
            then=models.F("source_event__reference__corrected_item_id"),
        ),
        models.When(
            source_event__reference__review_status="corrected", then=models.Value(None)
        ),
        default=models.F("source_event__source_item_id"),
        output_field=models.BigIntegerField(),
    )


def lock_playback_references(events):
    """Lock the scoped events' references by primary key before locking events."""
    return (
        ExternalReference.objects.select_for_update()
        .filter(pk__in=events.order_by().values("reference_id"))
        .order_by("pk")
        .in_bulk()
    )


def retain_playback_event(
    reference,
    *,
    account_key,
    server_key,
    event_id,
    occurred_at,
    duration_seconds=None,
    delivery_id="",
):
    """Record an observation in the owner's authenticated source scope."""
    scope = {
        "user_id": reference.user_id,
        "provider": reference.integration,
        "account_key": account_key,
        "server_key": server_key,
    }
    values = {
        "reference": reference,
        "occurred_at": occurred_at,
        "duration_seconds": duration_seconds,
    }
    if not event_id and not delivery_id:
        return SourcePlaybackEvent.objects.create(**scope, **values, status="uncertain")
    identity = {"event_id": str(event_id)} if event_id else {"delivery_id": delivery_id}
    if not event_id:
        values["status"] = "uncertain"
    event, created = SourcePlaybackEvent.objects.get_or_create(
        **scope, **identity, defaults=values
    )
    if not created and (
        event.reference_id != reference.pk
        or event.occurred_at != occurred_at
        or event.duration_seconds != duration_seconds
    ):
        message = "This source event ID now identifies a different play."
        raise ValueError(message)
    return event


def server_account_scope(profile, server, *, media_source_id=""):
    """Scope local record keys to the connected profile, server and reported version."""
    parts = [profile, server]
    if media_source_id:
        parts.append(media_source_id)
    return hashlib.sha256(json.dumps(parts, separators=(",", ":")).encode()).hexdigest()


def jellyfin_item_references(account, item_ids, media_type):
    """Return resolved Item references owned by this exact Jellyfin connection."""
    if not account.is_connected or not account.jellyfin_user_id:
        return []
    server = account.server_id or hashlib.sha256(account.base_url.encode()).hexdigest()
    references = ExternalReference.objects.filter(
        user_id=account.user_id,
        integration="jellyfin",
        external_namespace="item_id",
        media_type=media_type,
    ).filter(
        models.Q(corrected_item_id__in=item_ids)
        | models.Q(
            review_status=ExternalReferenceReviewStatus.RESOLVED,
            corrected_item__isnull=True,
            matched_item_id__in=item_ids,
        ),
    ).select_related(
        "user", "corrected_item__floppy_identity", "matched_item__floppy_identity"
    )
    return [
        reference for reference in references
        if reference.source_account == server_account_scope(
            account.jellyfin_user_id, server,
            media_source_id=reference.metadata.get("media_source_id", ""),
        )
        and reference_target(reference) is not None
    ]


def bind_source_play(event, play):
    """Bind the claimed delivery while holding its external reference lock."""
    if isinstance(play, Episode):
        target, owner_id, field = play.item, play.related_season.user_id, "episode_play"
        kind = target.media_type
    elif isinstance(play, Anime):
        from app.services.floppy_identity import identity_for_item

        target, owner_id, field = play.item, play.user_id, "anime_play"
        kind = getattr(identity_for_item(target), "kind", None)
        if (
            kind != "movie"
            or play.status != Status.COMPLETED.value
            or play.migrated_to_item_id
            or play.addressed_identity_id
        ):
            message = "Only a completed flat anime movie can carry a source play."
            raise ValueError(message)
    else:
        target, owner_id, field = play.movie.item, play.movie.user_id, "movie_play"
        kind = target.media_type
    if owner_id != event.user_id or kind != event.reference.media_type:
        message = "Playback event and tracking row have different owners or types."
        raise ValueError(message)
    saved = SourcePlaybackEvent.objects.filter(
        pk=event.pk,
        status__in=("applying", "pending", "uncertain"),
        movie_play__isnull=True,
        episode_play__isnull=True,
        anime_play__isnull=True,
    ).update(
        **{field: play}, original_play_id=play.pk, source_item=target, status="played"
    )
    if not saved:
        message = "This source event has already been applied or deleted."
        raise ValueError(message)
    ExternalReference.objects.filter(
        pk=event.reference_id, matched_item__isnull=True
    ).update(matched_item=target)
    if isinstance(play, Anime):
        from app import history_cache

        # Saving an Anime tracker can warm its day before the source event identifies it as a movie.
        transaction.on_commit(
            partial(
                history_cache.invalidate_history_days,
                owner_id,
                [play.end_date or play.start_date],
                reason="anime_movie_play_bound",
                force=True,
            )
        )


def preview_digest(source_item, destination_item, *, episode_mapping=None):
    """Build a deterministic preview token from affected user-owned state."""
    payload = {
        "source": source_item.pk,
        "destination": destination_item.pk,
        "mapping": episode_mapping or {},
        "source_title": source_item.title,
        "destination_title": destination_item.title,
        "media_type": source_item.media_type,
    }
    # Counts and latest creation timestamps catch concurrent changes without
    # serializing the whole history into the browser.
    for label, item in (("source", source_item), ("destination", destination_item)):
        payload[f"{label}_tv"] = (
            list(
                item.tv_set.values_list("pk", "status", "score", "progress", "end_date")
            )
            if hasattr(item, "tv_set")
            else []
        )
        payload[f"{label}_movie"] = (
            list(
                item.movie_set.values_list(
                    "pk", "status", "score", "progress", "end_date"
                )
            )
            if hasattr(item, "movie_set")
            else []
        )
    encoded = json.dumps(payload, default=str, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()
