"""Transactional, explicit reconciliation of personal episode watch history."""

# Messages are user-facing validation details and deliberately remain beside
# the branch that detects the invalid resolution.
# ruff: noqa: EM101, EM102, TRY003

import hashlib
import json
from collections import defaultdict

from django.core.serializers.json import DjangoJSONEncoder
from django.db import transaction
from django.db.models import Q

from app.models import TV, Episode, Item, MediaTypes, Season
from app.models.episode_order import EpisodeOrder, EpisodeOrderChange

WATCH_FIELDS = ("start_date", "end_date", "score", "notes", "dropped", "status")


def _digest(value):
    return hashlib.sha256(json.dumps(
        value, sort_keys=True, cls=DjangoJSONEncoder,
    ).encode()).hexdigest()


def persist_order(show, provider, series_id, key, label, catalogue):
    """Persist a new immutable revision instead of relabelling existing items."""
    order, _ = EpisodeOrder.objects.get_or_create(
        show=show, provider=provider, series_id=str(series_id), key=key,
        revision=_digest(catalogue), defaults={"label": label, "catalogue": catalogue},
    )
    return order


def load_order(show, provider, series_id, key, *, user=None):
    """Fetch and persist a complete provider catalogue."""
    from app.providers.episode_orders import fetch_order

    catalogue = fetch_order(provider, series_id, key, user=user)
    return persist_order(show, provider, series_id, key, catalogue["label"], catalogue)


def metadata_for_order(media_type, order, season_numbers=None, episode_number=None):
    """Adapt the pinned catalogue to the application's existing metadata shapes."""
    rows = order.catalogue["episodes"]
    base = {
        "media_id": order.media_id, "source": order.provider,
        "media_type": "tv", "title": order.show.title,
        "image": order.show.image, "synopsis": order.show.synopsis,
        "details": {}, "related": {"seasons": []},
    }
    for number in sorted({row["season_number"] for row in rows}):
        episodes = [{
            **row, "id": row["provider_episode_id"], "name": row["title"],
            "still_path": row.get("image"), "vote_average": 0, "vote_count": 0,
        } for row in rows if row["season_number"] == number]
        season = {
            **base, "media_type": "season", "season_number": number,
            "season_title": f"Season {number}", "episodes": episodes,
            "max_progress": len(episodes), "score": None, "score_count": 0,
            "details": {"episodes": len(episodes)},
        }
        base["related"]["seasons"].append({
            "media_id": order.media_id, "source": order.provider,
            "media_type": "season", "title": order.show.title,
            "season_number": number, "image": order.show.image,
        })
        base[f"season/{number}"] = season
    base["details"] = {"seasons": len(base["related"]["seasons"]), "episodes": len(rows)}
    if media_type == "episode":
        number = season_numbers[0] if isinstance(season_numbers, (list, tuple)) else season_numbers
        row = next((row for row in rows if row["season_number"] == number
                    and row["episode_number"] == episode_number), None)
        if row is None:
            raise ValueError("Episode is absent from the selected order")
        return {**base, **row, "media_type": "episode", "name": row["title"],
                "id": row["provider_episode_id"], "runtime_minutes": row.get("runtime")}
    if media_type == "season":
        number = season_numbers[0] if isinstance(season_numbers, (list, tuple)) else season_numbers
        return base[f"season/{number}"]
    return base


def _watches(tv, *, lock=False):
    rows = Episode.objects.filter(related_season__related_tv=tv,
                                  related_season__order_archived=False).order_by("pk")
    return rows.select_for_update() if lock else rows


def _state(tv, order, rows):
    return {
        "tv_id": tv.pk, "active_order": tv.active_episode_order_id,
        "order_id": order.pk, "catalogue": order.catalogue,
        "watches": [{"id": row.pk, "item_id": row.item_id,
                     "related_season_id": row.related_season_id,
                     "created_at": row.created_at, "watch_operation_id": row.watch_operation_id,
                     **{field: getattr(row, field) for field in WATCH_FIELDS}} for row in rows],
    }


def _title_key(title):
    return " ".join((title or "").casefold().split())


def _unique_index(episodes, key):
    index = defaultdict(list)
    for episode in episodes:
        index[key(episode)].append(episode["provider_episode_id"])
    return {value: ids[0] for value, ids in index.items() if value and len(ids) == 1}


