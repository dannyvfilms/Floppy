"""Subjects shared across video titles, found without any outside model.

A creator surge says who; a subject several creators keep titling their videos
about says what. This reads only the viewer's own video titles and keeps a
word or two-word phrase as a subject when it is:

- used in titles of enough distinct videos and distinct channels (a corroborated
  subject, not one creator's habit);
- not common across the viewer's whole library (a generic word is in far more
  than a small share of all videos);
- not a stop word, a generic video word, a number, or part of the video's own
  channel name.

The result is an *inferred* membership and is labelled as such by Media Story.
It is deterministic and local: the same titles always give the same terms.
"""

import re
import unicodedata
from collections import Counter, defaultdict
from itertools import pairwise

WORD = re.compile(r"[^\W_]+")

STOP_WORDS = frozenset(
    ["a", "about", "after", "again", "all", "also", "am", "an", "and", "any", "are", "as", "at", "be", "because", "been", "before", "being", "below", "between", "both", "but", "by", "can", "could", "did", "do", "does", "doing", "down", "during", "each", "few", "for", "from", "further", "get", "got", "had", "has", "have", "having", "he", "her", "here", "hers", "him", "his", "how", "i", "if", "in", "into", "is", "it", "its", "just", "like", "me", "more", "most", "my", "no", "nor", "not", "now", "of", "off", "on", "once", "only", "or", "other", "our", "out", "over", "own", "same", "she", "should", "so", "some", "such", "than", "that", "the", "their", "them", "then", "there", "these", "they", "this", "those", "through", "to", "too", "under", "until", "up", "us", "very", "was", "we", "were", "what", "when", "where", "which", "while", "who", "whom", "why", "will", "with", "would", "you", "your", "yours", "vs", "via", "per", "one", "two", "three", "top", "best", "new", "old", "first", "last", "big", "little", "make", "made", "makes", "full", "part", "episode", "ep", "official", "video", "videos", "watch", "live", "stream", "streaming", "trailer", "review", "reaction", "reacts", "highlights", "clip", "clips", "short", "shorts", "channel", "subscribe", "update", "updates", "news", "today", "day", "week", "month", "year", "years", "time", "times", "really", "actually", "thing", "things", "way", "ways", "need", "needs", "want", "wants", "know", "going", "gonna", "play", "playing", "played", "lets", "let", "game", "games", "gaming", "funny", "world", "bad", "real", "home", "ever", "every", "season", "built", "great", "never", "good", "better", "people", "smart", "everything", "dont", "wrong", "work", "man", "gets", "using", "back", "ultimate", "finally", "buy", "secret", "look", "making", "free", "worst", "show", "use", "getting", "build", "building", "original", "life", "house", "car", "pro", "movie", "meme", "amazing", "crazy", "insane", "epic", "perfect", "simple", "easy", "hard", "right", "left", "mind", "blown", "tutorial", "tips", "fyp", "shortsfeed", "relatable", "final", "open", "early", "cut", "changes", "posts", "access", "hands", "todays", "gameplay", "foryou", "viral", "trending", "explained"]
)

MIN_WORD_LENGTH = 3
MAX_TERMS_PER_TITLE = 6


def _fold(text):
    folded = unicodedata.normalize("NFKD", str(text or ""))
    return "".join(c for c in folded if not unicodedata.combining(c)).casefold()


def _words(title):
    """Return the title's words in order, with generic ones replaced by None."""
    words = []
    for word in WORD.findall(_fold(title).replace("'", "")):
        generic = (
            word in STOP_WORDS
            or len(word) < MIN_WORD_LENGTH
            or word.isdigit()
        )
        words.append(None if generic else word)
    return words


def candidate_terms(title, channel=""):
    """Return the unigrams and bigrams a title offers, before library filters."""
    channel_words = set(WORD.findall(_fold(channel).replace("'", "")))
    words = [None if word in channel_words else word for word in _words(title)]
    terms = {word for word in words if word}
    terms.update(
        f"{first} {second}"
        for first, second in pairwise(words)
        if first and second
    )
    return terms


