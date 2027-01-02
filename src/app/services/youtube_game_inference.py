"""Associate an untagged YouTube video with a game from its explicitly tagged series.

YouTube tags a game on some episodes of a series and not on others. When the
same viewer watched several distinct, explicitly tagged episodes from the same
channel and series, all naming one game, an untagged episode is linked to that
game as an *inferred* association (``VideoGameLink.source``). False negatives
are preferred, so every rule below errs toward doing nothing:

- Only YouTube's own tags are evidence. An inferred link is never evidence.
- The series must be named by text before an episode marker; a channel alone,
  or a title made of generic words, is not enough.
- Neighbours the viewer corrected (relinked elsewhere or unlinked) are ignored.
- Several distinct episodes must agree, and conflicts lower the share below
  the bar. Replays of one video count once.
- The game must already exist as a Floppy game record. Nothing is created, and
  no status, progress, rating or playtime of any game changes.
"""

import logging
import re
import unicodedata
from collections import Counter, defaultdict

from app import statistics_title_facts
from app.models import (
    Item,
    Sources,
    Video,
    VideoGameLink,
    VideoGameTag,
)
from app.services import youtube_game_watch

logger = logging.getLogger(__name__)

MIN_EVIDENCE = 3  # distinct explicitly tagged episodes that must agree
MIN_AGREEMENT = 0.8  # share of tagged episodes naming the winning game
MIN_SERIES_CHARS = 4

# "S9 E13", "Season 9", "Episode 13", "Ep. 13", "Part 12", "#12", "E13".
EPISODE_MARKER = re.compile(
    r"\b(?:s\d+\s*[-:.]?\s*e\d+|season\s*\d+|episode\s*\d+|ep\.?\s*\d+|"
    r"part\s*\d+|e\d+|pt\.?\s*\d+)\b|#\s*\d+",
)
GENERIC_WORDS = frozenset(
    {
        "lets", "play", "gameplay", "walkthrough", "playthrough", "episode",
        "part", "season", "series", "full", "game", "the", "and", "with",
        "official", "trailer", "live", "stream", "vlog", "video", "videos",
    },
)


def series_key(title):
    """Return the series named before an episode marker, or None.

    Titles without a marker, or whose lead text is only generic words, have no
    series: matching them would rest on words every channel uses.
    """
    folded = unicodedata.normalize("NFKD", title or "")
    folded = "".join(c for c in folded if not unicodedata.combining(c)).casefold()
    folded = folded.replace("'", "")
    marker = EPISODE_MARKER.search(folded)
    if marker is None:
        return None
    lead = re.sub(r"[^a-z0-9]+", " ", folded[: marker.start()]).split()
    words = [w for w in lead if w not in GENERIC_WORDS and not w.isdigit()]
    key = " ".join(words)
    return key if len(key) >= MIN_SERIES_CHARS else None


def _identity(tag):
    """Return the game a tag names: YouTube's id when present, else title and year."""
    if tag.game_id:
        return ("id", tag.game_id)
    return ("title", youtube_game_watch.normalize_title(tag.game_title), tag.release_year)


def _explicit_identity(tag):
    """Return the one game a tag states, or None when absent or in conflict."""
    if tag.status != VideoGameTag.Status.FOUND or not tag.game_title:
        return None
    signals = tag.game_signals or []
    if len({(s.get("game_id"), s.get("title")) for s in signals}) > 1:
        return None
    return _identity(tag)


def resolve_game_item(tag, user_id=None):
    """Return the existing Floppy game this tag names, or None. Never creates."""
    from app.services.video_game_associations import resolve_tag_game

    return resolve_tag_game(tag, user_id)[0]


def decide(videos_by_series_member, target_key):
    """Return ``(tag, evidence_count)`` for the winning game of a series, or None."""
    identities = Counter()
    sample = {}
    for tag, link in videos_by_series_member.values():
        if link is not None and link.source == VideoGameLink.Source.INFERRED:
            continue  # never evidence
        if link is not None and (
            link.game_item_id is None or not _link_matches(link, tag)
        ):
            continue  # the viewer corrected this episode
        identity = _explicit_identity(tag) if tag else None
        if identity is not None:
            identities[identity] += 1
            sample.setdefault(identity, tag)
    total = sum(identities.values())
    if total < MIN_EVIDENCE:
        return None
    winner, count = identities.most_common(1)[0]
    if count < MIN_EVIDENCE or count / total < MIN_AGREEMENT:
        return None
    return sample[winner], count


def _link_matches(link, tag):
    """Whether the viewer's link still agrees with the tag they were shown."""
    if tag is None or link.game_item is None:
        return False
    return youtube_game_watch.tag_matches_game(
        tag.game_title, tag.release_year, link.game_item, youtube_game_id=tag.game_id,
    )


