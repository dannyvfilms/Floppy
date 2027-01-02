"""Reverse-only web paths used while a worker builds Statistics snapshots.

These must match app.urls. Workers cannot import config.urls because their
installed apps omit allauth, and they never serve these routes.
"""

from django.http import Http404
from django.urls import path, register_converter

from app import converters

register_converter(converters.MediaTypeChecker, "media_type")
register_converter(converters.SourceChecker, "source")


def _not_served(_request, **_kwargs):
    raise Http404


_SHOW = "details/<source:source>/%s/<str:media_id>/<str:title>/season/<int:season_number>"

urlpatterns = [
    path("floppy/<str:kind>/<uuid:public_id>/", _not_served, name="floppy_identity_detail"),
    path(_SHOW % "tv", _not_served, name="season_details"),
    path(_SHOW % "anime", _not_served, name="anime_season_details"),
    path(_SHOW % "tv" + "/episode/<int:episode_number>", _not_served, name="episode_details"),
    path(
        _SHOW % "anime" + "/episode/<int:episode_number>",
        _not_served,
        name="anime_episode_details",
    ),
    path(
        "details/<source:source>/<media_type:media_type>/<path:media_id>/<str:title>",
        _not_served,
        name="media_details",
    ),
    path(
        "details/music/artist/<int:artist_id>/<slug:artist_slug>/",
        _not_served,
        name="music_artist_details",
    ),
    path(
        "details/music/artist/<int:artist_id>/<slug:artist_slug>/album/<int:album_id>/<slug:album_slug>/",
        _not_served,
        name="music_album_details",
    ),
    path("podcast/show/<int:show_id>/", _not_served, name="podcast_show_detail"),
    path(
        "person/<source:source>/<str:person_id>/<slug:name>",
        _not_served,
        name="person_detail",
    ),
    path("image-cache/<str:token>", _not_served, name="image_cache"),
    path("local-archive/<str:token>", _not_served, name="local_archive"),
]
