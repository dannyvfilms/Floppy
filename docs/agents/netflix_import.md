# Netflix viewing-history import

Covers the Netflix importer and its review page. Read this before changing the
modules below or the `NetflixPendingRow` model.

| Module | Job |
|---|---|
| `src/integrations/imports/netflix_export.py` | Reads the file: encoding, headers, dates, labels, trailers |
| `src/integrations/imports/netflix.py` | Matches one row to a title and records it |
| `src/integrations/netflix_settle.py` | Looks at a whole show at once, records what its episode names prove, suggests the rest |
| `src/integrations/netflix_triage.py` | Groups, previews and records what the review page sends |

The goal is that a person rarely sees the review page. Prefer teaching the
importer to settle a case over adding a control to the page.

## What the input is

Netflix's "viewing activity" export is a two-column CSV in the account's
local language — `Title,Date` (German: `Titel,Datum`). There is no media
type, no provider IDs, and no season/episode columns: episodes encode both
in the title text. A German export looks like:

```csv
Title,Date
Arrival,11/20/26
Weeds – Kleine Deals unter Nachbarn: Staffel 8: Es ist Zeit: Teil 2,10/7/18
Some Show: Miniserie: Folge 3,10/7/18
 ,10/7/18
```

An English export uses the same shape with `Season` / `Episode` /
`Limited Series` / `Part`:

```csv
Title,Date
Arrival,11/20/26
Weeds: Season 8: It's Time: Part 2,10/7/18
Disenchantment: Part 5: Goodbye Bean,11/20/26
Some Show: Limited Series: Episode 3,11/20/26
```

