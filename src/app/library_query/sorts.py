"""The sort registry: one definition per sort key, shared by every surface.

A ``SortDef`` has a SQL expression, or is computed in Python from the
hydrated candidate (reusing the media list's value function). Every surface
orders the same way: the value with nulls last, then the lower-cased title without a leading article (``app.title_sort``),
season and episode numbers, then the item id, all following the requested
direction (``executor.tie_breakers``). Equal values therefore cannot move
between pages.
"""

from __future__ import annotations

import inspect
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from django.db.models import (
    BigIntegerField,
    Case,
    CharField,
    Count,
    DateTimeField,
    Exists,
    ExpressionWrapper,
    F,
    IntegerField,
    Max,
    Min,
    OuterRef,
    Q,
    Subquery,
    Value,
    When,
)
from django.db.models.fields.json import KeyTextTransform, KeyTransform
from django.db.models.functions import Coalesce, Greatest, Lower, NullIf
from django.db.models.lookups import Exact, IsNull
from django.utils import timezone

from app.library_query.filters import (
    NEEDS_MAX_PROGRESS,
    NEEDS_MEDIA,
    NEEDS_RUNTIME,
    TypeContext,
    latest_value,
)
from app.models.choices import Status
from app.models.item import rating_expression
from app.title_sort import title_sort_expr

if TYPE_CHECKING:
    from collections.abc import Callable


# A seeded multiplicative hash: a fixed permutation of ids per seed, computed
# identically in SQL and Python, so a shuffled shelf pages without repeats or
# gaps. The seed is mixed in before a second multiply; adding it last would
# only rotate the same order. Every product stays inside a signed 64-bit int.
RANDOM_MODULUS = 4294967291
RANDOM_MULTIPLIER = 2654435761
RANDOM_MIXER = 1103515245


@dataclass(frozen=True)
class SortDef:
    """How one sort key orders candidates.

    ``sql`` returns ``None`` for a media type whose value it cannot express;
    the query is then ordered in Python.
    """

    keys: tuple[str, ...]
    sql: Callable[[TypeContext, int], object] | None = None
    needs: frozenset[str] = field(default_factory=frozenset)
    # Tracker-derived values differ per media type; the executor coalesces
    # them when a query spans several types.
    tracker: bool = False
    # Computes values for one batch of candidates, in order, for sorts whose
    # values need per-batch annotation. Receives (user, candidates, direction).
    batch_values: Callable[[object, list, str], list] | None = None
    # A sort whose value already encodes the direction is always ordered
    # ascending (for composite orders such as "upcoming, then recent").
    direction_in_value: bool = False
    # A composite order in SQL: returns ``(annotations, order_by keys)`` for
    # one media type, given (ctx, seed, requested direction), or None when
    # that type cannot express it. Keys refer to the annotations by name so an
    # expensive subquery is computed once per row. It must order exactly like
    # ``batch_values``, which still serves queries a Python filter scans.
    sql_order: Callable[[TypeContext, int, str], tuple | None] | None = None
    # The Python value reads nothing from a show's tracker row beyond what
    # ``app.tv_show_facts.TrackedShow`` carries, so a scan need not hydrate
    # seasons and plays to compute it. Other media types are unaffected.
    tv_facts: bool = False
    # The Python value reads the candidate's item and nothing of its tracker
    # rows, so a scan ordering by it loads no tracker. Only for a sort without
    # a SQL form; a filter that reads the tracker still loads it.
    item_only: bool = False
    # For a movie the Python value reads the item and the tracker's own
    # columns (status, progress, end date, creation), so a scan attaches an
    # ``app.movie_rows.MovieRow`` instead of a model. Other types unaffected.
    movie_rows: bool = False


def _field(name: str):
    return lambda ctx, seed: F(name)


