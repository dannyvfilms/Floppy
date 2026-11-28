"""Permanent video addresses, viewer visibility, and explicit catalog decisions."""

from collections import defaultdict
from itertools import batched
from types import SimpleNamespace
from uuid import UUID, uuid4

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import models, transaction
from django.db.models import Exists, F, OuterRef, Q, Subquery, Value
from django.db.models.functions import Cast, Coalesce, Concat, Replace
from django.urls import reverse

from app.models import FloppyIdentity, FloppyIdentityDecision, FloppyIdentityMembership
from app.services import sync_lock
from app.services.sync_lock import (
    lock_identity_graph,
    owned_catalog_relations,
    run_catalog_write,
)

_ACTIONS = {
    "link": ("title", True),
    "unlink": ("title", False),
    "link_edition": ("edition", True),
    "unlink_edition": ("edition", False),
    "same_edition": ("version", True),
    "different_edition": ("version", False),
    "add_part": ("part", True),
    "remove_part": ("part", False),
}
_VIDEO_TYPES = {"anime", "movie", "tv", "season", "episode"}
PUBLIC_DETAIL_SOURCES = frozenset({"tmdb", "tvdb", "imdb", "mal"})
_SOURCE_RECORD_LIMIT = 50


def _owner(viewer):
    return viewer if isinstance(viewer, int) else getattr(viewer, "pk", None)


def identity_for_item(item):
    """Return the permanent published address of an eligible saved Item."""
    if not item or not item.pk or item.media_type not in _VIDEO_TYPES:
        return None
    try:
        return item.floppy_identity
    except FloppyIdentity.DoesNotExist:
        if item.media_type == "anime":
            # A catalog refresh can supply the first known format on this Item.
            item._state.fields_cache.pop("floppy_identity", None)
        return None


def publish_anime_formats(rows, write):
    """Reissue changed state when an existing untyped anime receives its first UUID."""

    def publish():
        pending = list(
            rows.filter(media_type="anime")
            .exclude(Exists(FloppyIdentity.objects.filter(item_id=OuterRef("pk"))))
            .order_by("pk")
            .select_for_update(nowait=True)
            .values_list("pk", flat=True)
        )
        result = write()
        if pending:
            published = list(
                FloppyIdentity.objects.filter(item_id__in=pending).values_list(
                    "item_id", flat=True
                )
            )
            if published:
                sync_lock.publish_relationship_change(None, published)
        return result

    return run_catalog_write(publish, "Publish typed anime address")


def resolve_identity(kind, public_id):
    """Resolve exactly the published type and UUID, including a removed Item."""
    try:
        key = UUID(str(public_id))
    except (TypeError, ValueError, AttributeError) as exc:
        raise FloppyIdentity.DoesNotExist from exc
    return FloppyIdentity.objects.get(kind=kind, pk=key)


def source_identities(
    source,
    media_type,
    media_id,
    *,
    season_number=None,
    episode_number=None,
    library_media_type=None,
):
    """Look up a legacy source address in its original catalog and bucket."""
    rows = FloppyIdentity.objects.filter(
        source=source,
        media_type=media_type,
        media_id=str(media_id),
        season_number=season_number,
        episode_number=episode_number,
    )
    if library_media_type is not None:
        rows = rows.filter(library_media_type=library_media_type)
    return rows.order_by("original_item_id", "pk")


def _group(viewer):
    roots = []
    if owner_id := _owner(viewer):
        roots.append(
            Subquery(
                FloppyIdentityMembership.objects.filter(
                    identity_id=OuterRef("pk"), owner_id=owner_id
                ).values("group_id")[:1]
            )
        )
    return Coalesce(
        *roots, F("shared_group_id"), F("pk"), output_field=models.UUIDField()
    )


def identity_group_expression(viewer, item_field="pk", *, identity_field=None):
    """Group by the addressed UUID when present, otherwise by the physical Item."""
    uuid = Replace(Cast(_group(viewer), models.CharField()), Value("-"), Value(""))
    addresses = FloppyIdentity.objects.annotate(key=Concat(Value("floppy:"), uuid))
    keys = []
    if identity_field is not None:
        keys.append(
            Subquery(addresses.filter(pk=OuterRef(identity_field)).values("key")[:1])
        )
    keys.append(
        Subquery(addresses.filter(item_id=OuterRef(item_field)).values("key")[:1])
    )
    return Coalesce(
        *keys,
        Concat(Value("item:"), Cast(F(item_field), models.CharField())),
        output_field=models.CharField(),
    )