def _bursty(term_keys, periods, *, min_period_videos, ratio):
    """Whether a term clusters in time rather than spreading evenly.

    A generic word appears at about the same rate in every period; a subject
    someone was into has a period where its rate far exceeds its usual one.
    """
    in_term = 0
    total = 0
    best = None
    for period_keys in periods:
        size = len(period_keys)
        if not size:
            continue
        count = len(term_keys & period_keys)
        in_term += count
        total += size
        if count >= min_period_videos:
            best = max(best or 0.0, count / size)
    return bool(best and total and in_term and best >= ratio * (in_term / total))


def assign_title_terms(
    rows,
    *,
    min_videos,
    min_channels,
    max_share,
    periods=None,
    min_period_videos=5,
    burst_ratio=3.0,
):
    """Set ``row["titleTerms"]`` on each video row from library-wide evidence.

    ``rows`` maps a key to a row dict with ``kind``, ``title`` and ``channel``.
    ``periods`` is an optional list of sets of row keys, one per period; when
    given, a term must also be bursty in at least one of them.
    Returns the number of distinct subjects kept.
    """
    candidates = {}
    document_frequency = Counter()
    channels = defaultdict(set)
    holders = defaultdict(set)
    videos = 0
    for key, row in rows.items():
        if row.get("kind") != "video" or not row.get("title"):
            continue
        videos += 1
        terms = candidate_terms(row["title"], row.get("channel") or "")
        candidates[key] = terms
        for term in terms:
            document_frequency[term] += 1
            channels[term].add(_fold(row.get("channel") or key))
            holders[term].add(key)
    if not videos:
        return 0
    cap = max(min_videos, int(max_share * videos))
    kept = {
        term
        for term, count in document_frequency.items()
        if min_videos <= count <= cap
        and len(channels[term]) >= min_channels
        and (
            periods is None
            or _bursty(
                holders[term],
                periods,
                min_period_videos=min_period_videos,
                ratio=burst_ratio,
            )
        )
    }
    for key, terms in candidates.items():
        usable = {term for term in terms if term in kept}
        # A word that only ever appears inside a kept phrase adds nothing.
        for phrase in [term for term in usable if " " in term]:
            for word in phrase.split():
                if (
                    word in usable
                    and document_frequency[phrase] >= 0.8 * document_frequency[word]
                ):
                    usable.discard(word)
        ordered = sorted(usable, key=lambda term: (document_frequency[term], term))
        rows[key]["titleTerms"] = [term.title() for term in ordered[:MAX_TERMS_PER_TITLE]]
    return len(kept)


def _channel_shares(agg, channel_of):
    shares = defaultdict(float)
    for contributor in agg["contributors"].values():
        shares[_fold(channel_of(contributor["key"]))] += contributor["minutes"]
    total = sum(shares.values())
    return {channel: minutes / total for channel, minutes in shares.items()} if total else {}


def _similarity(left, right):
    """Share of viewing the two subjects have in the same channels (0 to 1)."""
    return sum(min(share, right.get(channel, 0.0)) for channel, share in left.items())


def group_related_terms(aggs, channel_of, *, threshold, max_members):
    """Group one period's title-term subjects that the same channels carry.

    ``aggs`` maps a subject id to that period's aggregate. Two subjects are
    related when their viewing is spread over the same channels in the same
    proportions, so videos about Bitcoin and videos about Ethereum from the
    same few creators group, while two subjects that merely share a creator do
    not. Returns ``[(head_id, [member_ids])]``, largest subject first; only
    groups with at least one member are returned.
    """
    ordered = sorted(aggs, key=lambda sid: (-aggs[sid]["minutes"], str(sid)))
    shares = {sid: _channel_shares(aggs[sid], channel_of) for sid in ordered}
    groups = []
    for sid in ordered:
        for group in groups:
            if (
                len(group) <= max_members
                and _similarity(shares[sid], shares[group[0]]) >= threshold
            ):
                group.append(sid)
                break
        else:
            groups.append([sid])
    return [(group[0], group[1:]) for group in groups if len(group) > 1]