def suggest_episodes(rows, order):
    """Propose a destination per watch, strongest evidence first.

    Suggestions are pre-selected on screen but never applied without the user
    confirming them: an air date or exact title can only be wrong if the
    providers disagree, while an equal season/episode number is frequently
    wrong (that is how a split two-parter shifts every later episode).
    """
    episodes = order.catalogue["episodes"]
    by_date = _unique_index(episodes, lambda row: (row.get("air_date") or "")[:10])
    by_title = _unique_index(episodes, lambda row: _title_key(row["title"]))
    by_coordinate = {
        (row["season_number"], row["episode_number"]): row["provider_episode_id"]
        for row in episodes
    }
    suggestions = {}
    for row in rows:
        item = row.item
        aired = item.release_datetime.date().isoformat() if item.release_datetime else ""
        candidates = (
            ("air_date", by_date.get(aired)),
            ("title", by_title.get(_title_key(item.title))),
            ("coordinate", by_coordinate.get((item.season_number, item.episode_number))),
        )
        for basis, episode_id in candidates:
            if episode_id:
                suggestions[row.pk] = {"episode_id": episode_id, "basis": basis}
                break
    return suggestions


def _review_rows(state, rows):
    """Describe each watch with its old coordinates, ordered as a reader expects."""
    items = {row.pk: row.item for row in rows}
    described = []
    for watch in state["watches"]:
        item = items[watch["id"]]
        described.append({
            **watch, "season_number": item.season_number,
            "episode_number": item.episode_number,
            "air_date": item.release_datetime.date().isoformat() if item.release_datetime else None,
        })
    return sorted(described, key=lambda row: (
        row["season_number"] or 0, row["episode_number"] or 0,
        row["end_date"].timestamp() if row["end_date"] else 0, row["id"],
    ))


def preview_change(tv, order):
    """Propose only stable-ID matches; other evidence is a separate suggestion."""
    if order.show_id != tv.item_id:
        raise ValueError("Episode order belongs to another show")
    rows = list(_watches(tv).select_related("item"))
    identities = {row["provider_episode_id"] for row in order.catalogue["episodes"]}
    mappings = []
    for row in rows:
        proven = row.item.source == order.provider and row.item.provider_episode_id in identities
        mappings.append({"watch_ids": [row.pk], "episode_ids": [row.item.provider_episode_id]
                         if proven else [], "archive": False})
    state = _state(tv, order, rows)
    proven_ids = {mapping["watch_ids"][0] for mapping in mappings if mapping["episode_ids"]}
    suggestions = {
        watch_id: suggestion
        for watch_id, suggestion in suggest_episodes(rows, order).items()
        if watch_id not in proven_ids
    }
    return {"token": _digest(state), "resolutions": mappings,
            "suggestions": suggestions, "watches": _review_rows(state, rows)}


def order_episode_item(order, row):
    """Return the item for one episode of a selected order, creating it if needed."""
    item, _ = Item.objects.get_or_create(
        media_type="episode", media_id=order.media_id, source=order.provider,
        season_number=row["season_number"], episode_number=row["episode_number"],
        defaults={"episode_order": order,
                  "provider_episode_id": row["provider_episode_id"],
                  "title": row["title"], "image": row.get("image") or "",
                  "runtime_minutes": row.get("runtime")},
    )
    return item


def _destinations(tv, order, catalogue, identities):
    """Return each destination's season and episode item, reading each only once.

    A long series has over a thousand destinations; looking each one up
    separately is what made a remap outlast a web server's timeout.
    """
    lookup = {"media_id": order.media_id, "source": order.provider}
    existing = {
        (item.season_number, item.episode_number): item
        for item in Item.objects.filter(media_type="episode", **lookup)
    }
    seasons, destinations = {}, {}
    for identity in identities:
        metadata = catalogue[identity]
        number = metadata["season_number"]
        if number not in seasons:
            season_item, _ = Item.objects.get_or_create(
                media_type="season", season_number=number, episode_number=None, **lookup,
                defaults={"episode_order": order, "title": tv.item.title, "image": tv.item.image},
            )
            season = Season.all_objects.filter(related_tv=tv, item=season_item).first()
            if season is None:
                season = Season(related_tv=tv, item=season_item, user=tv.user, status=tv.status)
                Season.all_objects.bulk_create([season])
            seasons[number] = season
        item = existing.get((number, metadata["episode_number"]))
        if item is None:
            item = order_episode_item(order, metadata)
        destinations[identity] = (seasons[number], item)
    Season.all_objects.filter(pk__in=[season.pk for season in seasons.values()]).update(
        order_archived=False,
    )
    return destinations


def _move_watches(watches):
    """Save relocated viewings in batches."""
    Episode.all_objects.bulk_update(
        watches, ["item", "related_season", "order_archived", *WATCH_FIELDS], batch_size=200,
    )