def item_group_keys(viewer, items, item_ids):
    """Resolve grouping keys from an eligible Item queryset in bounded batches."""
    keys = {}
    for batch in batched(item_ids, 500):
        keys.update(
            items.filter(pk__in=batch).values_list(
                "pk", identity_group_expression(viewer)
            )
        )
    return keys


def identity_refs(items, viewer):
    """Return original and effective typed IDs in one indexed query per response page."""
    ids = {item.pk for item in items if item and item.media_type in _VIDEO_TYPES}
    return {
        pk: {"floppy_id": str(identity), "floppy_kind": kind, "group_id": str(root)}
        for pk, identity, kind, root in FloppyIdentity.objects.filter(item_id__in=ids)
        .annotate(root=_group(viewer))
        .values_list("item_id", "id", "kind", "root")
    }


def member_identities(identity, viewer):
    """Return the effective title members, including permanently addressed tombstones."""
    root = (
        FloppyIdentity.objects.filter(pk=identity.pk)
        .annotate(root=_group(viewer))
        .values_list("root", flat=True)
        .get()
    )
    shared = Q(shared_group_id=root) | Q(pk=root, shared_group__isnull=True)
    if owner_id := _owner(viewer):
        private = FloppyIdentityMembership.objects.filter(
            owner_id=owner_id, identity_id=OuterRef("pk")
        )
        shared = (shared & ~Exists(private)) | Exists(private.filter(group_id=root))
    return FloppyIdentity.objects.filter(shared).order_by("original_item_id", "pk")


def member_item_ids(identity, viewer):
    """Return live member keys for callers to intersect with their authorized rows."""
    return (
        member_identities(identity, viewer)
        .exclude(item_id=None)
        .values_list("item_id", flat=True)
    )


def owns_catalog_item(actor, item_id):
    """Check ownership of tracking, progress, collections or list entries for this Item."""
    from app.models import Item

    if (
        not getattr(actor, "is_authenticated", False)
        or not actor.is_active
        or not item_id
    ):
        return False
    ownership = Q(pk__in=[])
    for model, field in owned_catalog_relations():
        ownership |= Exists(
            model.objects.filter(item_id=OuterRef("pk"), **{field: actor.pk})
        )
    return Item.objects.filter(ownership, pk=item_id).exists()


def can_view_private_item(item, viewer, *, public_list=None):
    """Require an owned record, a viewable list or the exact public list containing it."""
    from lists.models import CustomList
    from lists.views_helpers import get_public_list_for_item

    if (
        viewer
        and viewer.is_authenticated
        and (
            owns_catalog_item(viewer, item.pk)
            or CustomList.objects.get_user_lists(viewer)
            .filter(items__pk=item.pk)
            .exists()
        )
    ):
        return True
    return bool(public_list and get_public_list_for_item(public_list, item))


def can_view_identity(identity, viewer, *, public_list=None):
    """Public catalogs expose metadata; a private source needs independent access."""
    if identity.source in PUBLIC_DETAIL_SOURCES:
        return True
    if identity.item_id and can_view_private_item(
        identity.item, viewer, public_list=public_list
    ):
        return True
    if viewer and viewer.is_authenticated:
        from app.models import Anime, Episode, MoviePlay

        address = Q(addressed_identity_id=identity.pk) | Q(
            selected_edition_id=identity.pk
        )
        if (
            identity.kind == "episode"
            and Episode.all_objects.filter(
                address, related_season__user=viewer
            ).exists()
        ):
            return True
        if identity.kind == "movie" and (
            MoviePlay.objects.filter(address, movie__user=viewer).exists()
            or Anime.all_objects.filter(address, user=viewer).exists()
        ):
            return True
    return False


