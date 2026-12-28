import re
from collections import defaultdict
from datetime import UTC, datetime

from django.conf import settings
from django.db import models
from django.db.models import (
    Case,
    Exists,
    IntegerField,
    Min,
    OuterRef,
    Q,
    UniqueConstraint,
    Value,
    When,
)
from django.utils import timezone

from app import config
from app.models import (
    TV,
    Anime,
    FloppyIdentityDecision,
    Item,
    MediaTypes,
    Season,
    Sources,
    Status,
)
from app.services.floppy_identity import identity_group_expression
from integrations.anime_mapping import resolve_provider_series_id

# Statuses that represent inactive tracking
# will be ignored when creating events
INACTIVE_TRACKING_STATUSES = [
    Status.PAUSED.value,
    Status.DROPPED.value,
]


_SEASON_PART_SUFFIX_RE = re.compile(r"(?i)\b(season|part|cour)\b.*$")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


def _normalize_anime_title(title: str) -> str:
    """Strip season/part suffixes and punctuation for an exact-match fallback."""
    stripped = _SEASON_PART_SUFFIX_RE.sub("", title)
    return _NON_ALNUM_RE.sub("", stripped.lower())


class ReleaseTypes(models.TextChoices):
    """Extra release dates a movie can have next to its main (theatrical) date.

    The main release is stored with a blank release type.
    """

    DIGITAL = "digital", "Digital"
    PHYSICAL = "physical", "Physical"


# Any release date before this year is a placeholder, not a real release.
MIN_VALID_RELEASE_DATETIME = datetime(1900, 1, 1, tzinfo=UTC)
# A release known to be coming, without a date, is stored in the year 9999.
UNKNOWN_DATE_FROM = datetime(9999, 1, 1, tzinfo=UTC)


class SentinelDatetime:
    """Sentinel time for event without a specific time."""

    YEAR = 9999
    MONTH = 12
    DAY = 31
    HOUR = 11
    MINUTE = 59
    SECOND = 59
    MICROSECOND = 999999


def _unknown_time_q(field_name):
    """Match a datetime carrying the date-only sentinel time.

    DateTimeField extracts its parts in the active timezone, so the sentinel's
    11:59:59 UTC hour is not stable: it becomes 12:59 or 13:59 in Europe.
    Minute and second survive a timezone shift, and provider air times sit on
    minute boundaries, so matching :59:59 identifies the sentinel portably.
    """
    return Q(
        **{
            f"{field_name}__minute": SentinelDatetime.MINUTE,
            f"{field_name}__second": SentinelDatetime.SECOND,
        },
    )


def released_q(field_name, now=None):
    """Return a Q matching datetimes whose release moment has passed.

    A provider that knows only the release date stores the sentinel time. That
    value is an all-day date, not an instant: it counts as released once the
    date has ended in the active timezone. Comparing it directly with ``now``
    made an episode released at the sentinel's midday time on its listed date,
    which is the day before it airs for users east of UTC (#1588).

    The lower bound keeps year-1 unknown-date sentinels out of the query before
    its timezone-aware lookups run. SQLite's datetime extract/cast functions
    underflow datetime.MINYEAR when converting year 1 into a zone west of UTC,
    which surfaced as ``DataError: string or blob too big`` (#1717).
    """
    now = now or timezone.now()
    return (
        Q(**{f"{field_name}__gte": MIN_VALID_RELEASE_DATETIME})
        & Q(**{f"{field_name}__lte": now})
        & ~(
            _unknown_time_q(field_name)
            & Q(**{f"{field_name}__date__gte": timezone.localdate(now)})
        )
    )


def upcoming_events(now=None):
    """Return events with a known date that has not passed yet."""
    # Digital and physical dates are per region, so only the main release counts.
    return Event.objects.filter(
        ~released_q("datetime", now),
        datetime__gte=MIN_VALID_RELEASE_DATETIME,
        datetime__lt=UNKNOWN_DATE_FROM,
        release_type="",
    )