@transaction.atomic
def apply_change(tv, order, *, token, resolutions):
    """Apply a fully resolved preview without emitting external watch decisions."""
    from app.services.sync_lock import tracking_mutation
    from app.services.watch_state import project_watch_states_bulk

    tv = TV.objects.select_for_update().get(pk=tv.pk, user_id=tv.user_id)
    order = EpisodeOrder.objects.select_for_update().get(pk=order.pk)
    if order.show_id != tv.item_id:
        raise ValueError("Episode order belongs to another show")
    rows = list(_watches(tv, lock=True))
    before = _state(tv, order, rows)
    if _digest(before) != token:
        raise ValueError("History or catalogue changed; preview again")
    by_id = {row.pk: row for row in rows}
    catalogue = {row["provider_episode_id"]: row for row in order.catalogue["episodes"]}
    seen = set()
    for resolution in resolutions:
        sources = resolution.get("watch_ids", [])
        targets = resolution.get("episode_ids", [])
        if not sources or len(set(sources)) != len(sources) or seen.intersection(sources) or not set(sources) <= by_id.keys():
            raise ValueError("Every watch must be resolved exactly once")
        seen.update(sources)
        if resolution.get("archive"):
            if targets:
                raise ValueError("Archived watches cannot also map to episodes")
            continue
        if not targets or len(set(targets)) != len(targets) or not set(targets) <= catalogue.keys():
            raise ValueError("Select destination episode identities or explicitly archive")
        if len(sources) > 1 and len(targets) > 1:
            raise ValueError("Resolve combinations separately from splits")
        fields = resolution.get("fields", {})
        if not set(fields) <= set(WATCH_FIELDS):
            raise ValueError("Unsupported watch metadata")
        for field in WATCH_FIELDS:
            if len({str(getattr(by_id[source], field)) for source in sources}) > 1 and field not in fields:
                raise ValueError(f"Explicitly resolve conflicting {field}")
    if seen != by_id.keys():
        raise ValueError("Every watch must be resolved exactly once")
    touched = {row.item_id for row in rows}
    moved_days = [row.end_date for row in rows]
    created, moved = [], []
    # One publish boundary for the whole remap, so sync connections receive the
    # result once instead of after every row.
    with tracking_mutation(Episode.all_objects.filter(related_season__related_tv=tv)):
        Episode.all_objects.filter(pk__in=by_id).update(order_archived=True)
        Season.all_objects.filter(related_tv=tv).update(order_archived=True)
        destinations = _destinations(tv, order, catalogue, [
            identity for resolution in resolutions if not resolution.get("archive")
            for identity in resolution["episode_ids"]
        ])
        for resolution in resolutions:
            if resolution.get("archive"):
                continue
            source = by_id[resolution["watch_ids"][0]]
            values = {field: getattr(source, field) for field in WATCH_FIELDS}
            values.update(resolution.get("fields", {}))
            for index, identity in enumerate(resolution["episode_ids"]):
                season, item = destinations[identity]
                touched.add(item.pk)
                if index == 0:
                    source.item, source.related_season = item, season
                    source.order_archived = False
                    for field, value in values.items():
                        setattr(source, field, value)
                    moved.append(source)
                else:
                    clone = Episode(item=item, related_season=season, **values)
                    clone.full_clean(exclude=["watch_operation_id"])
                    Episode.all_objects.bulk_create([clone])
                    created.append(clone.pk)
                    Episode.objects.filter(pk=clone.pk).update(created_at=source.created_at)
        _move_watches(moved)
        TV.objects.filter(pk=tv.pk).update(active_episode_order=order)
    journal = EpisodeOrderChange.objects.create(
        user=tv.user, tv=tv, order=order,
        # A combination carries the kept viewing's dates and scores.
        mappings=json.loads(json.dumps(resolutions, cls=DjangoJSONEncoder)),
        before_state=json.loads(json.dumps(
            {**before, "created_watch_ids": created}, cls=DjangoJSONEncoder,
        )),
    )
    project_watch_states_bulk(
        tv.user, Item.objects.filter(pk__in=touched), record_changes=False,
    )
    journal.before_state = {**journal.before_state, "after_watches": {
        str(row.pk): _watch_values(row) for row in _watches(tv)
    }}
    journal.save(update_fields=["before_state"])
    moved_days += [
        resolution.get("fields", {}).get("end_date") for resolution in resolutions
    ]
    _announce_order_change(tv, moved_days)
    return journal


