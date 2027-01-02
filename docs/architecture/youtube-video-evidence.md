# YouTube video evidence

What Floppy knows about a YouTube video, where each fact comes from, and how
other code may use it.

## Sources and cost

| Source | Gives | Cost | Limits |
| --- | --- | --- | --- |
| Public watch page | Game tag, length, live or replay, category, creator keywords, channel id, publish date | One request per video | Undocumented and can change. Rate limits pause every lookup. |
| Shorts player | Game name and year for a Short, with no YouTube game id | One more request, only for videos of 190 seconds or less with no game on the watch page | Undocumented |
| YouTube Data API `videos.list` (optional, needs a person's key) | Topic categories, default languages | 1 quota unit per 50 videos, of 10,000 a day | No game field. Stored for at most 30 days, refreshed at 20. |

No API key is required. Floppy does not read transcripts, download video or use
AI to name a game. A channel or a title alone is never game evidence.

The tag backfill looks up 20 videos every 30 minutes. The runtime backfill
chains batches of 40 until it runs out of work or YouTube asks it to pause.
A one-off recheck of saved "not found" rows (migration 0277) uses the tag
backfill's spare places, after videos never looked up.

The watch page names a game in a "Game" row under "Video details" (older pages:
a section with a Gaming icon). The row is matched by its English label, so the
page is requested in English. The name is YouTube's own and can be a spin-off
or a different edition from what the video shows. YouTube can also change it,
and gives one title more than one id.

## What is stored

`VideoGameTag` holds one row per shared video, and `YouTubeApiMetadata` holds
the Data API answer. Neither holds a viewer's choice.

| Field | Meaning |
| --- | --- |
| `status` | `found`; `not_found` (the page was read and listed no game); `unavailable` (no usable page, retried after 6 hours, at most 5 times) |
| `game_signals` | Every game the video's own panel listed, in page order, up to 10 |
| `game_title`, `game_id`, `release_year` | The first listed game, in YouTube's words. Not a Floppy game. |
| `runtime_seconds` | Empty: not known yet. `0`: YouTube gave none. Independent of `status`. |
| `content_format` | `regular`, `live`, `archive`, `unknown` or empty |
| `category_id`, `channel_id`, `published_on` | Stated by the page; empty when it was silent |
| `checked_at`, `metadata_checked_at`, `failures` | When it was read, and how many attempts failed |

## Rules

- A page that names another video, in its player response or as its current
  video, is `unavailable`. Nothing on it is used.
- A sign-in or "confirm you're not a bot" page with no game is `unavailable`,
  not `not_found`. Floppy does not try to get past it.
- Games shown in related or recommended videos are ignored.
- A later, thinner answer never erases a known game, length, format or
  metadata value.
- A person's link or unlink (`VideoGameLink`) always wins over a tag.

## Using the evidence

- Turn a tag into a Floppy game with
  `video_game_associations.resolve_tag_game`. It returns `ambiguous` when the
  video lists more than one game, and never creates a game.
- Only explicit tags are inference evidence
  (`youtube_game_inference`). An inferred link is not evidence for another.
- To fetch, go through `youtube_game.refresh_due_item`. It shares one per-video
  lock and one provider cooldown, so a new queue does not repeat a request.
