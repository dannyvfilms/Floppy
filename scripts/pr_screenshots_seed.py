"""Seed a throwaway Floppy database for scripts/pr_screenshots.py.

Runs inside ``manage.py shell`` on whichever branch is being captured. The
library is the shared sample library (``build_sample_library`` in
``src/app/tests/catalogue_fixtures.py``, the one the every-page test opens).
``pr_screenshots.py`` copies that file from the checkout running it into the
captured worktree as ``shots_library.py``, so the before and after captures
get the same data even when the captured commit predates the builder.
Prints one JSON object mapping a page name to its path; pages a branch lacks
are left out.
"""

# ruff: noqa: T201
import json
from datetime import UTC, datetime, timedelta

from django.contrib.auth import get_user_model
from django.urls import NoReverseMatch, reverse
from django.utils.text import slugify
from shots_library import build_sample_library

from app import statistics_cache
from app.models import (
    Item,
    MediaTypes,
    Movie,
    MoviePlay,
    PodcastEpisode,
    PodcastShow,
    Sources,
    Status,
    Video,
    VideoPlay,
)

USERNAME = "shots"
PASSWORD = "shots-pass-12345"  # noqa: S105 - throwaway local database

user, _ = get_user_model().objects.get_or_create(username=USERNAME)
user.set_password(PASSWORD)
user.save()
library = build_sample_library(user)
# #1601: the TV/Seasons library captures show the quick progress buttons when
# the opt-in exists (older commits being captured simply lack the field).
if hasattr(user, "show_library_progress_controls"):
    user.show_library_progress_controls = True
    user.save(update_fields=["show_library_progress_controls"])


def resolve(name, **kwargs):
    """Return the path for a route, or None when this branch lacks it."""
    try:
        return reverse(name, kwargs=kwargs)
    except NoReverseMatch:
        return None


band, album, first_track = library.artist, library.album, library.track
artist_kwargs = {"artist_id": band.id, "artist_slug": slugify(band.name)}
album_kwargs = {
    **artist_kwargs,
    "album_id": album.id,
    "album_slug": slugify(album.title),
}
letterboxd_path = resolve("provider_detail", slug="letterboxd")

# A manual podcast show with a long episode catalogue (#1958): the
# detail page's sort form and oldest-first order are the screenshot
# subject, and the manual source needs no provider call on any commit.
podcast_show, _ = PodcastShow.objects.get_or_create(
    podcast_uuid="shots-podcast-show",
    defaults={
        "title": "Screenshot Podcast",
        "source": Sources.MANUAL.value,
        "description": "A seeded show for detail-page screenshots.",
    },
)
for number in range(1, 26):
    PodcastEpisode.objects.get_or_create(
        show=podcast_show,
        episode_uuid=f"shots-episode-{number}",
        defaults={
            "title": f"Episode {number:02d}",
            "published": datetime(2024, 1, 1, tzinfo=UTC) + timedelta(days=number),
            "episode_number": number,
            "duration": 1800 + number * 60,
        },
    )
podcast_kwargs = {
    "source": Sources.MANUAL.value,
    "media_type": "podcast",
    "media_id": podcast_show.podcast_uuid,
    "title": slugify(podcast_show.title),
}
# A small, dated media library so Your Media Story has real observations and
# separate card title/subtitle fields to compare in screenshots.
today = datetime.now(UTC).date()

