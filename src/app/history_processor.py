from django.apps import apps
from django.template.defaultfilters import pluralize
from django.utils.translation import gettext, ngettext

from app import config, helpers
from app.helpers import seconds_to_clock
from app.models import MediaTypes, Status
from app.services import video_format
from app.templatetags import app_tags

# What only a viewer writes about a video, and the statuses a sync sets by itself.
_VIEWER_FIELDS = frozenset({"score", "notes"})
_SYNC_STATUSES = frozenset({Status.IN_PROGRESS.value, Status.COMPLETED.value})


def _video_evidence_label(evidence):
    """Name what settled a YouTube duration estimate, short enough for one line."""
    labels = {
        "position_change": gettext("From progress between syncs"),
        "resume_position": gettext("From the YouTube position"),
        "position_bound": gettext("From the YouTube position"),
        "lowest_bar": gettext("Opened briefly"),
        "profile_duration": gettext("Your usual watch time"),
        "profile_gap": gettext("Usual gap between videos"),
        "profile_completion": gettext("How much you usually watch"),
        "nearby_shorts": gettext("Watched among Shorts"),
        "playback_interval": gettext("Until the next video"),
        "takeout_interval": gettext("Until the next video"),
        "history_order_window": gettext("From the videos around it"),
        "sync_window": gettext("Fits the time between syncs"),
        "daily_profile": gettext("Your usual daily total"),
        "other_video": gettext("Until something else played"),
        "runtime": gettext("From the video's length"),
        "short_cap": gettext("Capped at 90 seconds"),
    }
    # Each step adds its reason after the one it changed, so the last one set the time.
    return next((labels[reason] for reason in reversed(evidence) if reason in labels), "")


def _watch_duration(seconds):
    """Format a watch time to the second, such as "1h 9m 5s"."""
    minutes, seconds = divmod(max(0, int(seconds)), 60)
    hours, minutes = divmod(minutes, 60)
    parts = [
        gettext("%(value)sh") % {"value": hours} if hours else "",
        gettext("%(value)sm") % {"value": minutes} if minutes else "",
    ]
    if seconds or not (hours or minutes):
        parts.append(gettext("%(value)ss") % {"value": seconds})
    return " ".join(filter(None, parts))


def _video_watch_reason(play):
    """Say where a play's watch time comes from."""
    if play.observed_seconds is not None:
        return gettext("Measured during playback")
    return _video_evidence_label(play.duration_evidence)


def _video_positions(play, user):
    """List each position a sync saw change, oldest first."""
    rows = []
    for sample in play.position_observations.all():
        if sample.video_format == video_format.LIVE:
            value = gettext("Live")
        elif sample.percent is None:
            continue
        else:
            value = f"{sample.percent}%"
            length = sample.runtime_seconds or play.video.length_seconds
            if length:
                value = f"{seconds_to_clock(length * sample.percent // 100)} ({value})"
        rows.append({"time": app_tags.time_format(sample.observed_at, user), "value": value})
    return rows


def video_watches(plays, user):
    """Describe plays of videos: how long each counts for, why, and what YouTube showed."""
    from app.play_duration import tracked_video_play_seconds

    watches = []
    for play in (
        plays.prefetch_related("position_observations")
        .select_related("video__item__video_game_tag").order_by("-end_date", "-pk")
    ):
        seconds = tracked_video_play_seconds(play)
        watches.append({
            "id": play.pk,
            "when": play.end_date,
            "seconds": seconds,
            "estimate": seconds is not None and play.observed_seconds is None,
            "runtime": play.video.length_seconds or None,
            "reason": _video_watch_reason(play) if seconds is not None else "",
            "positions": _video_positions(play, user),
        })
    return watches


def viewer_changes(entries):
    """Leave out what a sync writes on a video for itself; its plays say it better.

    History credits a sync's records to the viewer, so the change decides: a
    rating, a note or a status no sync sets stays.
    """
    kept = []
    for entry in entries:
        changes = [
            change for change in entry["changes"]
            if change["field"] in _VIEWER_FIELDS
            or (change["field"] == "status" and change["new"] not in _SYNC_STATUSES)
        ]
        if changes:
            kept.append({**entry, "changes": changes})
    return kept


