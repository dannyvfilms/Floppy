



DAILY_AVERAGE_BANDS = [
    (0, 5 / 60, "5 min"),  # 0 to 5 minutes
    (5 / 60, 15 / 60, "15 min"),  # 5 to 15 minutes
    (15 / 60, 30 / 60, "30 min"),  # 15 to 30 minutes
    (30 / 60, 1, "60 min"),  # 30 minutes to 1 hour
    (1, 2, "2 hr"),  # 1 to 2 hours
    (2, 4, "4 hr"),  # 2 to 4 hours
    (4, float("inf"), "4+ hr"),  # 4+ hours
]


def _get_daily_average_band_index(daily_avg_hours):
    """Return the band index for a given daily average hours value."""
    for i, (min_hours, max_hours, _) in enumerate(DAILY_AVERAGE_BANDS):
        if min_hours <= daily_avg_hours < max_hours:
            return i
    if daily_avg_hours >= DAILY_AVERAGE_BANDS[-1][0]:
        return len(DAILY_AVERAGE_BANDS) - 1
    return -1


def _build_daily_average_band_top_games(game_data, limit=5):
    """Build a dict mapping each band label to the top N games by daily average.

    Each entry in the returned dict is a list of serialisable dicts:
        {"title": str, "image": str, "formatted_daily_average": str}

    Only game_data dicts that contain a "game" key (Game model instance with an
    .item FK) will contribute title/image; dicts with only bare fields (cache path)
    are expected to already have "title" and "image" injected by the caller.
    """
    from app.helpers import minutes_to_hhmm

    band_games = {label: [] for _, _, label in DAILY_AVERAGE_BANDS}

    for data in game_data:
        daily_avg_hours = data.get("daily_average", 0)
        if daily_avg_hours <= 0:
            continue
        idx = _get_daily_average_band_index(daily_avg_hours)
        if idx < 0:
            continue
        band_label = DAILY_AVERAGE_BANDS[idx][2]

        game_obj = data.get("game")
        if game_obj is not None:
            item = getattr(game_obj, "item", None)
            title = item.title if item else ""
            image = item.image if item else ""
        else:
            title = data.get("title", "")
            image = data.get("image", "")

        daily_avg_minutes = daily_avg_hours * 60
        band_games[band_label].append(
            {
                "title": title,
                "image": image,
                "formatted_daily_average": minutes_to_hhmm(daily_avg_minutes) + "/day",
                "_sort_key": daily_avg_hours,
            }
        )

    result = {}
    for label, games in band_games.items():
        sorted_games = sorted(games, key=lambda g: g["_sort_key"], reverse=True)[:limit]
        for game in sorted_games:
            game.pop("_sort_key", None)
        if sorted_games:
            result[label] = sorted_games

    return result


def _build_daily_average_distribution_chart(game_data, color, dataset_label):
    """Build chart showing distribution of games by daily average time bands.

    Returns chart data with labels (time bands) and values (number of games),
    plus a ``top_games_per_band`` key with the top 5 games per band (serialisable).
    """
    from app.statistics import _build_single_series_chart

    empty_chart = {"labels": [], "datasets": [], "top_games_per_band": {}}

    if not game_data:
        return empty_chart

    bands = DAILY_AVERAGE_BANDS

    # Count games in each band
    band_counts = [0] * len(bands)

    for data in game_data:
        daily_avg_hours = data["daily_average"]
        idx = _get_daily_average_band_index(daily_avg_hours)
        if 0 <= idx < len(bands):
            band_counts[idx] += 1

    # Extract labels
    labels = [label for _, _, label in bands]

    # Build chart and attach top-games-per-band tooltip data
    chart = _build_single_series_chart(labels, band_counts, color, dataset_label)
    chart["top_games_per_band"] = _build_daily_average_band_top_games(game_data)
    return chart
