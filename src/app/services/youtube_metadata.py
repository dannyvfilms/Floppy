"""Category and keywords a YouTube watch page states about its own video.

The watch page the game-tag lookup already fetches embeds a player response.
Its ``videoDetails`` and ``microformat`` carry the creator's keywords, YouTube's
category label and the channel id, so reading them costs no extra request. The
fields are undocumented and vary by page, so every one is optional and an
absent field never erases a stored value.

Keywords are the creator's own words and stay separate from a person's Tags.
Channel-level topics and the optional official Data API are not read here.
"""

import re
from contextlib import suppress
from datetime import date

from app import custom_metadata
from app.models import Item

# YouTube's standard video categories. The player response gives only the
# label, so the stable numeric id comes from this fixed list (the same ids the
# Data API returns as ``snippet.categoryId``).
CATEGORY_LABELS = {
    "1": "Film & Animation",
    "2": "Autos & Vehicles",
    "10": "Music",
    "15": "Pets & Animals",
    "17": "Sports",
    "19": "Travel & Events",
    "20": "Gaming",
    "22": "People & Blogs",
    "23": "Comedy",
    "24": "Entertainment",
    "25": "News & Politics",
    "26": "Howto & Style",
    "27": "Education",
    "28": "Science & Technology",
    "29": "Nonprofits & Activism",
}
CATEGORY_IDS = {label.casefold(): number for number, label in CATEGORY_LABELS.items()}
MAX_KEYWORDS = 50
MAX_KEYWORD_LENGTH = 80
CHANNEL_ID = re.compile(r"^UC[\w-]{22}$")


def clean_keywords(values):
    """Return the creator's keywords trimmed and de-duplicated, in order.

    Original wording and case are kept for display. Aggregation folds case and
    punctuation later, so two spellings count as one subject without losing
    what the creator wrote.
    """
    if not isinstance(values, (list, tuple)):
        return []
    seen = set()
    keywords = []
    for value in values:
        if not isinstance(value, str):
            continue
        text = re.sub(r"\s+", " ", value).strip()
        if not text or len(text) > MAX_KEYWORD_LENGTH:
            continue
        folded = text.casefold()
        if folded in seen:
            continue
        seen.add(folded)
        keywords.append(text)
        if len(keywords) == MAX_KEYWORDS:
            break
    return keywords


def extract_metadata(player):
    """Return what the player response states, leaving out what it omits."""
    details = player.get("videoDetails") or {}
    micro = (player.get("microformat") or {}).get("playerMicroformatRenderer") or {}
    found = {}
    keywords = clean_keywords(details.get("keywords"))
    if keywords:
        found["keywords"] = keywords
    label = micro.get("category")
    if isinstance(label, str) and label.strip():
        label = label.strip()
        found["category_label"] = label
        found["category_id"] = CATEGORY_IDS.get(label.casefold(), "")
    channel_id = details.get("channelId")
    if isinstance(channel_id, str) and CHANNEL_ID.match(channel_id):
        found["channel_id"] = channel_id
    published = micro.get("publishDate")
    if isinstance(published, str):
        with suppress(ValueError):
            found["published_on"] = date.fromisoformat(published[:10])
    return found


def tag_defaults(metadata):
    """Return the VideoGameTag column values for ``metadata``, omitting gaps."""
    return {
        key: metadata[key]
        for key in ("category_id", "channel_id", "published_on")
        if metadata.get(key)
    }


def apply_to_item(item, metadata, previous_label=""):
    """Write category and keywords to the shared item. Return True if changed.

    The category label becomes the video's genre, so it shows in genre
    rankings and in Your Media Story. A genre someone or another provider set
    is left alone; only the label this lookup wrote earlier is replaced.
    """
    changed = []
    label = metadata.get("category_label")
    if label:
        genres = list(item.genres or [])
        if (not genres or genres == [previous_label]) and genres != [label]:
            item.genres = [label]
            changed.append("genres")
    keywords = metadata.get("keywords")
    if keywords and item.provider_keywords != keywords:
        item.provider_keywords = keywords
        changed.append("provider_keywords")
    if changed:
        Item.objects.filter(pk=item.pk).update(
            **{
                **{field: getattr(item, field) for field in changed},
                **custom_metadata.locked_columns(item),
            }
        )
    return bool(changed)