def _tracker_aggregate(sort_key: str):
    """Order by the value ``_aggregate_item_data`` computes across rows."""
    field_name = {
        "start_date": "start_date",
        "end_date": "end_date",
        # Last watched is derived from the same rows, but falls back to
        # progressed_at for entries that are still in progress.
        "last_watched": "end_date",
        "progress": "progress",
    }[sort_key]

    def build(ctx: TypeContext, seed: int):
        from app.models import BasicMedia

        subqueries = []
        for source in ctx.sources:
            if source.is_episode:
                value = F(field_name)
                if sort_key == "last_watched":
                    value = Coalesce("end_date", Case(
                        When(status=Status.IN_PROGRESS.value, then=F("start_date")),
                    ))
                if sort_key != "progress":
                    aggregate = Min if sort_key == "start_date" else Max
                    subqueries.append(Subquery(
                        source.item_rows(ctx.user).order_by().values("item_id")
                        .annotate(value=aggregate(value)).values("value")[:1],
                    ))
                continue
            if not source.has_field(field_name):
                # The value is derived in Python (TV dates come from seasons).
                return None
            subquery = BasicMedia.objects._aggregated_sort_subquery(
                source.model,
                ctx.user,
                source.model._meta.model_name,
                sort_key,
                outer_ref="pk",
            )
            if subquery is not None:
                subqueries.append(subquery)
        if not subqueries:
            return Value(None)
        return subqueries[0] if len(subqueries) == 1 else Coalesce(*subqueries)

    return build


def _latest_score(ctx: TypeContext, seed: int):
    """Order by the score on the most recently active scored row."""
    return latest_value(ctx, "score", Q(score__isnull=False))


def _stores_progressed_at(model) -> bool:
    """Return whether ``progressed_at`` on this model is its stored column.

    TV and Season inherit the column but replace the attribute with a value
    derived from their episodes; Episode reports none. Only the column can be
    read in SQL.
    """
    from functools import cached_property

    stored = any(field.attname == "progressed_at" for field in model._meta.concrete_fields)
    attribute = inspect.getattr_static(model, "progressed_at", None)
    return stored and not isinstance(attribute, (property, cached_property))


def _progressed_at(ctx: TypeContext, seed: int):
    """Order by ``progressed_at`` on the row a scan displays.

    That is the item's newest tracker row by ``created_at`` (``_attach_media``
    keeps it; ``_aggregate_item_data`` leaves the value alone), not the
    latest ``progressed_at`` across repeat viewings.
    """
    from app.library_query.trackers import AlbumSource, PodcastShowSource
    from app.models import Podcast, PodcastShowTracker

    subqueries = []
    for source in ctx.sources:
        if source.is_episode:
            # An episode card reports no progressed_at.
            continue
        if isinstance(source, PodcastShowSource):
            # Handled below: a show tracker replaces the podcast row.
            continue
        if isinstance(source, AlbumSource) or not _stores_progressed_at(source.model):
            return None
        value = Subquery(
            source.item_rows(ctx.user)
            .order_by("-created_at", "-id")
            .values("progressed_at")[:1],
        )
        if source.model is Podcast:
            # A tracked show is displayed through its show tracker, which has
            # no progressed_at.
            show_tracked = PodcastShowTracker.objects.filter(
                user=ctx.user,
                show__podcast_uuid=OuterRef("media_id"),
                show__source=OuterRef("source"),
            )
            value = Case(
                When(Exists(show_tracked), then=Value(None)),
                default=value,
            )
        subqueries.append(value)
    if not subqueries:
        return Value(None, output_field=DateTimeField())
    return subqueries[0] if len(subqueries) == 1 else Coalesce(*subqueries)


def _first_created(ctx: TypeContext, seed: int):
    """Order by when the item was first tracked, not its latest row.

    A rewatch adds a newer tracker row; Date Added must stay the earliest one,
    matching the media list's ``aggregated_created_at``.
    """
    subqueries = [
        Subquery(
            source.item_rows(ctx.user)
            .order_by()
            .values("item_id")
            .annotate(value=Min("created_at"))
            .values("value")[:1],
        )
        for source in ctx.sources
    ]
    return subqueries[0] if len(subqueries) == 1 else Coalesce(*subqueries)


def _list_added(ctx: TypeContext, seed: int):
    """Order by when the item joined ``sort_list_id``."""
    from lists.models import CustomListItem

    if ctx.sort_list_id is None:
        return None
    return Subquery(
        CustomListItem.objects.filter(
            custom_list_id=ctx.sort_list_id,
            item_id=OuterRef("pk"),
        )
        .order_by("-date_added")
        .values("date_added")[:1],
    )


# Room for a list's positions below each tier rank in the ``list_tier`` value.
LIST_TIER_SPAN = 1_000_000