def _announce_order_change(tv, moved_days):
    """Refresh what a remap changes; its queryset writes fire no signals.

    The plays move between episodes and seasons, so the library pages (progress,
    time left), History (episode numbers and titles) and Statistics all read
    something new for the days before and after the remap.
    """
    from app import history_cache, signals

    day_keys = sorted(
        {key for day in moved_days if day and (key := history_cache.history_day_key(day))}
    )
    signals._handle_media_cache_change(
        tv.user_id,
        MediaTypes.EPISODE.value,
        reason="episode_order_change",
        history_specs=signals._history_specs(day_keys),
        statistics_day_values=day_keys,
        force_history_days=True,
    )


def _watch_values(row):
    """Return a watch's editable fields in their stored (JSON) form."""
    return json.loads(json.dumps(
        {field: getattr(row, field) for field in WATCH_FIELDS}, cls=DjangoJSONEncoder,
    ))


def latest_reversible_change(tv):
    """Return the change that produced the active order, unless already undone."""
    if not tv.active_episode_order_id:
        return None
    for change in EpisodeOrderChange.objects.filter(tv=tv).order_by("-pk").iterator():
        if not change.before_state.get("reverted"):
            return change if change.order_id == tv.active_episode_order_id else None
    return None


def _revert_blocker(change, current):
    """Say why an undo would lose data, or return None when it is safe."""
    state = change.before_state
    after = state.get("after_watches")
    if after is None:  # journal written before the resulting state was recorded
        known = {str(row["id"]) for row in state["watches"]}
        known.update(str(pk) for pk in state.get("created_watch_ids", []))
        after = dict.fromkeys(known)
    rows = {str(row.pk): row for row in current}
    if rows.keys() - after.keys():
        return "Viewings were added since the ordering changed, so it cannot be undone"
    if any(after[pk] is not None and _watch_values(row) != after[pk] for pk, row in rows.items()):
        return "Viewings were edited since the ordering changed, so it cannot be undone"
    if any(after[pk] is not None for pk in after.keys() - rows.keys()):
        return "Viewings were removed since the ordering changed, so it cannot be undone"
    return None


def can_revert(tv):
    """Report whether the latest order change can be undone without losing data."""
    change = latest_reversible_change(tv)
    return change is not None and _revert_blocker(change, list(_watches(tv))) is None


@transaction.atomic
def revert_change(tv):
    """Undo the latest order change, refusing once newer viewings depend on it."""
    from django.utils.dateparse import parse_datetime

    from app.services.sync_lock import tracking_mutation
    from app.services.watch_state import project_watch_states_bulk

    tv = TV.objects.select_for_update().get(pk=tv.pk, user_id=tv.user_id)
    change = latest_reversible_change(tv)
    if change is None:
        raise ValueError("There is no episode ordering change to undo")
    before = change.before_state
    restored = {row["id"]: row for row in before["watches"]}
    created = set(before.get("created_watch_ids", []))
    current = list(_watches(tv, lock=True))
    blocker = _revert_blocker(change, current)
    if blocker:
        raise ValueError(blocker)
    touched = {row.item_id for row in current}
    moved_days = [row.end_date for row in current]
    previous = before["active_order"]
    # The journal only names rows by id, so look them up within this show.
    own = Episode.all_objects.filter(related_season__related_tv=tv)
    with tracking_mutation(own):
        own.filter(pk__in=created).delete()
        watches = own.in_bulk(restored)
        for watch_id, watch in watches.items():
            row = restored[watch_id]
            values = {field: row[field] for field in WATCH_FIELDS}
            for field in ("start_date", "end_date"):
                if isinstance(values[field], str):
                    values[field] = parse_datetime(values[field])
            watch.item_id = row["item_id"]
            watch.related_season_id = row["related_season_id"]
            watch.order_archived = False
            for field, value in values.items():
                setattr(watch, field, value)
            touched.add(row["item_id"])
            moved_days.append(values["end_date"])
        _move_watches(list(watches.values()))
        Season.all_objects.filter(related_tv=tv, item__episode_order_id=change.order_id).update(
            order_archived=True,
        )
        Season.all_objects.filter(related_tv=tv).filter(
            Q(pk__in={row["related_season_id"] for row in restored.values()})
            | Q(item__episode_order_id=previous),
        ).update(order_archived=False)
        TV.objects.filter(pk=tv.pk).update(active_episode_order=previous)
    change.before_state = {**before, "reverted": True}
    change.save(update_fields=["before_state"])
    project_watch_states_bulk(
        tv.user, Item.objects.filter(pk__in=touched), record_changes=False,
    )
    _announce_order_change(tv, moved_days)
    return change