def identity_controls(identity, viewer, *, public_list=None, owned_tracker=None):
    """Present only the editions, links and actions available in this reading context."""
    from integrations.external_references import playback_source_records
    from integrations.models import SourcePlaybackEvent

    kwargs = {"kind": identity.kind, "public_id": identity.pk}
    authenticated = bool(viewer and viewer.is_authenticated)
    personal = (
        authenticated
        and viewer.is_active
        and (
            (
                owned_tracker is not None
                and owned_tracker.item_id == identity.item_id
                and getattr(owned_tracker, "user_id", None) == viewer.pk
            )
            or owns_catalog_item(viewer, identity.item_id)
        )
    )
    shared = (
        authenticated
        and identity.item_id
        and identity.source in PUBLIC_DETAIL_SOURCES
        and viewer.has_perm("app.manage_floppy_catalog")
    )
    source_records = []
    has_sources = False
    if authenticated and identity.item_id and identity.kind in {"movie", "episode"}:
        source_records = list(
            playback_source_records(viewer, identity).values(
                "id", "integration", "review_status"
            )[: _SOURCE_RECORD_LIMIT + 1]
        )
        has_sources = (
            bool(source_records)
            or SourcePlaybackEvent.objects.filter(
                user=viewer,
                reference__user=viewer,
                reference__media_type=identity.kind,
            ).exists()
        )
    can_watch = (
        authenticated and identity.item_id and identity.kind in {"movie", "episode"}
    )
    # Every relationship write marks its endpoints. A never-linked address has
    # just its own edition while the original Item is available.
    if identity.has_relationships or identity.shared_group_id:
        edition_rows = edition_identities(identity, viewer)
        related_rows = visible_relationships(identity, viewer)
    else:
        edition_rows = (identity,) if identity.item_id else ()
        related_rows = ()
    editions = [
        {
            "floppy_id": str(edition.pk),
            "title": edition.original_title,
            "source": edition.source,
        }
        for edition in edition_rows
        if can_view_identity(edition, viewer, public_list=public_list)
    ]
    relationships = [
        {
            "target": str(target.pk),
            "relationship": relation,
            "scope": scope,
            "title": target.original_title,
            "floppy_kind": target.kind,
        }
        for target, relation, scope in related_rows
        if can_view_identity(target, viewer, public_list=public_list)
    ]
    return {
        "floppy_id": str(identity.pk),
        "floppy_kind": identity.kind,
        "canonical_url": reverse("floppy_identity_detail", kwargs=kwargs),
        "watch_operation_id": str(uuid4()) if can_watch else None,
        "source_records": source_records[:_SOURCE_RECORD_LIMIT],
        "source_records_more": len(source_records) > _SOURCE_RECORD_LIMIT,
        "identity_actions": {
            "source_link": reverse("api_floppy_link", kwargs=kwargs)
            if has_sources
            else None,
            "source_unlink": reverse("api_floppy_unlink", kwargs=kwargs)
            if source_records
            else None,
            "watch": reverse("api_floppy_watch", kwargs=kwargs) if can_watch else None,
            "personal_link": reverse("api_floppy_link", kwargs=kwargs)
            if personal
            else None,
            "shared_link": reverse("api_floppy_link", kwargs=kwargs)
            if shared
            else None,
            "unlink": reverse("api_floppy_unlink", kwargs=kwargs)
            if personal or shared
            else None,
        },
        "editions": editions,
        "relationships": relationships,
    }


def _scope(owner):
    return (
        Q(owner__isnull=True)
        if owner is None
        else Q(owner__isnull=True) | Q(owner_id=owner)
    )


def _positive(rows, owner):
    blocked = set()
    approved = {}
    for row in rows:
        if row.owner_id not in {None, owner}:
            continue
        pair = (row.left_id, row.right_id)
        if row.linked:
            if pair not in approved or row.owner_id is not None:
                approved[pair] = row
        else:
            blocked.add(pair)
    return {pair: row for pair, row in approved.items() if pair not in blocked}


def visible_relationships(identity, viewer):
    """Yield direct positive relationships visible in this viewer's catalog."""
    owner = _owner(viewer)
    rows = (
        FloppyIdentityDecision.objects.filter(
            _scope(owner),
            Q(left_id=identity.pk) | Q(right_id=identity.pk),
            current=True,
        )
        .select_related("left", "right")
        .order_by("pk")
    )
    groups = defaultdict(list)
    for row in rows:
        groups[row.family].append(row)
    for family, decisions in groups.items():
        parts = None
        if family == "part":
            _, connected = _connected((identity.pk,), family, owner, all_owners=False)
            parts = _active_parts(connected, owner)
        allowed = (
            set(member_identities(identity, viewer).values_list("pk", flat=True))
            if family == "title"
            else None
        )
        for row in _positive(decisions, owner).values():
            if parts is not None and (row.left_id, row.right_id) not in parts:
                continue
            target = row.right if row.left_id == identity.pk else row.left
            if allowed is None or target.pk in allowed:
                yield target, family, "personal" if row.owner_id else "shared"


