"""Import podcast playback history from GPodder-compatible sync servers."""

from __future__ import annotations

import hashlib
import logging
from collections import defaultdict
from datetime import UTC, timedelta

from billiard.exceptions import SoftTimeLimitExceeded
from django.conf import settings
from django.db.models import F
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.utils.text import slugify

import events
from app.models import (
    Item,
    MediaTypes,
    Podcast,
    PodcastEpisode,
    PodcastPlay,
    PodcastShow,
    PodcastShowTracker,
    Sources,
    Status,
)
from app.services import podcast_episode_copies, podcast_plays
from integrations import connection_health, gpodder_api, import_progress, podcast_rss
from integrations import models as integration_models
from integrations.imports.helpers import MediaImportError, decrypt_or_raise

logger = logging.getLogger(__name__)

ENTRY_SOURCE = "gpodder"

MIN_SIGNIFICANT_PROGRESS_SECONDS = 60
FULL_RESYNC_INTERVAL = timedelta(hours=24)
# A guid shorter than this ("42", "episode-7") can repeat across feeds, so it
# is not enough on its own to say two feed URLs are the same podcast.
MIN_DISTINCTIVE_GUID_LENGTH = 16


def show_key_for_feed(normalized_feed):
    """Return the stable podcast_uuid Floppy uses for a GPodder feed URL."""
    return f"gp_{hashlib.md5(normalized_feed.encode(), usedforsecurity=False).hexdigest()}"


UNKNOWN_SHOW_TITLE = "Unknown Podcast"


def legacy_url_title(normalized_feed):
    """Return the title older imports derived from a feed URL with no title."""
    return slugify(normalized_feed).replace("-", " ")[:255]


def legacy_url_slug(normalized_feed):
    """Return the slug older imports derived from a feed URL with no title."""
    return slugify(normalized_feed)[:255]


def importer(identifier, user, mode):
    """Import podcast history from a GPodder-compatible server."""
    gpodder_importer = GPodderImporter(user, mode)
    return gpodder_importer.import_data()