def attach_video_evidence(history_days, user):
    """Give the shown video plays the reason for their watch time.

    Only for a sheet about one title: it reads the positions of every play shown.
    """
    from app.models import VideoPlay

    shown = {
        entry["instance_id"]: entry
        for day in history_days for entry in day["entries"]
        if entry.get("media_type") == MediaTypes.VIDEO.value and entry.get("instance_id")
    }
    if shown:
        for day in history_days:
            seconds = [(entry.get("video_history") or {}).get("watch_seconds") for entry in day["entries"]]
            if day["entries"] and all(value is not None for value in seconds):
                day["total_runtime_display"] = _watch_duration(sum(seconds))
        plays = VideoPlay.objects.filter(pk__in=shown, video__user=user, from_history_sync=True)
        for watch in video_watches(plays, user):
            entry = shown[watch["id"]]
            if watch["seconds"] is not None:
                # Whole minutes would call a short look "0min".
                mark = "~" if watch["estimate"] else ""
                entry["runtime_display"] = mark + _watch_duration(watch["seconds"])
            entry["watch_evidence"] = {
                "reason": watch["reason"],
                "positions": watch["positions"],
                "summary": ngettext(
                    "%(count)s position from YouTube",
                    "%(count)s positions from YouTube",
                    len(watch["positions"]),
                ) % {"count": len(watch["positions"])},
            }


def process_history_entries(history_records, media_type, media_entry_number, user):
    """Process all history records into timeline entries."""
    timeline_entries = []
    for record in history_records:
        entry = process_history_entry((record, record.prev_record), media_type, user)
        if entry["changes"]:
            entry["media_entry_number"] = media_entry_number
            timeline_entries.append(entry)

    return timeline_entries


# Facts about a video that a sync fills in. They describe the video, not what
# someone did, so the timeline leaves them out.
VIDEO_METADATA_FIELDS = frozenset({"channel", "watch_url", "length_seconds"})


def process_podcast_plays(plays, media_entry_number, user):
    """Build the activity timeline of a podcast tracker from its plays.

    One entry per listen. The entry id is the PodcastPlay id, which is what
    the delete route takes.
    """
    entries = []
    for play in plays:
        changes = []
        if play.start_date:
            changes.append(
                {
                    "description": gettext("Started on %(date)s")
                    % {"date": app_tags.datetime_format(play.start_date, user)},
                },
            )
        if play.end_date:
            changes.append(
                {
                    "description": gettext("Finished on %(date)s")
                    % {"date": app_tags.datetime_format(play.end_date, user)},
                },
            )
        if not changes:
            continue
        entries.append(
            {
                "id": play.id,
                "instance_id": play.podcast_id,
                "date": play.end_date or play.start_date,
                "changes": changes,
                "media_entry_number": media_entry_number,
            },
        )
    return entries


def process_history_entry(entry, media_type, user):
    """Process a single history entry to organize and format changes."""
    new_record, old_record = entry
    processed_entry = {
        "id": new_record.history_id,
        # The tracked row this entry describes, so the timeline can offer to
        # edit the play itself rather than only delete the record of it.
        "instance_id": new_record.id,
        "date": new_record.history_date,
        "changes": [],
    }

    if old_record is not None:
        return process_changed_entry(
            new_record,
            old_record,
            media_type,
            processed_entry,
            user,
        )
    return process_creation_entry(new_record, media_type, processed_entry, user)


def process_changed_entry(new_record, old_record, media_type, processed_entry, user):
    """Process an entry representing a change to existing media."""
    delta = new_record.diff_against(old_record)
    changes = organize_changes(delta.changes, media_type, user)
    apply_date_status_integration(changes, user)
    build_changes_list(changes, processed_entry)
    return processed_entry


def process_creation_entry(new_record, media_type, processed_entry, user):
    """Process an entry representing media creation."""
    history_model = apps.get_model(
        app_label="app",
        model_name=f"historical{media_type}",
    )

    changes = collect_creation_changes(new_record, history_model, media_type, user)
    apply_date_status_integration(changes, user)
    build_changes_list(changes, processed_entry)
    return processed_entry


def organize_changes(changes, media_type, user):
    """Organize changes into categories."""
    organized = {
        "date_changes": {"start_date": None, "end_date": None},
        "status_change": None,
        "other_changes": [],
    }

    end_date_change = None

    for change in changes:
        if change.field == "progress" and media_type == MediaTypes.MOVIE.value:
            continue
        if media_type == MediaTypes.VIDEO.value and change.field in VIDEO_METADATA_FIELDS:
            continue
        # An episode's `dropped` flag mirrors its status, which is shown.
        if change.field == "dropped" and media_type == MediaTypes.EPISODE.value:
            continue

        change_data = {
            "description": format_description(
                change.field,
                change.old,
                change.new,
                media_type,
                user,
            ),
            "field": change.field,
            "old": change.old,
            "new": change.new,
        }

        if change.field == "status":
            organized["status_change"] = change_data
        elif change.field == "end_date":
            end_date_change = change_data
        elif change.field in organized["date_changes"]:
            organized["date_changes"][change.field] = change_data
        else:
            organized["other_changes"].append(change_data)

    if end_date_change:
        organized["date_changes"]["end_date"] = end_date_change

    return organized


