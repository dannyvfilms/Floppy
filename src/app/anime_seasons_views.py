"""Discover's Anime Seasons page: the MyAnimeList seasonal anime grid."""

from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.http import require_GET

from app.anime_seasons import (
    anime_season_row,
    anime_seasons_page_model,
    load_anime_season,
    normalize_query,
)
from app.discover_views import discover_enabled_required


@login_required
@require_GET
@discover_enabled_required
def anime_seasons_page(request):
    """Render one season; the shared page owns the heading, filters and states.

    The cards stay server-rendered media cards (Track popup, status chip and
    hover actions included) in a page slot, as the library grid does.
    """
    query = normalize_query(request.GET)
    entries, total, error = load_anime_season(request.user, query)
    return render(
        request,
        "app/anime_seasons.html",
        {
            "entries": entries,
            "page_props": anime_seasons_page_model(query, entries, total, error),
        },
    )


@login_required
@require_GET
@discover_enabled_required
def anime_season_row_fragment(request):
    """Render next season as a shared horizontal row, loaded after Discover.

    It is its own request because the listing comes from MyAnimeList, which the
    Discover page must not wait for.
    """
    season = anime_season_row(request.user)
    if not season["entries"]:
        return HttpResponse()
    count = len(season["entries"])
    url = f"{reverse('anime_seasons')}?year={season['year']}&season={season['season']}"
    row = {
        "row_id": "anime-next-season",
        "title": season["title"],
        "title_detail": season["detail"],
        "title_info": season["info"],
        "url": url,
        "items": season["entries"],
        "total": count,
        "loaded_count": count,
    }
    return render(
        request,
        "app/components/anime_season_row.html",
        {
            "row": row,
            "rails_mount": True,
            "grid_template": "app/components/anime_season_row_cards.html",
        },
    )