class GPodderImporter:
    """Importer for GPodder-compatible podcast history."""

    def __init__(self, user, mode):
        """Store the extra keyword arguments this form needs."""
        self.user = user
        self.mode = mode
        self.warnings = []
        self.created_item_ids = []
        try:
            self.account = user.gpodder_account
        except integration_models.GPodderAccount.DoesNotExist as exc:
            msg = "GPodder account not connected."
            raise MediaImportError(msg) from exc

        try:
            self.credentials = gpodder_api.GPodderCredentials(
                server_url=decrypt_or_raise(self.account.server_url),
                username=decrypt_or_raise(self.account.username),
                password=decrypt_or_raise(self.account.password),
            )
        except MediaImportError as error:
            connection_health.record_failure(self.account, str(error), auth=True)
            raise
        self._seen_fingerprints = set()
        self._episode_cache = {}
        self._show_cache = {}
        # Episodes a loaded feed lists today. They are never stand-alone copies.
        self._feed_episode_ids = set()

    def import_data(self):
        """Run the end-to-end GPodder import."""
        try:
            gpodder_api.verify_login(self.credentials)
            self.account.connection_broken = False
            self.account.last_error_message = ""
            self.account.save(
                update_fields=["connection_broken", "last_error_message", "updated_at"]
            )
        except gpodder_api.GPodderAuthError as exc:
            connection_health.record_failure(self.account, str(exc), auth=True)
            raise MediaImportError(str(exc)) from exc
        except gpodder_api.GPodderClientError as exc:
            self.account.last_error_message = str(exc)[:500]
            self.account.save(update_fields=["last_error_message", "updated_at"])
            raise MediaImportError(str(exc)) from exc

        try:
            gpodder_api.register_device(self.credentials, self.account.device_id)
        except gpodder_api.GPodderError as exc:
            logger.info(
                "Skipping GPodder device registration for user %s: %s",
                self.user.username,
                exc,
            )

        is_full_resync = (
            self.account.last_full_resync_at is None
            or timezone.now() - self.account.last_full_resync_at
            >= FULL_RESYNC_INTERVAL
        )
        actions, next_cursor = gpodder_api.fetch_episode_actions(
            self.credentials,
            since=None if is_full_resync else self.account.episode_actions_since,
            device=self.account.device_filter,
        )
        # Subscriptions mean one RSS download per feed. An incremental poll with
        # no listening activity has nothing to match against them, so skip it;
        # the daily full resync still refreshes the catalog.
        if is_full_resync or any(
            action.get("action") == "play" and self._has_listening_activity(action)
            for action in actions
        ):
            subscriptions = self._load_subscriptions()
        else:
            subscriptions = {}

        imported_counts = defaultdict(int)
        sorted_actions = sorted(
            actions,
            key=lambda action: self._parse_action_timestamp(action) or timezone.now(),
        )
        total = len(sorted_actions)
        self._link_feed_aliases(sorted_actions, subscriptions)
        for i, action in enumerate(sorted_actions, start=1):
            import_progress.report(i, total, "GPodder")
            if action.get("action") != "play":
                continue
            if not self._has_listening_activity(action):
                continue
            if self._is_duplicate_action(action):
                continue
            processed = self._process_action(action, subscriptions)
            if processed:
                imported_counts[MediaTypes.PODCAST.value] += 1

        self.account.episode_actions_since = next_cursor
        self.account.last_sync_at = timezone.now()
        self.account.connection_broken = False
        self.account.last_error_message = ""
        if is_full_resync:
            self.account.last_full_resync_at = self.account.last_sync_at
        self.account.save(
            update_fields=[
                "episode_actions_since",
                "last_sync_at",
                "last_full_resync_at",
                "connection_broken",
                "last_error_message",
                "updated_at",
            ],
        )

        # Each play is saved through the ORM, so its post_save signal marks the
        # touched history and statistics days, and import_media skips its
        # library-wide catch-up for this importer (#1158). New episode items
        # still need calendar events; imports suppress the per-item trigger.
        if self.created_item_ids:
            events.tasks.reload_calendar.apply_async(
                kwargs={"item_ids": self.created_item_ids},
                countdown=3,
            )
        return dict(imported_counts), self.warnings

    def _load_subscriptions(self):
        """Return subscription metadata keyed by normalized feed URL."""
        subscriptions = {}
        feed_urls = gpodder_api.fetch_subscriptions(
            self.credentials, self.account.device_id
        )
        for raw_feed_url in feed_urls:
            normalized_feed = gpodder_api.normalize_external_url(raw_feed_url)
            if not normalized_feed:
                continue

            show = PodcastShow.objects.filter(rss_feed_url=raw_feed_url).first()
            if show is None:
                show = PodcastShow.objects.filter(rss_feed_url=normalized_feed).first()

            rss_metadata = {}
            rss_episodes = []
            try:
                rss_metadata, rss_episodes = podcast_rss.fetch_feed_from_rss(
                    raw_feed_url
                )
            except SoftTimeLimitExceeded:
                # Stop loading feeds; the already-loaded ones are still used
                # for matching below, and the re-run fetches the rest.
                logger.warning(
                    "GPodder import for %s hit the time limit while loading "
                    "subscription %s",
                    self.user.username,
                    raw_feed_url,
                )
                self.warnings.append(
                    "Import stopped partway through because it was taking too "
                    "long. Run the import again to pick up the remaining "
                    "episodes.",
                )
                break
            except Exception as exc:
                self.warnings.append(
                    f"Failed to refresh RSS feed {raw_feed_url}: {exc}"
                )

            show = self._ensure_show(
                raw_feed_url, normalized_feed, rss_metadata, show=show
            )
            episode_map = {}
            guid_map = {}
            for rss_episode in rss_episodes:
                episode = self._ensure_episode(show, rss_episode)
                self._feed_episode_ids.add(episode.pk)
                if rss_episode.get("guid"):
                    guid_map[rss_episode["guid"]] = episode
                for candidate in self._episode_candidates(rss_episode):
                    episode_map[candidate] = episode

            subscriptions[normalized_feed] = {
                "feed_url": raw_feed_url,
                "show": show,
                "episode_map": episode_map,
                "guid_map": guid_map,
                "subscribed": True,
            }
        return subscriptions

    def _link_feed_aliases(self, actions, subscriptions):
        """File actions sent under another URL of a subscribed feed with it.

        Done before any action is applied, so one recognisable episode places
        every listen sent under that URL, whatever order they arrive in.
        """
        subscribed = {
            subscription["show"].pk: subscription
            for subscription in subscriptions.values()
        }
        for action in actions:
            feed = gpodder_api.normalize_external_url(action.get("podcast"))
            if not feed or feed in subscriptions or action.get("action") != "play":
                continue
            mapped = gpodder_api.subscription_candidates(action["podcast"], action)
            owners = [
                subscriptions[candidate]
                for candidate in mapped
                if candidate in subscriptions
            ] or self._feeds_holding_episode(subscribed, action)
            if len({owner["show"].pk for owner in owners}) == 1:
                subscriptions[feed] = owners[0]

    def _feeds_holding_episode(self, subscribed, action):
        """Return the subscribed feeds that surely hold the action's episode."""
        guid = self._action_guid(action)
        if len(guid) < MIN_DISTINCTIVE_GUID_LENGTH:
            guid = ""
        stored = set()
        if guid:
            # One query for every show at once: this runs per unmatched action.
            stored = set(
                PodcastEpisode.objects.filter(
                    episode_uuid=guid, show_id__in=subscribed
                ).values_list("show_id", flat=True)
            )
        urls = gpodder_api.action_candidates(action)
        return [
            subscription
            for show_id, subscription in subscribed.items()
            if show_id in stored
            or guid in subscription["guid_map"]
            or any(url in subscription["episode_map"] for url in urls)
        ]

    def _action_guid(self, action):
        return str(action.get("guid") or "").strip()[:500]

    def _episode_by_guid(self, subscription, guid):
        """Return the show's episode with this guid, in the feed or stored."""
        if not guid:
            return None
        return (
            subscription["guid_map"].get(guid)
            or PodcastEpisode.objects.filter(
                show=subscription["show"], episode_uuid=guid
            ).first()
        )

    def _match_episode(self, subscription, action):
        """Return the known episode an action is about, or None.

        The guid comes first: hosts rotate enclosure URLs, guids stay put.
        """
        guid = self._action_guid(action)
        episode = self._episode_by_guid(subscription, guid)
        if episode is not None:
            self._merge_copies(episode, action)
            return episode
        for candidate in gpodder_api.action_candidates(action):
            episode = subscription["episode_map"].get(candidate)
            if episode is not None:
                return episode
        return None

    def _merge_copies(self, episode, action):
        """Fold the stand-alone episodes older imports made for these URLs.

        Without this the daily full resync would file the old listens under the
        real episode while the copy still held them, counting each twice.
        """
        urls = [url for url in (action.get("episode"), action.get("url")) if url]
        if not urls:
            return
        copies = (
            PodcastEpisode.objects.filter(
                episode_uuid__in=urls,
                audio_url=F("episode_uuid"),
                show__source=Sources.GPODDER.value,
            )
            .exclude(pk__in={episode.pk, *self._feed_episode_ids})
            .select_related("show")
        )
        for copy in copies:
            copy_show = copy.show
            podcast_episode_copies.merge_episode_copy(copy, episode)
            if copy_show.pk != episode.show_id:
                podcast_episode_copies.drop_empty_show(
                    copy_show, into=episode.show, title=UNKNOWN_SHOW_TITLE
                )

    def _ensure_show(self, raw_feed_url, normalized_feed, rss_metadata, *, show=None):
        """Create or update a podcast show for a feed URL."""
        show = show or PodcastShow.objects.filter(rss_feed_url=raw_feed_url).first()
        if show is None:
            show = PodcastShow.objects.filter(rss_feed_url=normalized_feed).first()
        if show is None:
            show = PodcastShow.objects.filter(
                podcast_uuid=self._show_key(normalized_feed)
            ).first()

        # Never derive a title or slug from the feed URL: shows are a shared
        # catalog and a private feed URL carries its subscriber's token.
        title = (rss_metadata.get("title") or "")[:255]
        defaults = {
            "source": Sources.GPODDER.value,
            "title": title,
            "slug": slugify(title)[:255],
            "author": rss_metadata.get("author", "")[:255],
            "description": rss_metadata.get("description", ""),
            "language": rss_metadata.get("language", "")[:10],
            "rss_feed_url": raw_feed_url,
            "image": rss_metadata.get("image", ""),
            "website_url": rss_metadata.get("website_url", ""),
        }

        if show is None:
            if not title:
                defaults["title"] = UNKNOWN_SHOW_TITLE
                defaults["slug"] = slugify(UNKNOWN_SHOW_TITLE)
            show = PodcastShow.objects.create(
                podcast_uuid=self._show_key(normalized_feed),
                **defaults,
            )
        else:
            update_fields = []
            # Repair a title or slug an older import derived from this URL.
            if not title and show.title == legacy_url_title(normalized_feed):
                show.title = UNKNOWN_SHOW_TITLE
                update_fields.append("title")
            if not title and show.slug == legacy_url_slug(normalized_feed):
                show.slug = slugify(show.title)[:255]
                update_fields.append("slug")
            for field, value in defaults.items():
                if value and getattr(show, field) != value:
                    setattr(show, field, value)
                    update_fields.append(field)
            if show.source != Sources.GPODDER.value:
                show.source = Sources.GPODDER.value
                update_fields.append("source")
            if update_fields:
                show.save(update_fields=update_fields)
        self._show_cache[normalized_feed] = show
        return show

    def _ensure_episode(
        self,
        show,
        rss_episode,
        *,
        fallback_audio_url="",
        fallback_guid="",
        fallback_duration=None,
        fallback_time=None,
    ):
        """Create or update a podcast episode using RSS data or action fallbacks."""
        audio_url = rss_episode.get("audio_url") or fallback_audio_url
        guid = (
            rss_episode.get("guid")
            or fallback_guid
            or audio_url
            or hashlib.md5(
                show.podcast_uuid.encode(), usedforsecurity=False
            ).hexdigest()
        )

        episode = PodcastEpisode.objects.filter(show=show, episode_uuid=guid).first()
        if episode is None and audio_url:
            episode = PodcastEpisode.objects.filter(
                show=show, audio_url=audio_url
            ).first()

        if episode is None:
            title = rss_episode.get("title") or "Unknown Episode"
            published = rss_episode.get("published") or fallback_time
            duration = rss_episode.get("duration") or fallback_duration
            episode = PodcastEpisode.objects.create(
                show=show,
                episode_uuid=guid,
                title=title[:500],
                slug=slugify(title)[:255],
                published=published,
                duration=duration,
                audio_url=audio_url,
                website_url=rss_episode.get("website_url", ""),
                episode_number=rss_episode.get("episode_number"),
                season_number=rss_episode.get("season_number"),
            )
        else:
            # Only the feed may rewrite a stored episode: an action carries no
            # title or release date, and must not undo ones already there.
            title = (rss_episode.get("title") or "")[:500]
            update_fields = []
            updates = {
                "title": title,
                "slug": slugify(title)[:255],
                "published": rss_episode.get("published"),
                "duration": rss_episode.get("duration")
                or (None if episode.duration else fallback_duration),
                "audio_url": rss_episode.get("audio_url"),
                "website_url": rss_episode.get("website_url", ""),
                "episode_number": rss_episode.get("episode_number"),
                "season_number": rss_episode.get("season_number"),
            }
            for field, value in updates.items():
                if (
                    value is not None
                    and value != ""
                    and getattr(episode, field) != value
                ):
                    setattr(episode, field, value)
                    update_fields.append(field)
            if update_fields:
                episode.save(update_fields=update_fields)
        return episode

    def _process_action(self, action, subscriptions):
        """Apply a single GPodder play action to Floppy history."""
        action_time = self._parse_action_timestamp(action)
        if action_time is None:
            return False

        normalized_feed = gpodder_api.normalize_external_url(action.get("podcast"))
        subscription = subscriptions.get(normalized_feed)
        if subscription is None:
            fallback_show = self._ensure_show(
                action.get("podcast") or normalized_feed,
                normalized_feed,
                {},
                show=self._show_cache.get(normalized_feed),
            )
            subscription = {
                "feed_url": action.get("podcast") or normalized_feed,
                "show": fallback_show,
                "episode_map": {},
                "guid_map": {},
                "subscribed": False,
            }
            subscriptions[normalized_feed] = subscription

        show = subscription["show"]
        total_seconds = self._coerce_int(action.get("total"))
        position_seconds = self._coerce_int(action.get("position"))
        if total_seconds <= 0:
            total_seconds = None

        episode = self._match_episode(subscription, action)
        if episode is None:
            episode = self._ensure_episode(
                show,
                {},
                fallback_guid=self._action_guid(action),
                fallback_audio_url=action.get("episode", ""),
                fallback_duration=total_seconds,
                fallback_time=action_time,
            )
            # A listen filed under another feed URL may already have a copy
            # under that URL's placeholder show: move it here, don't repeat it.
            if subscription["subscribed"]:
                self._merge_copies(episode, action)
            for candidate in gpodder_api.action_candidates(action):
                subscription["episode_map"][candidate] = episode

        item = self._ensure_item(show, episode, total_seconds)
        PodcastShowTracker.objects.get_or_create(
            user=self.user,
            show=show,
            defaults={"status": Status.IN_PROGRESS.value},
        )

        is_completed = self._is_completed(position_seconds, total_seconds)
        # Two apps report one listen a little apart, and a full resync replays
        # old ones: either way a play already stored near this time is it.
        if is_completed and self._has_play_near(item, action_time):
            return False
        latest_entries = list(
            Podcast.objects.filter(user=self.user, item=item)
            .select_related("episode", "show", "item")
            .order_by("-created_at")
        )
        latest_in_progress = next(
            (entry for entry in latest_entries if entry.end_date is None), None
        )
        latest_completed = next(
            (entry for entry in latest_entries if entry.end_date is not None), None
        )

        status_value = (
            Status.COMPLETED.value if is_completed else Status.IN_PROGRESS.value
        )
        provider_status = 3 if is_completed else 2
        progress_minutes = max(1, position_seconds // 60) if position_seconds > 0 else 0

        if latest_in_progress is not None:
            if (
                latest_in_progress.played_up_to_seconds == position_seconds
                and latest_in_progress.end_date
                == (action_time if is_completed else None)
            ):
                return False
            self._update_podcast_row(
                latest_in_progress,
                show=show,
                episode=episode,
                status=status_value,
                progress_minutes=progress_minutes,
                position_seconds=position_seconds,
                provider_status=provider_status,
                action_time=action_time if is_completed else None,
            )
            return True

        if (
            latest_completed is not None
            and not is_completed
            and latest_completed.end_date
            and action_time <= latest_completed.end_date
        ):
            return False

        Podcast.objects.create(
            entry_source=ENTRY_SOURCE,
            user=self.user,
            item=item,
            show=show,
            episode=episode,
            status=status_value,
            progress=progress_minutes,
            played_up_to_seconds=position_seconds or None,
            last_seen_status=provider_status,
            position_updated_at=timezone.now() if position_seconds else None,
            end_date=action_time if is_completed else None,
        )
        return True

    def _ensure_item(self, show, episode, total_seconds):
        """Return the trackable item for a podcast episode."""
        runtime_minutes = None
        if total_seconds:
            runtime_minutes = max(1, total_seconds // 60)
        elif episode.duration:
            runtime_minutes = max(1, episode.duration // 60)

        defaults = {
            "title": episode.title,
            "image": show.image or settings.IMG_NONE,
        }
        if runtime_minutes:
            defaults["runtime_minutes"] = runtime_minutes
        if episode.published:
            defaults["release_datetime"] = episode.published

        item, created = Item.objects.get_or_create(
            media_id=episode.episode_uuid,
            source=Sources.GPODDER.value,
            media_type=MediaTypes.PODCAST.value,
            defaults=defaults,
        )
        if created:
            self.created_item_ids.append(item.id)
        update_fields = []
        if item.title != episode.title:
            item.title = episode.title
            update_fields.append("title")
        if runtime_minutes and item.runtime_minutes != runtime_minutes:
            item.runtime_minutes = runtime_minutes
            update_fields.append("runtime_minutes")
        if episode.published and item.release_datetime != episode.published:
            item.release_datetime = episode.published
            update_fields.append("release_datetime")
        if show.image and item.image != show.image:
            item.image = show.image
            update_fields.append("image")
        if update_fields:
            item.save(update_fields=update_fields)
        return item

    def _update_podcast_row(
        self,
        podcast,
        *,
        show,
        episode,
        status,
        progress_minutes,
        position_seconds,
        provider_status,
        action_time,
    ):
        """Update an existing in-progress podcast row."""
        update_fields = []
        updates = {
            "show": show,
            "episode": episode,
            "status": status,
            "progress": progress_minutes,
            "played_up_to_seconds": position_seconds or None,
            "last_seen_status": provider_status,
        }
        if action_time is not None:
            updates["end_date"] = action_time

        for field, value in updates.items():
            if getattr(podcast, field) != value:
                setattr(podcast, field, value)
                update_fields.append(field)

        # Keeps ?updated_since= delta sync on the playback progress API honest;
        # progressed_at only monitors 'progress', not the seconds position.
        if "played_up_to_seconds" in update_fields:
            podcast.position_updated_at = timezone.now()
            update_fields.append("position_updated_at")

        if update_fields:
            podcast.save(update_fields=update_fields)

    def _episode_candidates(self, rss_episode):
        candidates = set()
        for key in ("audio_url", "guid"):
            candidate = gpodder_api.normalize_external_url(rss_episode.get(key))
            if candidate:
                candidates.add(candidate)
        return candidates

    def _show_key(self, normalized_feed):
        return show_key_for_feed(normalized_feed)

    def _parse_action_timestamp(self, action):
        timestamp = action.get("timestamp")
        if not timestamp:
            return None
        parsed = parse_datetime(timestamp)
        if parsed is None:
            return None
        if timezone.is_naive(parsed):
            # gpodder.net API timestamps are UTC and often sent without a
            # timezone offset; localize to UTC, not the server's local zone.
            parsed = timezone.make_aware(parsed, UTC)
        return parsed

    def _has_listening_activity(self, action):
        position = self._coerce_int(action.get("position"))
        total = self._coerce_int(action.get("total"))
        return position > 0 or self._is_completed(position, total)

    def _is_completed(self, position_seconds, total_seconds):
        if total_seconds is None or total_seconds <= 0 or position_seconds <= 0:
            return False
        significant_progress = (
            position_seconds > MIN_SIGNIFICANT_PROGRESS_SECONDS
            or position_seconds > total_seconds * 0.1
        )
        return significant_progress and position_seconds >= total_seconds - 5

    def _is_duplicate_action(self, action):
        timestamp = action.get("timestamp", "")
        fingerprint = "|".join(
            [
                str(self.user.id),
                gpodder_api.normalize_external_url(action.get("podcast")),
                gpodder_api.normalize_external_url(action.get("episode")),
                timestamp,
                str(self._coerce_int(action.get("position"))),
            ]
        )
        if fingerprint in self._seen_fingerprints:
            return True
        self._seen_fingerprints.add(fingerprint)
        return False

    def _has_play_near(self, item, action_time):
        window = timedelta(seconds=podcast_plays.DUPLICATE_PLAY_WINDOW_SECONDS)
        return PodcastPlay.objects.filter(
            podcast__user=self.user,
            podcast__item=item,
            end_date__gt=action_time - window,
            end_date__lt=action_time + window,
        ).exists()

    def _coerce_int(self, value):
        try:
            return max(0, int(value or 0))
        except (TypeError, ValueError):
            return 0