def edition_identities(identity, viewer):
    """Explicitly selectable live editions, including the addressed edition."""
    owner = _owner(viewer)
    title = set(member_identities(identity, owner).values_list("pk", flat=True))
    ids, editions = _connected(title, "edition", owner, all_owners=False)
    if not _positive(editions, owner):
        return FloppyIdentity.objects.filter(pk=identity.pk, item_id__isnull=False)
    # A title alias can name the same selectable edition, but only an explicit
    # same-edition assertion lets us collapse two physical edition records.
    roots = _partition({key: key for key in ids}, editions, owner)
    title_roots = {roots[key] for key in title}
    candidates = {key for key, value in roots.items() if value in title_roots}
    expanded, versions = _connected(candidates, "version", owner, all_owners=False)
    known, titles = _connected(expanded, "title", owner, all_owners=False)
    title_group = _partition({key: key for key in known}, titles, owner)
    addressed = title_group[identity.pk]
    separated = set()
    for decision in titles:
        if not decision.linked:
            first, second = (
                title_group[decision.left_id],
                title_group[decision.right_id],
            )
            if first == addressed:
                separated.add(second)
            if second == addressed:
                separated.add(first)
    selectable = {key for key in expanded if title_group[key] not in separated}
    live = list(
        FloppyIdentity.objects.filter(
            pk__in=selectable, item_id__isnull=False
        ).values_list("pk", "original_item_id")
    )
    version_roots = _partition({key: key for key in expanded}, versions, owner)
    wanted = {version_roots[key] for key in candidates & selectable}
    representatives = {}
    for key, _original in sorted(live, key=lambda pair: (pair[1], pair[0])):
        if version_roots[key] in wanted:
            representatives.setdefault(version_roots[key], key)
    return FloppyIdentity.objects.filter(pk__in=representatives.values()).order_by(
        "original_item_id", "pk"
    )


def part_identities(identity, viewer):
    """Return declared parts of this package. Membership conveys no play state."""
    owner = _owner(viewer)
    _, rows = _connected((identity.pk,), "part", owner, all_owners=False)
    return FloppyIdentity.objects.filter(
        pk__in=[
            right for left, right in _active_parts(rows, owner) if left == identity.pk
        ]
    )


def _connected(seeds, family, owner, *, all_owners):
    """Read only current edges reachable from the affected records."""
    scope = Q() if all_owners else _scope(owner)
    found, edges, pending = set(seeds), {}, set(seeds)
    while pending:
        rows = FloppyIdentityDecision.objects.filter(
            scope,
            Q(left_id__in=pending) | Q(right_id__in=pending),
            family=family,
            current=True,
        ).only("owner_id", "left_id", "right_id", "linked", "origin")
        following = set()
        for row in rows:
            edges[row.pk] = row
            following.update((row.left_id, row.right_id))
        pending = following - found
        found.update(pending)
    return found, sorted(edges.values(), key=lambda row: row.pk)


def _partition(priority, decisions, owner):
    """Join compatible edges; an explicit separation also forbids indirect joins."""
    roots = {key: key for key in priority}
    members = {key: {key} for key in priority}
    blocked = defaultdict(set)
    for decision in decisions:
        if not decision.linked and decision.owner_id in {None, owner}:
            blocked[decision.left_id].add(decision.right_id)
            blocked[decision.right_id].add(decision.left_id)
    for a, b in _positive(decisions, owner):
        left, right = roots[a], roots[b]
        if left == right or blocked[left] & members[right]:
            continue
        if len(members[left]) < len(members[right]):
            left, right = right, left
        for key in members[right]:
            roots[key] = left
        members[left].update(members.pop(right))
        blocked[left].update(blocked.pop(right, set()))
    result = {}
    for group in members.values():
        representative = min(group, key=priority.__getitem__)
        result.update(dict.fromkeys(group, representative))
    return result