# Use the same video plays in both commits so History comparisons show the
# measured, estimated and unknown states without contacting YouTube.
for index, (video_id, title, channel, runtime, watch, evidence, kind) in enumerate((
    ("M7lc1UVf-VE", "A video with measured playback", "Example channel", 480, 520, [], "regular"),
    ("aqz-KE-bpKQ", "A video with an estimated watch time", "Example channel", 300, 82, ["profile_duration"], "regular"),
    ("bKLK_cpRXA0", "A live broadcast", "Live channel", 59566, 59566, ["position"], "live"),
)):
    item, _ = Item.objects.get_or_create(
        source=Sources.YOUTUBE.value, media_id=video_id, media_type=MediaTypes.VIDEO.value,
        defaults={"title": title, "video_format": kind,
                  "image": f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"},
    )
    video, _ = Video.objects.get_or_create(
        user=user, item=item, defaults={"channel": channel, "length_seconds": runtime},
    )
    VideoPlay.objects.get_or_create(
        video=video, external_id=f"shots-youtube-{index}",
        defaults={"end_date": datetime.now(UTC) - timedelta(minutes=index),
                  "observed_seconds": watch if not evidence else None,
                  "estimated_seconds": watch if evidence else None,
                  "duration_evidence": evidence, "progress": runtime if kind == "live" else 0},
    )


def story_month_start(offset):
    """Return the first day of the month ``offset`` months before today."""
    month_start = (today.replace(day=1) - timedelta(days=1)).replace(day=1)
    for _ in range(offset - 1):
        month_start = (month_start - timedelta(days=1)).replace(day=1)
    return month_start


def seed_story_movie(number, keywords, offsets):
    """Create one manual movie and its dated plays for story screenshots."""
    item, _ = Item.objects.get_or_create(
        media_id=f"shots-story-movie-{number}",
        source=Sources.MANUAL.value,
        media_type=MediaTypes.MOVIE.value,
        defaults={
            "title": f"Story Movie {number}",
            "image": f"https://image.tmdb.org/t/p/w500/poster-{number}.jpg",
            "runtime_minutes": 120,
            "genres": ["Family"],
            "provider_keywords": keywords,
            "release_datetime": datetime(2024, 1, 1, tzinfo=UTC),
        },
    )
    movie = Movie.objects.filter(user=user, item=item).first()
    if movie is None:
        movie = Movie.objects.create(
            user=user,
            item=item,
            status=Status.COMPLETED.value,
            progress=1,
            end_date=datetime.combine(today, datetime.min.time(), tzinfo=UTC),
        )
    if MoviePlay.objects.filter(movie=movie).exists():
        return
    for offset in offsets:
        played_at = datetime.combine(
            story_month_start(offset).replace(day=15),
            datetime.min.time(),
            tzinfo=UTC,
        )
        MoviePlay.objects.create(movie=movie, end_date=played_at)


for number in (1, 2):
    seed_story_movie(number, [], range(1, 7))
for number in (3, 4, 5, 6):
    seed_story_movie(number, ["talking animals"], (1,))

statistics_cache.refresh_statistics_cache(user.id, "Last 12 Months")

paths = {
    "statistics": resolve("statistics"),
    "home": resolve("home"),
    "providers": resolve("providers"),
    "letterboxd-import": f"{letterboxd_path}?tab=import" if letterboxd_path else None,
    "library": resolve("medialist", media_type="movie"),
    "tv-library": resolve("medialist", media_type="tv"),
    "season-library": resolve("medialist", media_type="season"),
    "history": f'{resolve("history")}?layout=list',
    "podcast-list": resolve("list_detail", list_reference=library.podcast_list.pk),
    "every-type-list": resolve("list_detail", list_reference=library.custom_list.pk),
    "appearance": resolve("appearance"),
    "home-screen-settings": resolve("home_screen"),
    "tile-settings": resolve("tiles"),
    "music-artist": resolve("music_artist_details", **artist_kwargs),
    "music-album": resolve("music_album_details", **album_kwargs),
    "music-track": resolve(
        "music_track_details",
        **album_kwargs,
        track_id=first_track.id,
        track_slug=slugify(first_track.title),
    ),
    "podcast-detail": resolve("media_details", **podcast_kwargs),
    "podcast-detail-oldest": (
        resolve("media_details", **podcast_kwargs)
        + "?episode_sort=release_date&episode_direction=asc"
        if resolve("media_details", **podcast_kwargs)
        else None
    ),
}
print("SHOTS_PATHS=" + json.dumps({k: v for k, v in paths.items() if v}))