def _list_tier(ctx: TypeContext, seed: int):
    """Order by the item's tier in ``sort_list_id``, then its place in that tier.

    Tiers follow the list's tier order; Unranked comes last. Within a tier the
    list's own order (``date_added``, then id) applies, as in the custom sort.
    """
    from lists.models import CustomList, CustomListItem
    from lists.tiers import resolve_tiers

    if ctx.sort_list_id is None:
        return None
    custom_list = CustomList.objects.filter(pk=ctx.sort_list_id).first()
    tier_ids = [tier["id"] for tier in resolve_tiers(custom_list)] if custom_list else []
    members = CustomListItem.objects.filter(custom_list_id=ctx.sort_list_id)
    earlier = (
        members.filter(
            Q(date_added__lt=OuterRef("date_added"))
            | Q(date_added=OuterRef("date_added"), id__lt=OuterRef("id")),
        )
        .order_by()
        .values("custom_list_id")
        .annotate(n=Count("id"))
        .values("n")
    )
    mine = members.filter(item_id=OuterRef("pk")).annotate(
        place=Coalesce(Subquery(earlier), Value(0)),
    )
    tier = Subquery(mine.values("tier")[:1])
    rank = Case(
        *[When(Exact(tier, tier_id), then=Value(index)) for index, tier_id in enumerate(tier_ids)],
        default=Value(len(tier_ids)),
        output_field=IntegerField(),
    )
    return ExpressionWrapper(
        rank * Value(LIST_TIER_SPAN) + Subquery(mine.values("place")[:1]),
        output_field=BigIntegerField(),
    )


# Workflow order: what is planned, then under way, then done or set aside.
STATUS_RANK = (
    Status.PLANNING.value,
    Status.IN_PROGRESS.value,
    Status.COMPLETED.value,
    Status.PAUSED.value,
    Status.DROPPED.value,
)


def _status_rank(ctx: TypeContext, seed: int):
    latest = latest_value(ctx, "status")
    return Case(
        *[When(Exact(latest, status), then=Value(rank)) for rank, status in enumerate(STATUS_RANK)],
        default=Value(None),
        output_field=IntegerField(),
    )


def _platform(ctx: TypeContext, seed: int):
    """Order by the platform an item displays.

    The platform the user collected it on; else the platform an active filter
    asked for, when the item lists it; else the item's platform when it lists
    exactly one. Items listing several, with none chosen, have no platform.
    """
    from app.library_query.filters import _json_array_q
    from app.models.discovery import CollectionEntry

    collected = (
        CollectionEntry.objects.filter(user=ctx.user, item_id=OuterRef("pk"))
        .exclude(resolution="")
        .annotate(value=Lower("resolution"))
        .order_by("value")
        .values("value")[:1]
    )
    values = [Subquery(collected)]
    requested = ctx.filters.platforms if ctx.filters is not None else ()
    if requested and ctx.filters.platform_mode != "not":
        values.append(
            Case(
                When(_json_array_q("platforms", requested[0]), then=Value(requested[0].lower())),
                output_field=CharField(),
            ),
        )
    # An array index read as an expression compiles to ``->`` on Postgres and
    # ``json_extract`` on SQLite; the ``__isnull`` lookup would test for a
    # matching element instead of an index on Postgres.
    sole = Case(
        When(
            Q(IsNull(KeyTransform("1", "platforms"), True))
            & Q(IsNull(KeyTransform("0", "platforms"), False)),
            then=NullIf(Lower(KeyTextTransform("0", "platforms")), Value("")),
        ),
        output_field=CharField(),
    )
    values.append(sole)
    return Coalesce(*values, output_field=CharField())


def random_rank(item_id: int, seed: int) -> int:
    """Return an item's position key in the ``seed`` shuffle."""
    mixed = (item_id * RANDOM_MULTIPLIER + seed % RANDOM_MODULUS) % RANDOM_MODULUS
    return (mixed * RANDOM_MIXER) % RANDOM_MODULUS


def _random_sql(ctx: TypeContext, seed: int):
    mixed = (F("pk") * RANDOM_MULTIPLIER + seed % RANDOM_MODULUS) % RANDOM_MODULUS
    return ExpressionWrapper(
        (mixed * RANDOM_MIXER) % RANDOM_MODULUS,
        output_field=BigIntegerField(),
    )


# Measurements where zero means "not measured": such items sort last.
MEASURED_SORT_KEYS = frozenset({"runtime", "time_watched", "time_to_beat"})
# An empty value is unknown and sorts last: measurements, and a title with no
# author (the media list's value for it is an empty string).
EMPTY_IS_UNKNOWN_SORT_KEYS = MEASURED_SORT_KEYS | {"author"}


