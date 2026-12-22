def _get_podcast_runtime_minutes(podcast_entry, history_record=None):
    """Get runtime in minutes from a Podcast entry, checking episode and item."""
    # First try the linked PodcastEpisode's duration (in seconds)
    if podcast_entry.episode and podcast_entry.episode.duration:
        return podcast_entry.episode.duration // 60  # seconds to minutes

    # Fall back to item runtime_minutes
    if podcast_entry.item and podcast_entry.item.runtime_minutes:
        return podcast_entry.item.runtime_minutes

    # Fall back to progress (already in minutes, but represents listened time, not total)
    # This is less ideal but better than nothing
    if history_record and history_record.progress and history_record.progress > 0:
        return history_record.progress
    if podcast_entry.progress and podcast_entry.progress > 0:
        return podcast_entry.progress

    return 0