def collect_creation_changes(new_record, history_model, media_type, user):
    """Collect changes for a creation entry."""
    organized = {
        "date_changes": {"start_date": None, "end_date": None},
        "status_change": None,
        "other_changes": [],
    }

    is_episode = media_type == MediaTypes.EPISODE.value
    # A finished episode play always says when it finished, even without a
    # date, and its status goes without saying. Any other status, such as an
    # open play, is shown instead (issue #1278).
    episode_finished = is_episode and getattr(new_record, "status", None) in {
        Status.COMPLETED.value,
        None,
    }

    for field in history_model._meta.get_fields():
        if (
            field.name.startswith("history_")
            or field.name == "id"
            or not hasattr(new_record, field.attname)
            or (field.name == "progress" and media_type == MediaTypes.MOVIE.value)
            or (media_type == MediaTypes.VIDEO.value and field.name in VIDEO_METADATA_FIELDS)
            # An episode's `dropped` flag mirrors its status.
            or (is_episode and field.name == "dropped")
            or (episode_finished and field.name == "status")
        ):
            continue

        value = getattr(new_record, field.attname, None)
        if not value and not (episode_finished and field.name == "end_date"):
            continue

        change_data = {
            "field": field.name,
            "new": value,
            "description": format_description(
                field.name,
                None,
                value,
                media_type,
                user,
            ),
        }

        if field.name == "status":
            organized["status_change"] = change_data
        elif field.name in organized["date_changes"]:
            organized["date_changes"][field.name] = change_data
        elif field.name not in ["item", "user", "related_tv"]:
            organized["other_changes"].append(change_data)

    return organized


def apply_date_status_integration(changes, user):
    """Integrate status changes with date changes where appropriate."""
    date_changes = changes["date_changes"]
    status_change = changes["status_change"]

    # Process start date with status
    if (
        date_changes["start_date"]
        and status_change
        and status_change["new"] == Status.IN_PROGRESS.value
    ):
        formatted_date = app_tags.datetime_format(
            date_changes["start_date"]["new"], user
        )
        date_changes["start_date"]["description"] = gettext(
            "Started on %(date)s"
        ) % {"date": formatted_date}
        changes["status_change"] = None

    # Process end date with status
    if (
        date_changes["end_date"]
        and status_change
        and status_change["new"] == Status.COMPLETED.value
    ):
        formatted_date = app_tags.datetime_format(
            date_changes["end_date"]["new"], user
        )
        date_changes["end_date"]["description"] = gettext(
            "Finished on %(date)s"
        ) % {"date": formatted_date}
        changes["status_change"] = None


def build_changes_list(changes, processed_entry):
    """Build the final changes list in the desired order."""
    # Add date changes
    if changes["date_changes"]["start_date"]:
        processed_entry["changes"].append(changes["date_changes"]["start_date"])
    if changes["date_changes"]["end_date"]:
        processed_entry["changes"].append(changes["date_changes"]["end_date"])

    # Add status if not integrated with dates
    if changes["status_change"]:
        processed_entry["changes"].append(changes["status_change"])

    # Add other changes
    processed_entry["changes"].extend(changes["other_changes"])