def _activity_or_release(ctx: TypeContext, seed: int):
    """MAX(last activity, already-released release date) for one context.

    Activity is the Last Watched value (``_tracker_aggregate``'s notion). The
    release term is the item's own release date, counted only once released
    (``events.models.released_q``: date-only releases count after their local
    date ends). Types whose dates are derived in Python (TV, Season) and
    identity-based sources (music albums, podcast shows) return ``None`` so
    the query scans and ``batch_values`` prices them. The release term is
    gated on this context's media type: in a mixed-type query the executor
    coalesces the per-type expressions, and an ungated term would leak one
    type's release date into another type's rows.
    """
    from app.library_query.trackers import AlbumSource, PodcastShowSource
    from app.models import BasicMedia
    from events.models import released_q

    now = timezone.now()
    release = Case(
        When(
            Q(media_type=ctx.media_type) & released_q("release_datetime", now),
            then=F("release_datetime"),
        ),
        output_field=DateTimeField(),
    )
    subqueries = []
    for source in ctx.sources:
        if isinstance(source, (AlbumSource, PodcastShowSource)):
            return None
        if source.is_episode:
            activity = Subquery(
                source.item_rows(ctx.user).order_by().values("item_id")
                .annotate(value=Max(Coalesce(
                    "end_date",
                    Case(When(status=Status.IN_PROGRESS.value, then=F("start_date"))),
                ))).values("value")[:1],
            )
        else:
            if not source.has_field("end_date"):
                return None
            activity = BasicMedia.objects._aggregated_sort_subquery(
                source.model,
                ctx.user,
                source.model._meta.model_name,
                "last_watched",
                outer_ref="pk",
            )
            if activity is None:
                return None
        # Greatest ignores nulls on Postgres but returns null when either
        # side is null on SQLite; coalescing each side with the other makes
        # the maximum portable, and null when neither is known.
        combined = Greatest(Coalesce(activity, release), Coalesce(release, activity))
        subqueries.append(ExpressionWrapper(combined, output_field=DateTimeField()))
    if not subqueries:
        return Value(None, output_field=DateTimeField())
    return subqueries[0] if len(subqueries) == 1 else Coalesce(*subqueries)


def _activity_or_release_values(user, candidates, direction):
    """Return each candidate's Activity & Releases value, reading episodes in bulk."""
    from app.models import BasicMedia
    from events.models import MIN_VALID_RELEASE_DATETIME, is_released_datetime

    medias = [candidate.media for candidate in candidates if candidate.media is not None]
    values_by_id = {}
    if medias:
        values_by_id = {
            id(media): value
            for media, value in zip(
                medias,
                BasicMedia.objects.activity_or_release_values(medias),
                strict=True,
            )
        }
    now = timezone.now()
    values = []
    for candidate in candidates:
        if candidate.media is not None:
            values.append(values_by_id[id(candidate.media)])
            continue
        # No tracker row: no activity, but a released item still ranks by
        # its release, exactly as the SQL expression reads it.
        release = getattr(candidate.item, "release_datetime", None)
        values.append(
            release
            if release is not None
            and release.year >= MIN_VALID_RELEASE_DATETIME.year
            and is_released_datetime(release, now)
            else None
        )
    return values


def _next_episode_air_date_values(user, candidates, direction):
    """Return each candidate's next-episode air date, reading events per batch."""
    from app.models import BasicMedia

    medias = [c.media for c in candidates if c.media is not None]
    values = iter(BasicMedia.objects.next_episode_air_date_values(medias))
    return [None if candidate.media is None else next(values) for candidate in candidates]


def _media_list_value(sort_key: str):
    """Reuse the media list's Python value for keys that live in Python."""

    def value(candidate):
        from app.media_list_filters import MediaListEntry, _sort_value

        result = _sort_value(
            MediaListEntry(item=candidate.item, media=candidate.media),
            sort_key,
            None,
        )
        if sort_key in EMPTY_IS_UNKNOWN_SORT_KEYS and not result:
            return None
        return result

    return value


_MEDIA = frozenset({NEEDS_MEDIA})
_MEDIA_RUNTIME = frozenset({NEEDS_MEDIA, NEEDS_MAX_PROGRESS, NEEDS_RUNTIME})