def _store_groups(priority, decisions, owner, left, right, linked):
    shared = _partition(priority, decisions, None)
    desired = shared if owner is None else _partition(priority, decisions, owner)
    if linked and desired[left] != desired[right]:
        msg = "These records are explicitly separated."
        raise ValidationError(msg, code="explicit_non_link")
    if owner is None:
        by_group = defaultdict(list)
        for key, root in shared.items():
            by_group[None if root == key else root].append(key)
        for root, ids in by_group.items():
            FloppyIdentity.objects.filter(pk__in=ids).exclude(
                shared_group_id=root
            ).update(shared_group_id=root)
        owners = {row.owner_id for row in decisions if row.owner_id is not None}
        owners.update(
            FloppyIdentityMembership.objects.filter(
                identity_id__in=priority
            ).values_list("owner_id", flat=True)
        )
    else:
        owners = {owner}
    for user_id in owners:
        groups = (
            desired if user_id == owner else _partition(priority, decisions, user_id)
        )
        overrides = {key: root for key, root in groups.items() if shared[key] != root}
        current = dict(
            FloppyIdentityMembership.objects.filter(
                owner_id=user_id, identity_id__in=priority
            ).values_list("identity_id", "group_id")
        )
        removed = current.keys() - overrides.keys()
        if removed:
            FloppyIdentityMembership.objects.filter(
                owner_id=user_id, identity_id__in=removed
            ).delete()
        updates = [
            FloppyIdentityMembership(owner_id=user_id, identity_id=key, group_id=value)
            for key, value in overrides.items()
            if current.get(key) != value
        ]
        if updates:
            FloppyIdentityMembership.objects.bulk_create(
                updates,
                update_conflicts=True,
                update_fields=["group"],
                unique_fields=["owner", "identity"],
            )


def _active_parts(decisions, owner):
    """Apply private part assertions only when they fit the shared package structure."""
    shared = _positive(decisions, None)
    visible = _positive(decisions, owner)
    accepted = set()
    children = defaultdict(set)
    for left, right in sorted(
        visible, key=lambda pair: (pair not in shared, visible[pair].pk)
    ):
        pending, seen = [right], set()
        while pending and left not in seen:
            key = pending.pop()
            if key not in seen:
                seen.add(key)
                pending.extend(children[key] - seen)
        if left not in seen:
            children[left].add(right)
            accepted.add((left, right))
    return accepted


def _check_editions(ids, decisions, family, owner, left, right):
    roots = _partition({key: key for key in ids}, decisions, owner)
    if roots[left] != roots[right]:
        msg = "These editions are explicitly separated."
        raise ValidationError(msg, code="explicit_non_link")
    if family == "version":
        same = {key for key, value in roots.items() if value == roots[left]}
        alternatives = FloppyIdentityDecision.objects.filter(
            _scope(owner),
            family="edition",
            current=True,
            left_id__in=same,
            right_id__in=same,
        )
        conflict = bool(_positive(alternatives, owner))
    else:
        same, versions = _connected((left, right), "version", owner, all_owners=False)
        version_roots = _partition({key: key for key in same}, versions, owner)
        conflict = version_roots[left] == version_roots[right]
    if conflict:
        msg = "The same edition cannot also be an alternate edition."
        raise ValidationError(msg, code="invalid_relationship")


def set_relationship(actor, left, right, action, *, shared=False):
    """Record an authorized correction and publish its materialized group atomically."""
    if (
        not getattr(actor, "is_authenticated", False)
        or not actor.is_active
        or (shared and not actor.has_perm("app.manage_floppy_catalog"))
    ):
        raise PermissionDenied
    return run_catalog_write(
        lambda: _change(actor, left, right, action, shared=shared, verified=False),
        "Floppy catalog relationship",
    )