def is_released_datetime(value, now=None):
    """Return whether a stored release datetime has passed."""
    if value is None:
        return False
    now = now or timezone.now()
    if (
        value.minute == SentinelDatetime.MINUTE
        and value.second == SentinelDatetime.SECOND
    ):
        return timezone.localtime(value).date() < timezone.localdate(now)
    return value <= now


def series_address(item):
    """Distinguish shows sharing a native ID by source and library bucket."""
    return item.source, item.media_id, item.library_media_type == MediaTypes.ANIME.value


def _active_series_query(items, prefix):
    scopes = defaultdict(set)
    for item in items:
        source, media_id, anime = series_address(item)
        scopes[source, anime].add(media_id)
    result = Q(pk__in=[])
    for (source, anime), native in scopes.items():
        bucket = Q(**{f"{prefix}library_media_type": MediaTypes.ANIME.value})
        result |= Q(**{f"{prefix}source": source, f"{prefix}media_id__in": native}) & (
            bucket if anime else ~bucket
        )
    return result


def _distinct_edition(viewer, anchor):
    return Exists(
        FloppyIdentityDecision.objects.filter(
            Q(owner__isnull=True) | Q(owner=viewer),
            Q(left_id=OuterRef(anchor)) | Q(right_id=OuterRef(anchor)),
            family="edition",
            linked=True,
            current=True,
        )
    )