SORTS: tuple[SortDef, ...] = (
    SortDef(("title", ""), sql=lambda ctx, seed: title_sort_expr("title")),
    SortDef(("release_date", "release_datetime"), sql=_field("release_datetime")),
    SortDef(("audience_rating",), sql=lambda ctx, seed: rating_expression("audience_rating")),
    SortDef(("critic_rating",), sql=lambda ctx, seed: rating_expression("critic_rating")),
    SortDef(("popularity",), sql=_field("trakt_popularity_rank")),
    SortDef(("id", "itemid", "mediaid"), sql=_field("media_id")),
    SortDef(("source",), sql=_field("source")),
    SortDef(("type",), sql=_field("media_type")),
    SortDef(("date_added", "added", "created_at"), sql=_first_created, tracker=True),
    # A show has no SQL form for these (its dates and progress come from its
    # seasons' plays) and one tracker row, so its value is the ``TV``
    # property, which ``TrackedShow`` reads from grouped facts.
    SortDef(("start_date", "started"), sql=_tracker_aggregate("start_date"), tracker=True, tv_facts=True),
    SortDef(("end_date", "ended"), sql=_tracker_aggregate("end_date"), tracker=True, tv_facts=True),
    SortDef(("last_watched",), sql=_tracker_aggregate("last_watched"), tracker=True, tv_facts=True),
    SortDef(("score",), sql=_latest_score, tracker=True),
    SortDef(("progress", "plays"), sql=_tracker_aggregate("progress"), tracker=True, tv_facts=True),
    SortDef(("random",), sql=_random_sql),
    SortDef(("list_added",), sql=_list_added),
    SortDef(("list_tier",), sql=_list_tier),
    SortDef(("status",), sql=_status_rank, tracker=True),
    SortDef(("platform",), sql=_platform),
    # The rest are computed in Python from the hydrated candidate.
    # Shows rank from facts (plus the episode runtime index), movies from
    # their columns; other types hydrate their tracker rows.
    SortDef(("runtime",), needs=_MEDIA_RUNTIME, tv_facts=True, movie_rows=True),
    SortDef(("time_watched",), needs=_MEDIA_RUNTIME, tv_facts=True, movie_rows=True),
    SortDef(("time_to_beat",), item_only=True),
    SortDef(("author",), item_only=True),
    # SQL for types that store the column; TV and seasons scan.
    SortDef(("updated", "progressed_at"), sql=_progressed_at, needs=_MEDIA, tracker=True),
    # Episodes left (``max_progress - progress``), both of which a
    # ``TrackedShow`` carries. The web list's grouped time-left order is its
    # own pipeline (``app.tv_sort``); this one serves the API and Expo.
    SortDef(("time_left",), needs=frozenset({NEEDS_MEDIA, NEEDS_MAX_PROGRESS}), tv_facts=True),
    SortDef(
        ("next_episode_air_date",),
        needs=_MEDIA,
        batch_values=_next_episode_air_date_values,
    ),
    # The most recent of last activity and the latest eligible release that
    # has already occurred. SQL for types that store their dates; TV and
    # seasons price their episodes in ``batch_values``.
    SortDef(
        ("activity_or_release",),
        sql=_activity_or_release,
        needs=_MEDIA,
        tracker=True,
        tv_facts=True,
        batch_values=_activity_or_release_values,
    ),
)

SORTS_BY_KEY = {key: definition for definition in SORTS for key in definition.keys}


def register(definition: SortDef) -> None:
    """Add a surface's own sort keys (for example Home's "upcoming")."""
    for key in definition.keys:
        existing = SORTS_BY_KEY.get(key)
        if existing is not None and existing is not definition:
            msg = f"Sort key {key!r} is already registered."
            raise ValueError(msg)
        SORTS_BY_KEY[key] = definition


def sort_def(sort_key: str) -> SortDef:
    """Return the definition for ``sort_key``, falling back to title."""
    return SORTS_BY_KEY.get(sort_key or "", SORTS_BY_KEY["title"])


def python_key(sort_key: str):
    """Return the Python value function for a key without a SQL expression."""
    return _media_list_value(sort_key)