def format_description(field_name, old_value, new_value, media_type=None, user=None):
    """Format change description in a human-readable way.

    Provides natural language descriptions for various types of changes,
    taking into account the media type and status transitions.
    """
    rating_scale_max = user.rating_scale_max if user else 10

    if field_name in {"start_date", "end_date"}:
        new_value = app_tags.datetime_format(new_value, user)
        old_value = app_tags.datetime_format(old_value, user)

    # If old_value is None, treat it as an initial setting
    if old_value is None:
        if field_name == "status":
            verb = config.get_verb(media_type, past_tense=False)
            action = "Marked as"
            if new_value == Status.IN_PROGRESS.value:
                return f"{action} currently {verb}ing"
            if new_value == Status.COMPLETED.value:
                return f"{action} finished {verb}ing"
            if new_value == Status.PLANNING.value:
                return f"Added to {verb}ing list"
            if new_value == Status.DROPPED.value:
                return f"{action} dropped"
            if new_value == Status.PAUSED.value:
                return f"{action} paused {verb}ing"

        if field_name == "score":
            display_score = (
                user.format_score_for_display(new_value) if user else new_value
            )
            return f"Rated {display_score}/{rating_scale_max}"

        if field_name == "progress" and media_type:
            if media_type == MediaTypes.VIDEO.value:
                return gettext("Watched up to %(position)s") % {"position": seconds_to_clock(new_value)}
            verb = config.get_verb(media_type, past_tense=True).title()
            if media_type == MediaTypes.GAME.value:
                return f"{verb} for {helpers.minutes_to_hhmm(new_value)}"
            unit = config.get_unit(media_type, short=False).lower()
            return f"{verb} up to {unit} {new_value}"

        if field_name in ["start_date", "end_date"]:
            field_display = "Started" if field_name == "start_date" else "Finished"
            if new_value:
                return f"{field_display} on {new_value}"
            return f"{field_display} without date"

        if field_name == "notes":
            return "Added notes"

        if field_name == "entry_source":
            return f"Added via {new_value}" if new_value else "Source not recorded"

        return f"Set {field_name.replace('_', ' ').lower()} to {new_value}"

    # Regular change (old_value to new_value)
    if field_name == "status":
        verb = config.get_verb(media_type, past_tense=False)
        # Status transitions
        transitions = {
            (
                Status.PLANNING.value,
                Status.IN_PROGRESS.value,
            ): f"Currently {verb}ing",
            (
                Status.IN_PROGRESS.value,
                Status.COMPLETED.value,
            ): f"Finished {verb}ing",
            (
                Status.IN_PROGRESS.value,
                Status.PAUSED.value,
            ): f"Paused {verb}ing",
            (
                Status.PAUSED.value,
                Status.IN_PROGRESS.value,
            ): f"Resumed {verb}ing",
            (
                Status.IN_PROGRESS.value,
                Status.DROPPED.value,
            ): f"Stopped {verb}ing",
        }
        return transitions.get(
            (old_value, new_value),
            f"Changed status from {old_value} to {new_value}",
        )

    if field_name == "score":
        display_new = user.format_score_for_display(new_value) if user else new_value
        if old_value == 0:
            return f"Rated {display_new}/{rating_scale_max}"
        display_old = user.format_score_for_display(old_value) if user else old_value
        return f"Changed rating from {display_old} to {display_new}"

    if field_name == "progress":
        if media_type == MediaTypes.VIDEO.value:
            return gettext("Watched up to %(position)s") % {"position": seconds_to_clock(new_value)}

        diff = new_value - old_value
        diff_abs = abs(diff)

        if media_type == MediaTypes.GAME.value:
            if diff > 0:
                return f"Added {helpers.minutes_to_hhmm(diff_abs)} of playtime"
            return f"Removed {helpers.minutes_to_hhmm(diff_abs)} of playtime"

        unit = (
            f"{config.get_unit(media_type, short=False).lower()}{pluralize(new_value)}"
        )

        return f"Progress set to {new_value} {unit}"

    if field_name in ["start_date", "end_date"]:
        field_display = "Start" if field_name == "start_date" else "End"
        if not new_value:
            return f"Removed {field_display.lower()} date"
        if not old_value:
            return f"{field_display}ed on {new_value}"
        return f"{field_display} date changed to {new_value}"

    if field_name == "notes":
        if not old_value:
            return "Added notes"
        if not new_value:
            return "Removed notes"
        return "Updated notes"

    if field_name == "entry_source":
        if not new_value:
            return "Source cleared"
        return f"Source changed to {new_value}"

    field_label = field_name.replace("_", " ").lower()
    return f"Updated {field_label} from {old_value} to {new_value}"


# Recorded on history rows the user makes through the track form, so the
# status log can tell their edits apart from automatic ones (#1133).
USER_EDIT_REASON = "you"
STATUS_LOG_LENGTH = 5
STATUS_HISTORY_TAB_LENGTH = 50
_STATUS_LOG_SCAN = 500


def status_change_log(media, limit=STATUS_LOG_LENGTH):
    """Return the latest status changes of a tracked entry, newest first.

    Each change says what made it (the history change reason), so a user
    whose show keeps flipping back can see which sync did it.
    """
    history = getattr(media, "history", None)
    if history is None or not hasattr(history, "order_by"):
        return []

    rows = list(
        history.order_by("-history_date", "-history_id").values_list(
            "history_date",
            "status",
            "history_change_reason",
        )[:_STATUS_LOG_SCAN],
    )
    rows.reverse()

    changes = []
    previous_status = None
    for index, (history_date, status, reason) in enumerate(rows):
        if index == 0 or status != previous_status:
            changes.append(
                {
                    "date": history_date,
                    "old": previous_status if index else None,
                    "new": status,
                    "reason": reason or "",
                },
            )
        previous_status = status
    return list(reversed(changes))[:limit]