class EventManager(models.Manager):
    """Custom manager for the Event model."""

    def get_user_events(self, user, first_day, last_day):
        """Get all upcoming media events of the specified user."""
        start_datetime = timezone.make_aware(
            datetime.combine(first_day, datetime.min.time()),
        )
        end_datetime = timezone.make_aware(
            datetime.combine(last_day, datetime.max.time()),
        )

        enabled_types = user.get_enabled_media_types()
        non_tv_types = [
            media_type
            for media_type in enabled_types
            if media_type not in [MediaTypes.TV.value, MediaTypes.SEASON.value]
        ]

        # Build base query for non-TV media types
        user_query = Q(pk__in=[])
        active_status_query = Q()

        for media_type in non_tv_types:
            user_query |= Q(**{f"item__{media_type}__user": user})
            active_status_query &= ~Q(
                **{f"item__{media_type}__status__in": INACTIVE_TRACKING_STATUSES},
            )

        tv_enabled = (
            MediaTypes.TV.value in enabled_types
            or MediaTypes.SEASON.value in enabled_types
        )
        active_tv_items = self._active_tv_items(user) if tv_enabled else []
        tv_query = self._build_tv_query(user, enabled_types, active_tv_items)
        combined_query = (user_query & active_status_query) | tv_query

        # Digital and physical dates are per country: only the user's own count.
        queryset = self.filter(
            Q(release_type="") | Q(region=user.watch_provider_region),
            combined_query,
            datetime__gte=start_datetime,
            datetime__lte=end_datetime,
        ).select_related("item", "item__floppy_identity")

        hidden_anime = self.hidden_anime_item_ids(user, enabled_types)
        if hidden_anime:
            queryset = queryset.exclude(item_id__in=hidden_anime)
        hidden_events = self.hidden_duplicate_release_ids(
            user, queryset, active_tv_items
        )
        if hidden_events:
            queryset = queryset.exclude(pk__in=hidden_events)
        return self.sort_with_sentinel_last(queryset)

    def _active_tv_items(self, user):
        return list(
            Item.objects.filter(
                id__in=TV.objects.filter(user=user)
                .exclude(status__in=INACTIVE_TRACKING_STATUSES)
                .values("item_id"),
                media_type=MediaTypes.TV.value,
            )
            .annotate(
                release_group=Case(
                    When(
                        Q(floppy_identity__has_relationships=True)
                        & ~_distinct_edition(user, "floppy_identity__pk"),
                        then=identity_group_expression(user),
                    ),
                    default=None,
                    output_field=models.CharField(),
                )
            )
            .only("id", "media_id", "source", "library_media_type")
        )

    def hidden_duplicate_release_ids(self, user, eligible_events, active_tv_items=None):
        """Hide an equivalent available release only inside the authorized result set."""
        shows = (
            self._active_tv_items(user) if active_tv_items is None else active_tv_items
        )
        parents = {
            series_address(item): item.release_group
            for item in shows
            if item.release_group
        }
        if len(parents) == len(set(parents.values())):
            return set()
        events = list(
            eligible_events.filter(
                item__media_type="season",
                item__floppy_identity__has_relationships=True,
                item__episode_order_id__isnull=True,
            )
            .exclude(_distinct_edition(user, "item__floppy_identity__pk"))
            .annotate(
                season_group=identity_group_expression(user, item_field="item_id")
            )
            .values_list(
                "pk",
                "item__source",
                "item__media_id",
                "item__library_media_type",
                "item__season_number",
                "season_group",
                "content_number",
                "datetime",
                "release_type",
                "region",
            )
        )
        episodes = defaultdict(set)
        numbered = {event[6] for event in events if event[6] is not None}
        if numbered:
            members = (
                Item.objects.filter(
                    media_type="episode",
                    media_id__in={row[2] for row in events},
                    season_number__in={row[4] for row in events},
                    episode_number__in=numbered,
                    floppy_identity__has_relationships=True,
                    episode_order_id__isnull=True,
                )
                .exclude(_distinct_edition(user, "floppy_identity__pk"))
                .annotate(episode_group=identity_group_expression(user))
                .values_list(
                    "source",
                    "media_id",
                    "library_media_type",
                    "season_number",
                    "episode_number",
                    "episode_group",
                )
            )
            for source, native, bucket, season, number, group in members:
                episodes[source, native, bucket == "anime", season, number].add(group)
        matches = defaultdict(list)
        for (
            pk,
            source,
            native,
            bucket,
            season,
            season_group,
            number,
            release,
            kind,
            region,
        ) in events:
            series = (source, native, bucket == "anime")
            if series not in parents:
                continue
            episode_group = None
            if number is not None:
                candidates = episodes[(*series, season, number)]
                if len(candidates) != 1:
                    continue
                episode_group = next(iter(candidates))
            key = (parents[series], season_group, episode_group, release, kind, region)
            matches[key].append((source, pk))
        preferred = user.tv_metadata_source_default
        return {
            pk
            for values in matches.values()
            if any(source == preferred for source, _ in values)
            for source, pk in values
            if source != preferred
        }

    def hidden_anime_item_ids(self, user, enabled_types):
        """Return Anime `Item` ids to hide because a tracked TV counterpart exists.

        A user can track the same real show both in the Anime bucket (MAL)
        and the TV bucket (TMDB/TVDB) - each gets its own independent `Item`
        and `Event`s, so without this the calendar and release notifications
        fire twice for the same episode (#968). Uses the pinned Kometa
        Anime-IDs mapping (`integrations.anime_mapping`) to resolve a MAL id
        to its verified TMDB/TVDB series id. Newly announced anime aren't in
        that static snapshot yet (#1000), so as a guarded fallback - only
        when the verified lookup misses, and only against the user's own
        actively-tracked shows, never the global DB - an anime item whose
        normalized title exactly matches a tracked TV show's is also hidden.
        The TV bucket is always kept since it carries season/episode
        structure; the Anime bucket duplicate is hidden.
        """
        if MediaTypes.ANIME.value not in enabled_types:
            return set()
        if not (
            MediaTypes.TV.value in enabled_types
            or MediaTypes.SEASON.value in enabled_types
        ):
            return set()

        active_anime_items = list(
            Item.objects.filter(
                media_type=MediaTypes.ANIME.value,
                source=Sources.MAL.value,
                # Select from the user's own rows; excluding through the reverse
                # relation would also match other accounts' paused trackers.
                id__in=Anime.objects.filter(user=user)
                .exclude(status__in=INACTIVE_TRACKING_STATUSES)
                .values("item_id"),
            )
            .annotate(
                catalog_group=identity_group_expression(user),
                touched=models.F("floppy_identity__has_relationships"),
            )
            .only("id", "media_id", "title"),
        )
        if not active_anime_items:
            return set()

        active_tv_rows = list(
            TV.objects.filter(
                user=user,
                item__media_type=MediaTypes.TV.value,
            )
            .exclude(status__in=INACTIVE_TRACKING_STATUSES)
            .annotate(
                catalog_group=identity_group_expression(user, item_field="item_id")
            )
            .values_list(
                "item__source",
                "item__media_id",
                "item__title",
                "catalog_group",
                "item__floppy_identity__has_relationships",
            ),
        )
        if not active_tv_rows:
            return set()
        by_catalog, by_title = defaultdict(set), defaultdict(set)
        for source, native, title, group, _touched in active_tv_rows:
            by_catalog[source, native].add(group)
            if slug := _normalize_anime_title(title):
                by_title[slug].add(group)
        anime_groups = {
            item.catalog_group for item in active_anime_items if item.touched
        }
        tv_groups = {group for _, _, _, group, touched in active_tv_rows if touched}
        separated = defaultdict(set)
        if anime_groups and tv_groups:
            groups = {key.removeprefix("floppy:") for key in anime_groups | tv_groups}
            negatives = (
                FloppyIdentityDecision.objects.filter(
                    Q(owner=user) | Q(owner__isnull=True),
                    Q(left_id__in=groups)
                    | Q(left__shared_group_id__in=groups)
                    | Q(
                        left__personal_memberships__owner=user,
                        left__personal_memberships__group_id__in=groups,
                    ),
                    current=True,
                    family="title",
                    linked=False,
                )
                .annotate(
                    first=identity_group_expression(
                        user, item_field="left__item_id", identity_field="left_id"
                    ),
                    second=identity_group_expression(
                        user, item_field="right__item_id", identity_field="right_id"
                    ),
                )
                .values_list("first", "second")
            )
            for left, right in negatives:
                separated[left].add(right)
                separated[right].add(left)
        hidden_ids = set()
        for anime_item in active_anime_items:
            candidates = set(by_title[_normalize_anime_title(anime_item.title)])
            for source in (Sources.TMDB.value, Sources.TVDB.value):
                native = resolve_provider_series_id(
                    anime_item.media_id, source, allow_download=False
                )
                if native:
                    candidates.update(by_catalog[source, native])
            if (
                anime_item.catalog_group in tv_groups
                or candidates - separated[anime_item.catalog_group]
            ):
                hidden_ids.add(anime_item.pk)
        return hidden_ids

    def _build_tv_query(self, user, enabled_types, active_tv_items=None):
        """Build query for TV shows based on TV status and season statuses."""
        if not (
            MediaTypes.TV.value in enabled_types
            or MediaTypes.SEASON.value in enabled_types
        ):
            return Q()

        shows = (
            self._active_tv_items(user) if active_tv_items is None else active_tv_items
        )
        season_query = Q(
            item__media_type=MediaTypes.SEASON.value
        ) & _active_series_query(shows, "item__")
        if not shows:
            return season_query
        blocked = self._dropped_season_item_ids(user, shows)
        return season_query & ~Q(item_id__in=blocked) if blocked else season_query

    def _dropped_season_item_ids(self, user, shows):
        thresholds = {}
        for source, native, bucket, order, first in (
            Season.objects.filter(
                _active_series_query(shows, "item__"),
                user=user,
                status__in=INACTIVE_TRACKING_STATUSES,
                item__season_number__isnull=False,
            )
            .values(
                "item__source",
                "item__media_id",
                "item__library_media_type",
                "item__episode_order_id",
            )
            .annotate(first=Min("item__season_number"))
            .values_list(
                "item__source",
                "item__media_id",
                "item__library_media_type",
                "item__episode_order_id",
                "first",
            )
        ):
            key = (source, native, bucket == "anime", order)
            thresholds[key] = min(first, thresholds.get(key, first))
        if not thresholds:
            return []
        return [
            pk
            for pk, source, native, bucket, order, number in Item.objects.filter(
                media_type="season",
                media_id__in={key[1] for key in thresholds},
                season_number__isnull=False,
            ).values_list(
                "pk",
                "source",
                "media_id",
                "library_media_type",
                "episode_order_id",
                "season_number",
            )
            if (first := thresholds.get((source, native, bucket == "anime", order)))
            is not None
            and number >= first
        ]

    def sort_with_sentinel_last(self, queryset):
        """Sort events with sentinel time last."""
        today = timezone.now().date()
        sentinel_dt = timezone.localtime(
            datetime(
                today.year,
                today.month,
                today.day,
                SentinelDatetime.HOUR,
                SentinelDatetime.MINUTE,
                SentinelDatetime.SECOND,
                SentinelDatetime.MICROSECOND,
                tzinfo=UTC,
            ),
        )

        return queryset.annotate(
            is_sentinel=Case(
                When(
                    datetime__hour=sentinel_dt.hour,
                    datetime__minute=sentinel_dt.minute,
                    datetime__second=sentinel_dt.second,
                    then=Value(1),
                ),
                default=Value(0),
                output_field=IntegerField(),
            ),
        ).order_by("datetime__date", "is_sentinel", "datetime")