# --- Child (episode / issue / track) sorts --------------------------------
#
# The one catalog of user-facing sorts for a detail page's child list. Keys
# reuse the library sort keys where the meaning is the same (``title``,
# ``release_date``, ``runtime``, ``score`` …); ``number`` is the child's own
# canonical number (episode, issue or track). A surface declares the
# capabilities its rows can actually execute, and the options it advertises
# are generated from that declaration — adding a sort here is the only edit
# a new surface needs. Labels come from ``users.models`` choices so web and
# native never drift apart. Execution lives with each surface (SQL ordering
# for catalog rows, ``sort_child_dicts`` for provider dicts); both honour
# the same contract: unknown values last in either direction, then the
# number, the normalized title and the stable original position.


@dataclass(frozen=True)
class ChildSortDef:
    """One user-facing child-list sort and the capability it needs."""

    key: str
    default_direction: str = "asc"
    aliases: tuple[str, ...] = ()


CHILD_SORTS: tuple[ChildSortDef, ...] = (
    ChildSortDef("number", aliases=("episode_number", "issue_number", "track_number")),
    ChildSortDef("title"),
    ChildSortDef("release_date", aliases=("published", "air_date", "cover_date", "date")),
    ChildSortDef("runtime", default_direction="desc", aliases=("duration",)),
    ChildSortDef("score", default_direction="desc"),
    ChildSortDef("audience_rating", default_direction="desc"),
    ChildSortDef("critic_rating", default_direction="desc"),
    ChildSortDef("popularity", default_direction="desc"),
    ChildSortDef("status"),
    ChildSortDef("plays", default_direction="desc"),
    ChildSortDef("time_watched", default_direction="desc"),
    ChildSortDef("date_added", default_direction="desc", aliases=("added",)),
    ChildSortDef("start_date", aliases=("started",)),
    ChildSortDef("end_date", default_direction="desc", aliases=("last_watched", "ended")),
    ChildSortDef("time_left"),
)

CHILD_SORTS_BY_KEY = {
    alias: definition
    for definition in CHILD_SORTS
    for alias in (definition.key, *definition.aliases)
}

# Viewer-derived sorts: a value is unknown (not zero) until the viewer has
# activity on that child, so only surfaces that join the viewer's rows may
# advertise them.
CHILD_VIEWER_SORT_KEYS = frozenset({
    "score", "audience_rating", "critic_rating", "popularity", "status", "plays", "time_watched",
    "date_added", "start_date", "end_date", "time_left",
})

# Catalog sorts: values carried by the child row itself, untracked or not.
CHILD_CATALOG_SORT_KEYS = frozenset({"number", "title", "release_date", "runtime"})


def child_sort_def(sort_key: str):
    """Return the child sort definition for ``sort_key`` (aliases included)."""
    return CHILD_SORTS_BY_KEY.get(sort_key or "")


def resolve_child_sort(sort_key, direction, capabilities, *, default_key, default_direction):
    """Resolve a requested child sort, falling back to the surface default.

    ``capabilities`` is the set of sort keys the surface can execute.
    An unknown or unsupported key — or a missing direction for a valid
    key, which takes that sort's catalog default direction — never
    raises: the surface default ``(default_key, default_direction)``
    is returned instead.
    """
    definition = child_sort_def(sort_key)
    if definition is None or definition.key not in capabilities:
        return default_key, default_direction
    if direction not in ("asc", "desc"):
        direction = definition.default_direction
    return definition.key, direction


def child_sort_options(capabilities, *, media_type=None, number_label=None, release_label=None):
    """Return the advertised ``{value, label, direction}`` options.

    Only sorts whose key is in ``capabilities`` are offered, in catalog
    order, with the catalog's default direction for each. ``media_type``
    relabels ``end_date`` the way the library does (Last Listened, Last
    Read …); ``number_label``/``release_label`` let a surface name its
    number and date in its own words (Issue Number, Published …).
    """
    from django.utils.translation import gettext_lazy

    from users.models import (
        ListDetailSortChoices,
        MediaSortChoices,
        relabel_end_date_sort_choice,
    )

    labels = {
        "title": MediaSortChoices.TITLE.label,
        "release_date": release_label or MediaSortChoices.RELEASE_DATE.label,
        "runtime": MediaSortChoices.RUNTIME.label,
        "score": MediaSortChoices.SCORE.label,
        "audience_rating": MediaSortChoices.AUDIENCE_RATING.label,
        "critic_rating": MediaSortChoices.CRITIC_RATING.label,
        "popularity": MediaSortChoices.POPULARITY.label,
        "status": ListDetailSortChoices.STATUS.label,
        "plays": MediaSortChoices.PLAYS.label,
        "time_watched": MediaSortChoices.TIME_WATCHED.label,
        "date_added": MediaSortChoices.DATE_ADDED.label,
        "start_date": MediaSortChoices.START_DATE.label,
        "end_date": MediaSortChoices.END_DATE.label,
        "time_left": MediaSortChoices.TIME_LEFT.label,
        "number": number_label or gettext_lazy("Episode Number"),
    }
    end_date_label = None
    if media_type is not None:
        relabeled = relabel_end_date_sort_choice(
            media_type, [(MediaSortChoices.END_DATE.value, labels["end_date"])],
        )
        end_date_label = relabeled[0][1]
    options = []
    for definition in CHILD_SORTS:
        if definition.key not in capabilities:
            continue
        label = end_date_label if definition.key == "end_date" and end_date_label else labels[definition.key]
        options.append({
            "value": definition.key,
            "label": str(label),
            "direction": definition.default_direction,
        })
    return options