The last German shape is common: Netflix writes a blank title when it has no
name for the entry (usually a kids' show or an unlicensed title).

## Decoding and dates

`_decode_csv` reads UTF-8 with BOM tolerance and falls back to Latin-1, so
non-UTF-8 exports (older Windows exports) do not crash the import.
`_normalize_rows` maps the localized headers onto `Title`/`Date`.

Dates are `M/D/YY` or `D/M/YY` depending on the account locale. Because a
single-digit date like `10/7/18` is ambiguous, `_detect_date_layout` scans
the whole file: any first component above 12 means `D/M/Y`, any second
component above 12 means `M/D/Y`, and an all-ambiguous file defaults to
`M/D/Y` when the header is English and `D/M/Y` otherwise. Two-digit years roll
at 70. The file is newest first, so an unreadable date between two rows of the
same day takes that day. Any other row whose date does not parse is parked with
its raw date kept in `raw_date`. Trailers and hook clips are skipped and counted.

## Media type and S/E from the title

`_split_title` is a label heuristic for English, German, French, Spanish,
Portuguese, Italian, Dutch, Swedish, Danish, Norwegian, Finnish and Polish
(Netflix localizes the markers with the UI, so two languages can occur in one
account's history — a single German file in testing contained 22 English
`Season` rows):

- `Staffel N`/`Season N`, `Folge K`/`Episode K` or a `Miniserie` /
  `Limited Series` segment → TV; the series name is the text before the
  first labelled segment, so a show whose own name contains a colon keeps
  it (`Tour de France: Unchained: Season 3: …` queries
  `Tour de France: Unchained`), and the labels supply the coordinates.
  `Miniserie`/`Limited Series` rows have no season label and are recorded
  in season 1.
- A standalone `Part N`/`Teil N` or `Volume N` segment directly after the
  series name names a season (`Disenchantment: Part 5: Goodbye Bean` → S5,
  `Love, Death & Robots: Volume 3: Jibaro` → S3); the row needs at least
  one more segment, so a two-part movie title stays a movie.
- `Part N`/`Teil N` *after* a known season names a part of one episode
  (`Weeds: Season 8: It's Time: Part 2`) and is ignored — never an episode
  number.
- A limited series that labels its episodes `Part 1` … `Part N`
  (`Wild Wild Country: Limited Series: Part 6`) carries the episode number
  there, in season 1.
- Dash-form parts (`Die Tribute von Panam - Teil 3: Vögel`) are movie
  titles and stay movies.
- anything without a marker is a movie.

A TV row without a season and without an episode number cannot be recorded
and goes to the review page, pre-filled with whatever was parsed. A row
that has an episode number but no season is still resolvable: see
`resolve_row` below.

## Resolution and idempotency

Every row is resolved through `NetflixResolver.resolve_row` on top of the
TMDB title search (the same path TV Time's import uses, via
`TraktMetadataResolverMixin`) — there are no provider IDs in the file to
lean on. `NetflixResolver` is a thin subclass: it carries no
`external_reference_integration`, so every lookup is a plain title search,
and it adds `search_results` (the review page's pick list), `resolve_row`
and `record_play`.

A row resolves when the title search has exactly one exact normalized-title
match. Netflix's country note (`The Office (U.S.)`) is dropped from the search,
the export's own language is tried after the instance's, and titles released
after the day they were watched are left out. Otherwise six non-guessing
shortcuts apply, each requiring a unique
hit; anything ambiguous stays pending:

- **Known season filters same-title shows.** Netflix exports several shows
  under one name (two shows named `The Rookie`). When the row carries a
  season, only candidates that actually have that season (TMDB `related.seasons`)
  survive; a single survivor resolves the row.
- **Part-suffix continuation.** TMDB keeps a movie's part label that Netflix
  drops (`Mission: Impossible - Dead Reckoning` is listed as `… Dead
  Reckoning Part One`). A movie row with no exact match resolves when
  exactly one result continues the title with nothing but a
  `Part N`/`Teil N` label.
- **Season by episode number.** A series row with an episode number but no
  season (`Delicious in Dungeon: Episode 12`) resolves when exactly one of
  the show's seasons carries that many episodes; with several candidates the
  row's episode title (when it has one) must additionally match exactly one
  season's episode name.
- **Number the provider does not carry.** Netflix invents season numbers
  that TMDB does not list (`Fullmetal Alchemist: Brotherhood: Part 2: …`
  against a single-season TMDB show). When the row's numbered season is
  absent from the show's `related.seasons`, the episode title must name
  exactly one episode across the whole show, and the row takes that
  episode's real season.
- **Unlabelled anthology episode.** Anthology docuseries export their parts
  as `Show: Part title` without season or episode labels. A colon-titled row
  no movie search can find may resolve when the title before the last
  segment matches TV show(s) exactly and the last segment names exactly one
  episode across all of the candidates' seasons — which is what also
  disambiguates shows that share a name (two shows named `The Americans`,
  one of which has the episode).
- **Named-season chain.** Anime and docuseries name their seasons instead
  of numbering them (`Food Wars!: Shokugeki no Soma: The Second Plate:
  Pomp & Circumstance`), which the title split reads as a movie and no
  movie search can find. For a movie-classified row with three or more
  colon segments, every split `show / named season / episode tail` is tried
  (longest show prefix first): the show must be a unique exact title match,
  the season name a unique match among the show's named TMDB seasons, and
  the episode tail an exact — or the clearly best fuzzy (`SequenceMatcher`
  ratio ≥ `FUZZY_EPISODE_THRESHOLD`, beating the runner-up by
  `FUZZY_EPISODE_MARGIN`, both module constants in
  `integrations/imports/netflix.py`) — match within that one season. The
  fuzzy bar is the only calibrated match in the importer; it is scoped to
  a season the other two steps already pinned down exactly. A split whose
  show and season are unique but whose episode does not qualify keeps the
  season pre-filled on the review page instead of guessing.

All searches and show/season lookups are memoized per import run.

`record_play` writes one `Movie` row (status `COMPLETED`, `progress=1`) or
one `Episode` row per watch, with `TV`/`Season` rows created on demand, and
re-verifies the episode against the TMDB season before writing. A
re-record of the same `(item, day)` is a no-op, which is what makes
re-importing the same file safe: plays are additive and idempotent, so the
import mode is accepted but never acted on (the `youtube_takeout`
precedent). There is deliberately no `to_delete`/bulk machinery.

### Episode title matching

Many rows carry the season and the episode title but no number (`Weeds:
Season 8: It's Time`). For those, `match_episode_number` compares the row's
trailing episode title (labels and a trailing `: Part N`/`: Teil N`
stripped by `_episode_title`) against the season's episode names from the
same TMDB season lookup — normalized to alphanumerics, so case and
punctuation never block a match. A unique hit is recorded; when no name
fits exactly, the clearly best fuzzy match (the same `SequenceMatcher`
gate as the named-season chain) is recorded too — `Stromberg: Staffel 2:
Männerfreundschaften` matches TMDB's `Männerfreundschaft`. Zero or
ambiguous hits stay pending with the season pre-filled.

Netflix exports mix languages while `TMDB_LANG` is one language per
instance, so an exact match gets one extra chance in English (when the
configured language is not English): the configured language always
decides first, and the English fallback is fetched only when the
configured one does not name the target at all. Under `TMDB_LANG=de` a
German row (`Der Tatortreiniger: Season 1: Nicht über mein Sofa`) matches
on the primary language, and an English row of the same show matches via
the fallback. The fallback applies to every exact-match path
(`match_episode_number`, the unlabelled and named-season chains,
`_seasons_for_episode`); it never feeds the fuzzy match, and a name that
is ambiguous in the configured language is not re-checked in English.

## Provenance and undo

The importer stamps every row it **creates** with the ambient
`ImportRun` (`import_progress.tracking` threads the id, exactly like the
shared bulk importers): new `Movie`/`TV`/`Season`/`Episode` rows via
`import_run`, and parked `NetflixPendingRow`s the same way. Existing rows
are never re-tagged, so re-imports keep the original provenance. Plays
recorded later on the review page are stamped with the **row's**
`import_run_id` (`netflix_triage.record_row` passes it to the resolver), so
undoing a run also removes the plays its unresolved rows produced.

Two undo paths, both keyed on those stamps:

- **Per-run** (`rollback_import_run`, "Recent Import Runs"): the generic
  loop deletes the run's tagged `Movie`/`TV`/`Season` rows (deleting a
  `TV` cascades to its seasons and episodes — the same semantics the Trakt
  rollback has since #579, so a show the run created disappears with it),
  and a Netflix branch additionally deletes the run's tagged `Episode`
  rows (via the `bulk_media_delete` context, so the usual post-delete
  cleanup runs) and its `NetflixPendingRow`s. The message reports the
  counts. `Episode` stays excluded from the generic loop for other
  sources.
- **All of a source** (Data Management, `bulk_delete_by_import_source`):
  works from the same stamps — `_import_source_media_summary` lists the
  run's movie/tv/season counts under `netflix`, and deleting them cascades
  as above. `ImportRun` rows that are left with zero rows are swept away,
  taking any remaining pending rows with them.

Rows written before the stamping existed carry no `import_run` and are
deliberately not back-filled: their plays are not distinguishable from
other sources' plays, and deleting untagged rows would risk unrelated
history. On the test deployment the DB is rebuilt and re-imported after
the fix.

## The pending rows

Rows the importer cannot resolve — no unique TMDB title match, an
unparseable date, or a series row missing S/E — are saved as
`NetflixPendingRow` instead of dropped. The model is per-user, keyed
`one_pending_netflix_row` on `(user, title, watched_at)` **while pending**,
so re-imports stay quiet. It holds the parsed media type and S/E so the
review page can pre-fill them.

A parked row also keeps why it was parked (`reason`), the series name parsed
from its title (`series_key`), the TMDB results the search offered
(`candidates`) and the likely title (`suggestion`).

A title a person already matched or skipped is remembered: importing a newer
export that contains it does not ask again.

## Settling whole shows

After the rows are read, `settle` looks at each group the review page would
show. One row rarely tells two shows of the same name apart; several episode
names together usually do.

- A show with exactly this title is recorded when it is the only one carrying
  at least one of the distinctive episode names.
- A show with another title (`The Great British Baking Show` on TMDB is `The
  Great British Bake Off`) needs two of the names, at least half of them, and
  no rival.
- Names such as `Episode 3` or `Pilot` prove nothing.
- Everything else stores a `suggestion` and waits: the only show or film of
  that name, the show the person already tracks, or the one title of that name
  that Netflix streams today. A suggestion is never recorded by itself.

When TMDB is unreachable the rows are parked with the reason `provider` and
`retry_netflix_pending` runs again after 30 minutes, three times at most.

## The review page

The page is `frontend/ui/NetflixTriage.jsx`, on web through
`/import/netflix/triage…` and in the apps through `/api/v1/imports/netflix/…`.

- One row per show or title. "Likely matches" can be added together; "Needs
  your pick" opens a search for the title.
- Choosing a title previews every play against it without writing. Only plays
  that still need an episode or a date are asked about; plays left empty stay.
- At most 100 plays are recorded per request, through `record_play`, stamped
  with the run that parked them.
- Skipped plays can be undone from the message or from History, which lists the
  latest 100 reviewed plays.
- "Match again" queues `retry_netflix_pending`, which re-runs every pending row
  and settles whole shows again.

## Deliberate boundaries

- Only the languages above have markers. Rows from any other Netflix locale
  land on the review page instead of being parsed.
- `Teil N`/`Part N` is never an episode number; as a standalone segment it
  is a season only when it follows the series name and another segment.
- Localized episode titles that have no exact TMDB name get the clearly
  best fuzzy match (the named-season chain's gate) inside the row's
  season; anything below that bar stays pending. The shortcuts above
  otherwise only ever resolve a row that exactly one candidate can hold —
  the importer never guesses between candidates, and never picks the
  most popular one. The watch date only rules out titles that did not exist
  yet; it never chooses between two that did.
- A title with no unique TMDB match stays pending until a human picks one.
- Rows whose episode TMDB does not know stay pending; those are provider
  data gaps, not importer failures. A numbered season TMDB does not carry
  resolves only when the episode name names exactly one episode across the
  whole show (the part-number shortcut above) — e.g. under
  `TMDB_LANG=de`, `Neon Genesis Evangelion: Seele, the Seat of the Soul`
  stays pending because TMDB's names (`Seele – Thron der Seelen`, English
  `Weaving a Story 1`) are no close match.

## Tests

`src/integrations/tests/imports/test_netflix.py` covers the title/date
heuristics (including the English markers, `Part`/`Teil`/`Volume`
semantics, colon show names, `_episode_title`), movie and episode
recording (including title matching and `Part`-as-season rows), the
`resolve_row` shortcuts (season narrowing, part continuation, season-by-
episode, missing-number fallback, unlabelled anthology episode including
same-title show disambiguation, named-season chain, and the ambiguity
cases that must stay pending), the pending paths, re-import
idempotency, the review endpoints, the import-run
provenance (stamping of new movie/show/episode/pending rows, no re-tagging
on re-import, and the review-page resolve stamping plays with the row's
run), the Celery task wiring (import and the pending-row retry), and the
TMDB precondition. `test_netflix_settle.py` covers the file languages, dates,
settling, suggestions and remembered decisions; `test_netflix_triage.py` covers
the review rules. The undo paths live in `src/users/tests/views/test_rollback_import_run.py` (the Netflix
branch: plays under pre-existing shows, the cascade of run-created shows,
other sources keeping episode history) and
`src/users/tests/views/test_bulk_delete_by_import_source.py` (tagged rows
listed under their source, TV delete cascading to episode plays). The
retry run's activity-feed visibility lives in
`src/users/tests/test_import_task_visibility.py` (Netflix import and retry
rows on the Netflix provider tab and in the general activity feed).