class Event(models.Model):
    """Calendar event model."""

    item = models.ForeignKey(Item, on_delete=models.CASCADE)
    content_number = models.IntegerField(null=True)
    datetime = models.DateTimeField()
    # Blank for the item's main release date. Digital and physical dates differ
    # per country, so those events also carry the region they apply to and only
    # show for users whose watch provider region matches.
    release_type = models.CharField(
        max_length=10,
        choices=ReleaseTypes,
        blank=True,
        default="",
    )
    region = models.CharField(max_length=5, blank=True, default="")
    notification_sent = models.BooleanField(default=False)
    # notification_sent is global, so it cannot say who was actually reached.
    # Users whose real-time alert failed are recorded here so the daily digest
    # can still list the event for them.
    alert_failed_users = models.ManyToManyField(
        settings.AUTH_USER_MODEL,
        blank=True,
        related_name="+",
    )
    objects = EventManager()

    class Meta:
        """Meta class for Event model."""

        ordering = ["-datetime"]
        # The calendar filters one month out of every event ever stored.
        # Without this index SQLite scans the whole table (SCAN events_event).
        indexes = [
            models.Index(fields=["datetime"], name="events_event_datetime_idx"),
        ]
        constraints = [
            UniqueConstraint(
                fields=["item", "content_number"],
                name="unique_item_content_number",
            ),
            UniqueConstraint(
                fields=["item", "release_type", "region"],
                condition=Q(content_number__isnull=True),
                name="unique_item_release_null_content_number",
            ),
        ]

    def __str__(self):
        """Return event title."""
        if self.release_type:
            return f"{self.item} ({self.get_release_type_display()} release)"

        if self.content_number is not None and self.item.media_type == MediaTypes.SEASON.value and self.item.season_number is not None:
            return f"{self.item.title} {self.season_episode_label}"

        if self.content_number:
            return (
                f"{self.item.__str__()} "
                f"{config.get_unit(self.item.media_type, short=True)}"
                f"{self.content_number}"
            )

        return self.item.__str__()

    @property
    def readable_content_number(self):
        """Return the episode number in a readable format."""
        if self.content_number is None:
            return ""

        return (
            f"{config.get_unit(self.item.media_type, short=True)}{self.content_number}"
        )

    @property
    def season_episode_label(self):
        """Return "S02E05" for a season's episode, else the plain episode number."""
        item = self.item
        if (
            item.media_type == "season"
            and item.season_number is not None
            and self.content_number is not None
        ):
            return f"S{item.season_number:02d}E{self.content_number:02d}"
        return self.readable_content_number

    @property
    def is_sentinel_time(self):
        """Check if the event time is sentinel time."""
        return (
            self.datetime.hour == SentinelDatetime.HOUR
            and self.datetime.minute == SentinelDatetime.MINUTE
            and self.datetime.second == SentinelDatetime.SECOND
            and self.datetime.microsecond == SentinelDatetime.MICROSECOND
        )

    @property
    def is_max_datetime(self):
        """Check if the event datetime is sentinel datetime."""
        max_hour = 23
        return (
            self.datetime.year == SentinelDatetime.YEAR
            and self.datetime.month == SentinelDatetime.MONTH
            and self.datetime.day == SentinelDatetime.DAY
            and self.datetime.hour == max_hour
            and self.datetime.minute == SentinelDatetime.MINUTE
            and self.datetime.second == SentinelDatetime.SECOND
        )