def _child_number(row):
    for name in ("episode_number", "issue_number", "track_number", "number"):
        value = row.get(name)
        if value is not None and value != "":
            try:
                return int(value)
            except (TypeError, ValueError):
                return None
    return None


def _child_title_key(row):
    from app.title_sort import title_sort_key

    title = row.get("title") or row.get("name") or ""
    key = title_sort_key(str(title))
    return key or None


def _child_release_key(row):
    from datetime import date, datetime

    for name in ("air_date", "release_date", "published", "cover_date", "date"):
        value = row.get(name)
        if value is None or value == "":
            continue
        if isinstance(value, (datetime, date)):
            return value.isoformat()
        return str(value)
    return None


def _child_runtime_key(row):
    for name in ("runtime", "duration", "duration_seconds"):
        value = row.get(name)
        if value is None or value == "":
            continue
        if isinstance(value, (int, float)):
            return float(value)
        text = str(value).strip()
        try:
            return float(text)
        except ValueError:
            pass
        parts = text.split(":")
        if len(parts) in (2, 3) and all(part.isdigit() for part in parts):
            seconds = 0
            for part in parts:
                seconds = seconds * 60 + int(part)
            return float(seconds)
        return None
    return None


def _child_raw_value(row, key):
    """Return a dict row's value for ``key``, or ``None`` when unknown."""
    if key == "number":
        return _child_number(row)
    if key == "title":
        return _child_title_key(row)
    if key == "release_date":
        return _child_release_key(row)
    if key == "runtime":
        return _child_runtime_key(row)
    if key == "score":
        value = row.get("score", row.get("unwatched_score"))
        return float(value) if value is not None else None
    if key == "status":
        return row.get("status") or None
    if key == "plays":
        value = row.get("lifetime_watches", row.get("watch_count", row.get("plays")))
        return float(value) if value is not None else None
    if key == "date_added":
        return _child_release_key({"release_date": row.get("date_added") or row.get("added")})
    if key in ("start_date", "end_date"):
        fields = ("start_date",) if key == "start_date" else ("end_date", "last_watched_at", "last_watched")
        for field in fields:
            if row.get(field):
                return _child_release_key({"release_date": row.get(field)})
        return None
    return None


def sort_child_dicts(rows, sort_key, direction):
    """Return provider episode/issue dicts ordered by a resolved child sort.

    ``sort_key``/``direction`` must already be resolved by
    ``resolve_child_sort`` (or ``None`` to keep the rows' canonical
    order). Unknown values sort last in either direction; ties break on
    the number, then the normalized title, then the original position,
    so paging a sorted list never repeats or drops a row.
    """
    from functools import cmp_to_key

    if not sort_key or not rows:
        return list(rows or [])
    descending = direction == "desc"
    indexed = list(enumerate(rows))

    def compare(left, right):
        left_index, left_row = left
        right_index, right_row = right
        for key in (sort_key, "number", "title", "release_date"):
            left_value = _child_raw_value(left_row, key)
            right_value = _child_raw_value(right_row, key)
            if left_value is None and right_value is None:
                continue
            if left_value is None:
                return 1
            if right_value is None:
                return -1
            if left_value != right_value:
                result = -1 if left_value < right_value else 1
                return -result if descending else result
        return (left_index > right_index) - (left_index < right_index)

    return [row for _, row in sorted(indexed, key=cmp_to_key(compare))]