def _change(
    actor,
    left,
    right,
    action,
    *,
    shared,
    verified,
    verified_owner=None,
    evidence=None,
    refresh=None,
    graph_locked=False,
    locked_endpoints=None,
):
    if not graph_locked and locked_endpoints is None:
        lock_identity_graph()
    if action not in _ACTIONS or left.pk == right.pk:
        msg = "Choose two different records and a supported relationship."
        raise ValidationError(msg, code="invalid_relationship")
    endpoints = locked_endpoints
    if endpoints is None:
        endpoints = list(
            FloppyIdentity.objects.filter(pk__in=[left.pk, right.pk])
            .order_by("pk")
            .select_for_update()
        )
    by_id = {node.pk: node for node in endpoints if node.item_id}
    if {left.pk, right.pk} != by_id.keys():
        message = "A source record is unavailable."
        raise ValidationError(message, code="identity_unavailable")
    a, b = by_id[left.pk], by_id[right.pk]
    if shared and any(node.source not in PUBLIC_DETAIL_SOURCES for node in endpoints):
        raise PermissionDenied
    family, linked = _ACTIONS[action]
    if (family != "part" and a.kind != b.kind) or (
        family == "part"
        and a.kind != b.kind
        and (a.kind, b.kind)
        not in {("show", "season"), ("show", "episode"), ("season", "episode")}
    ):
        msg = "The record types are incompatible."
        raise ValidationError(msg, code="identity_kind_mismatch")
    if (
        not verified
        and not shared
        and not all(owns_catalog_item(actor, node.item_id) for node in endpoints)
    ):
        raise PermissionDenied
    owner = None if shared else (verified_owner if verified else actor.pk)
    if family != "part":
        a, b = endpoints
    current = FloppyIdentityDecision.objects.filter(
        owner_id=owner, left=a, right=b, family=family, current=True
    ).first()
    if current and current.linked == linked:
        return False
    if verified and current and not current.linked:
        return False
    if (
        linked
        and owner
        and FloppyIdentityDecision.objects.filter(
            owner_id=None, left=a, right=b, family=family, current=True, linked=False
        ).exists()
    ):
        msg = "These records are explicitly separated."
        raise ValidationError(msg, code="explicit_non_link")
    if current:
        FloppyIdentityDecision.objects.filter(pk=current.pk).update(current=False)
    FloppyIdentityDecision.objects.create(
        owner_id=owner,
        actor=actor,
        actor_original_id=getattr(actor, "pk", None),
        left=a,
        right=b,
        family=family,
        linked=linked,
        origin="provider" if verified else "manual",
        evidence=evidence or {},
    )
    ids, decisions = _connected([a.pk, b.pk], family, owner, all_owners=shared)
    physical = list(
        FloppyIdentity.objects.filter(pk__in=ids).values_list(
            "pk", "original_item_id", "item_id"
        )
    )
    if family == "title":
        _store_groups(
            {pk: (original, pk) for pk, original, _ in physical},
            decisions,
            owner,
            a.pk,
            b.pk,
            linked,
        )
    elif family == "part":
        if linked and (a.pk, b.pk) not in _active_parts(decisions, owner):
            msg = "A package cannot contain itself."
            raise ValidationError(msg, code="invalid_relationship")
    elif linked:
        _check_editions(ids, decisions, family, owner, a.pk, b.pk)
    FloppyIdentity.objects.filter(pk__in=[a.pk, b.pk], has_relationships=False).update(
        has_relationships=True
    )
    notify = refresh if refresh is not None else defaultdict(set)
    physical_ids = {pk: item for pk, _original, item in physical if item is not None}
    if shared and any(row.owner_id is not None for row in decisions):
        public, _ = _connected((a.pk, b.pk), family, None, all_owners=False)
        notify[None].update(physical_ids[pk] for pk in public if pk in physical_ids)
        for user_id in {row.owner_id for row in decisions if row.owner_id is not None}:
            private, _ = _connected((a.pk, b.pk), family, user_id, all_owners=False)
            notify[user_id].update(
                physical_ids[pk] for pk in private - public if pk in physical_ids
            )
    else:
        notify[owner].update(physical_ids.values())
    if refresh is None:
        for user_id, items in notify.items():
            if items:
                sync_lock.publish_relationship_change(user_id, sorted(items))
    left.has_relationships = right.has_relationships = True
    return True


def link_vetoed(left, right, owners):
    """Test whether joining two identities violates any separation in applicable graphs."""
    if not left.has_relationships or not right.has_relationships:
        return False
    for owner in {None, *owners}:
        nodes, rows = _connected((left.pk, right.pk), "title", owner, all_owners=False)
        if not any(not row.linked for row in rows):
            continue
        probe = SimpleNamespace(
            left_id=left.pk, right_id=right.pk, linked=True, owner_id=owner
        )
        roots = _partition({key: key for key in nodes}, [*rows, probe], owner)
        if roots[left.pk] != roots[right.pk]:
            return True
    return False


class _HeldLinksError(Exception):
    """Reject a batch of verified links atomically when any pair is vetoed."""


def _require_allowed_link(left, right, owners):
    if not left or not right or link_vetoed(left, right, owners):
        raise _HeldLinksError