def infer_series(user_id, channel, key):
    """Apply inference to one viewer's videos in one channel and series.

    Returns the number of inferred links created, changed or removed.
    """
    uploads = Video.objects.filter(
        user_id=user_id, channel=channel, item__source=Sources.YOUTUBE.value,
    )
    # Pick the series out by title first: a cap on the channel's videos would
    # drop both evidence and conflicts on a large channel.
    ids = [
        pk for pk, title in uploads.values_list("pk", "item__title").iterator()
        if series_key(title) == key
    ]
    members = {}
    for video in (
        video
        for chunk in _chunks(ids)
        for video in uploads.filter(pk__in=chunk).select_related(
            "item", "item__video_game_tag", "game_link__game_item",
        )
    ):
        tag = getattr(video.item, "video_game_tag", None)
        link = getattr(video, "game_link", None)
        members[video.item_id] = (tag, link, video)
    verdict = decide({i: (t, link) for i, (t, link, _) in members.items()}, key)
    game = resolve_game_item(verdict[0], user_id) if verdict else None
    changed = 0
    for tag, link, video in members.values():
        if link is not None and link.source != VideoGameLink.Source.INFERRED:
            continue  # explicit and manual choices are never overridden
        if tag is not None and tag.status == VideoGameTag.Status.FOUND and tag.game_title:
            wants = False  # an explicit tag, even a conflicting one, is not ours to fill
        else:
            wants = bool(game and tag is not None and tag.status == VideoGameTag.Status.NOT_FOUND)
        if wants:
            if link is None:
                VideoGameLink.objects.create(
                    video=video,
                    game_item=game,
                    source=VideoGameLink.Source.INFERRED,
                    evidence_count=verdict[1],
                )
                changed += 1
            elif link.game_item_id != game.pk or link.evidence_count != verdict[1]:
                link.game_item = game
                link.evidence_count = verdict[1]
                link.save(update_fields=["game_item", "evidence_count", "updated_at"])
                changed += 1
        elif link is not None:
            link.delete()  # the evidence no longer supports it
            changed += 1
    return changed


def infer_for_item(item):
    """Re-run inference for each viewer of this video's series. No network access."""
    key = series_key(item.title)
    if key is None:
        return 0
    changed = 0
    channels = defaultdict(set)
    for user_id, channel in Video.objects.filter(item=item).values_list(
        "user_id", "channel",
    ):
        if channel:
            channels[user_id].add(channel)
    for user_id, names in channels.items():
        for channel in names:
            changed += infer_series(user_id, channel, key)
    return changed


def _chunks(values, size=500):
    """Yield lists of at most ``size`` values, to stay under SQLite's variable limit."""
    values = list(values)
    for start in range(0, len(values), size):
        yield values[start : start + size]


def associated_game_franchises(user_id, item_ids):
    """Return ``{item_id: [franchise names]}``, kept per title between calls."""
    kept = statistics_title_facts.read_through(
        statistics_title_facts.games_kind(),
        list(item_ids),
        lambda missing: _read_game_franchises(user_id, missing),
        user_id,
    )
    return dict(kept)


def _read_game_franchises(user_id, item_ids):
    """Return ``{item_id: [franchise names]}`` for this viewer's game-associated videos.

    A viewer's own link wins (an unlink means no game). Without one, YouTube's
    explicit single-game tag counts. The names come from the resolved game's
    franchise and series, or its title when it has none, so watching Minecraft
    videos and playing Minecraft can support the same interest. This is
    metadata only: video time never becomes game time.
    """
    item_ids = list(item_ids)
    if not item_ids:
        return {}
    # Plain rows, not Video models: a long history has thousands of videos and
    # building each model (with its change tracker) cost most of a Statistics
    # rebuild. Only the few distinct games are loaded as models.
    links = {}
    for chunk in _chunks(item_ids):
        links.update(
            VideoGameLink.objects.filter(
                video__user_id=user_id, video__item_id__in=chunk,
            ).values_list("video__item_id", "game_item_id"),
        )
    game_items = Item.objects.in_bulk({pk for pk in links.values() if pk})
    from app.services.video_game_associations import visible_games

    manual_ids = {pk for pk, game in game_items.items() if game.source == Sources.MANUAL.value}
    visible_manual = set(visible_games(user_id).filter(pk__in=manual_ids).values_list("pk", flat=True)) if manual_ids else set()
    games = {
        item_id: game_items[pk] for item_id, pk in links.items()
        if pk in game_items and (game_items[pk].source != Sources.MANUAL.value or pk in visible_manual)
    }
    unlinked = {item_id for item_id, pk in links.items() if pk is None}
    resolved = {}
    for tag in (
        tag
        for chunk in _chunks(set(item_ids) - set(links) - unlinked)
        for tag in VideoGameTag.objects.filter(
            item_id__in=chunk, status=VideoGameTag.Status.FOUND,
        )
    ):
        if _explicit_identity(tag) is None:
            continue
        identity = _identity(tag)
        if identity not in resolved:
            resolved[identity] = resolve_game_item(tag, user_id)
        if resolved[identity] is not None:
            games[tag.item_id] = resolved[identity]
    result = {}
    for item_id, game in games.items():
        names = []
        for value in (
            game.provider_franchise_ids,
            game.provider_franchise_name,
            game.provider_collection_ids,
            game.provider_collection_name,
        ):
            for entry in value if isinstance(value, list) else [value]:
                name = entry.get("name") if isinstance(entry, dict) else entry
                name = str(name or "").strip()
                if name and name.casefold() not in {n.casefold() for n in names}:
                    names.append(name)
        result[item_id] = names or [game.title]
    return result