def apply_verified_links(pairs, *, shared, verified_owner, owners, evidence):
    """Atomically record verified links for item pairs, rolling back all on any veto."""
    item_ids = {pk for before, after in pairs for pk in (before.pk, after.pk)}
    try:
        with transaction.atomic():
            lock_identity_graph()
            by_item = {
                node.item_id: node
                for node in FloppyIdentity.objects.filter(item_id__in=item_ids)
                .order_by("pk")
                .select_for_update()
            }
            refresh = defaultdict(set)
            for before, after in pairs:
                left, right = by_item.get(before.pk), by_item.get(after.pk)
                # Reused endpoints see the relationship flags set by earlier pairs.
                _require_allowed_link(left, right, owners)
                _change(
                    None,
                    left,
                    right,
                    "link",
                    shared=shared,
                    verified=True,
                    verified_owner=verified_owner,
                    evidence=evidence,
                    refresh=refresh,
                    locked_endpoints=sorted((left, right), key=lambda node: node.pk),
                )
            for owner, affected in refresh.items():
                if affected:
                    sync_lock.publish_relationship_change(owner, sorted(affected))
    except (_HeldLinksError, ValidationError):
        return False
    return True


def record_verified_link(left, right):
    """Join a typed TMDB/TVDB pair only when both current official catalogs confirm it."""
    from app.models import Item
    from app.services.episode_evidence import lock_episode_series
    from app.services.episode_matching import (
        EpisodeCatalogue,
        match_episode,
        match_season,
    )
    from app.services.tv_switch_decision import verify_tmdb_tvdb_series_pair

    if (
        left.kind != right.kind
        or left.kind not in {"show", "season", "episode"}
        or left.media_type != right.media_type
        or left.media_type != ("tv" if left.kind == "show" else left.kind)
        or (left.library_media_type == "anime") != (right.library_media_type == "anime")
        or any(
            node.library_media_type not in {"tv", "anime", node.media_type}
            for node in (left, right)
        )
        or (
            {left.source, right.source} != {"tmdb", "tvdb"}
            or left.order_key
            or right.order_key
            or not left.item_id
            or not right.item_id
        )
    ):
        return False
    tm, tv = (left, right) if left.source == "tmdb" else (right, left)
    first, second = sorted((left.pk, right.pk))
    if FloppyIdentityDecision.objects.filter(
        left_id=first,
        right_id=second,
        current=True,
        owner__isnull=True,
        family="title",
    ).exists():
        return False
    if verify_tmdb_tvdb_series_pair(tm.media_id, tv.media_id) != tv.media_id:
        return False

    def publish():
        lock_identity_graph()
        lock_episode_series([("tmdb", tm.media_id), ("tvdb", tv.media_id)])
        items = {
            item.pk: item
            for item in Item.objects.filter(pk__in=[tm.item_id, tv.item_id])
            .select_for_update(nowait=True)
            .order_by("pk")
        }
        for anchor in (tm, tv):
            item = items.get(anchor.item_id)
            if (
                not item
                or item.episode_order_id
                or (
                    item.source,
                    item.media_id,
                    item.media_type,
                    item.library_media_type,
                    item.season_number,
                    item.episode_number,
                )
                != (
                    anchor.source,
                    anchor.media_id,
                    anchor.media_type,
                    anchor.library_media_type,
                    anchor.season_number,
                    anchor.episode_number,
                )
            ):
                return False
        evidence = {"series": {"tmdb": tm.media_id, "tvdb": tv.media_id}}
        if tm.kind != "show":
            source = EpisodeCatalogue("tmdb", tm.media_id, "tvdb")
            target = EpisodeCatalogue("tvdb", tv.media_id, "tmdb")
            if tm.kind == "season":
                if match_season(source, target, tm.season_number) != tv.season_number:
                    return False
            else:
                native, peer_native = (
                    items[tm.item_id].provider_episode_id,
                    items[tv.item_id].provider_episode_id,
                )
                if (
                    not native
                    or not peer_native
                    or match_episode(
                        source, target, tm.season_number, tm.episode_number, native
                    )
                    != (tv.season_number, tv.episode_number, peer_native)
                ):
                    return False
            evidence["catalog_revisions"] = [source.revisions, target.revisions]
        return _change(
            None,
            tm,
            tv,
            "link",
            shared=True,
            verified=True,
            evidence=evidence,
            graph_locked=True,
        )

    try:
        return run_catalog_write(publish, "verified Floppy catalog relationship")
    except ValidationError:
        return False
