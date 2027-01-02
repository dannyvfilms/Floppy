# Browser page cache: how it was designed

`page-cache.md` is the rule to follow. This document explains why the rule looks the way it does: the concepts, how
Floppy loads a page, where a visit spends its time, and the approaches that were weighed. Read it before proposing
a different cache, because several obvious ideas are here with the reason they were set aside.

**About the numbers.** The timings were taken when the page cache was designed and built, on a synthetic library of
5,000 entries and a fast development machine. They are kept because they drove the choice. They are not updated,
so read them for their proportions, not as the current speed of any page. Claims are marked **[measured]**
(benchmark), **[code]** (read in the source) or **[idea]** (not built or tested).

1. [Concepts](#1-concepts)
2. [How Floppy loads a page](#2-how-floppy-loads-a-page)
3. [Where the time goes](#3-where-the-time-goes)
4. [Approaches](#4-approaches)
5. [Measured after building](#5-measured-after-building)

## 1. Concepts

### `no-store` and `no-cache`: the difference

Both are instructions the server sends with a page, in the `Cache-Control` header. The names mislead:
**`no-cache` does keep a copy.**

| | `no-store` (before) | `no-cache` (now) |
|---|---|---|
| Meaning | Do not keep a copy | Keep a copy, but ask me before using it |
| Next visit | Downloads the whole page again | Asks "is my copy still good?" |
| If nothing changed | Full download anyway | Tiny "not changed" reply (304), uses its copy |
| If something changed | Full download | Full download |
| Works with an ETag | No: there is no copy to compare | Yes: the ETag is how it asks |
| Back button | Asks the server | **May show the copy without asking**, so it has its own fix (`page-cache.md`, "Back and Forward") |

```mermaid
flowchart LR
    A[Return to Movies] --> B{Header on the saved visit}
    B -->|no-store| C[No copy kept] --> D[Download the full page]
    B -->|no-cache| E[Copy kept] --> F{Ask: still good?}
    F -->|Yes| G[Use the copy, no download]
    F -->|No| D
```

`private`, sent next to `no-cache`, means only your own browser may keep the copy, not a shared proxy.

### What an ETag is

An ETag is a **version number for a page**. The browser keeps the page and its number, and sends the
number with its next request: "Give me Movies. I have version 5."

It does not have to be a real number that someone counts up. A common choice is a **hash**: a short fingerprint
calculated from the page itself. Same page, same hash; if anything changes, the hash changes too. **This is what Floppy
uses**, because there are no versions to keep track of. The examples below say "version 5" only because it is
easier to read.

```mermaid
flowchart TD
    A[You open Movies again] --> B["Browser asks: I have version 5, is it still the latest?"]
    B --> C{Has anything changed?}
    C -->|No| D["Server: keep yours (a tiny reply)"]
    C -->|Yes| E["Server: here is version 6 (the full page)"]
    D --> F[Browser shows its saved copy]
    E --> G[Browser shows and saves the new page]
```

It is **one request with one reply**. Django answers with either "not changed" or the new page itself, so
there is no second trip and Django never works twice.

The old cache **never asked**, so it kept showing old pages. An ETag asks every time. The first two
approaches in section 4 differ only in **how Django gets the number**.

### Other words used here

| Word | Meaning |
|---|---|
| ETag | A version label the server puts on a reply |
| 304 Not Modified | "Your copy is still good", sent without a body |
| `no-store` | Keep no copy |
| `no-cache` | Keep a copy, but ask before using it |
| Stamp | A small per-user marker that moves when data changes |
| Fragment | A piece of HTML added to a page that is already open |
| Island | A React part inside a Django page |
| `cache-buster` | htmx URL parameter: the target element's ID, or `true` |

## 2. How Floppy loads a page

**In short:** every click builds the full page again, and before the page cache it downloaded it again too. On
simulated slow 4G, a return visit took 0.6 to 1.1 s, and 18% to 43% of that was the download (section 3). Most
tabs make no API call on load, so the page itself is what had to be saved.

Floppy on the web is a **hybrid**: it fetches its content through two very different approaches.

- **The server builds the page (Django).** You click Movies, and the server sends a complete HTML page: menu,
  filters, cards, and the data for the interactive parts, all in one block. The browser mostly has to display it.
- **The browser asks for data (REST APIs).** A page is already open, and it asks the server for one piece of data,
  for example one shelf on Home. The reply is only data (JSON), and the browser turns it into something you see.

The difference matters for caching. With the first approach, one changed rating means the whole page is out of
date. With the second, only the reply that holds the rating is. **Most tabs use only the first approach when they
open**, so that is where the page cache works.

Side by side:

| | Django pages | REST APIs |
|---|---|---|
| Returns | A full HTML page, with the data for its React parts inside | JSON only |
| When | Every sidebar click | After the page loads, for some parts |
| Used on load by | **Every tab** | Mainly Home's lower shelves; two small calls on Statistics |
| Size | 21 to 100 KB | About 6 KB per Home shelf |
| Example | `/medialist/anime?status=All` | `/api/v1/home/row/1/?offset=0&limit=14` |

Django pages are **not pre-computed**: Django builds the page again on each visit. Only some of the
data behind it is kept on the server, for example 60 seconds for the media list.

**Building the page is fast; sending it over a slow network is the slow part.** Making the ETag is fast too.
This is what was measured for Movies:

| Step | Time |
|---|---|
| Django builds the page | about 50 ms |
| Django hashes it to make the ETag | 8 ms |
| The network carries it, on slow 4G | about 400 ms (150 ms round trip, 250 ms download) |

**So it is not worth storing the finished page on the server, but it is worth not sending it again.** Storing it
would save about 50 ms, and Floppy would have to know exactly when each stored page is out of date. Not sending it
saves about 250 ms, and needs no such tracking: Django builds the current page, and sends it only if it changed.

These times are from a fast development machine. A small server takes longer to build the page, which was not
measured. If it is much slower, the fallback in 4.2 avoids the building too.

### Example: opening Movies

1. The browser asks for `/medialist/movie`.
2. Django reads the library and builds one page: menu, search box, filters, cards and their data.
3. React reads the data from inside the page and draws the interactive parts. It makes no API call.

So caching only the REST APIs would do nothing for Movies.

```mermaid
sequenceDiagram
    actor You
    participant B as Browser
    participant D as Django
    participant DB as Database and server cache
    You->>B: Click Movies
    B->>D: GET /medialist/movie
    D->>DB: Read library, settings, filters
    DB-->>D: First 32 titles
    D->>D: Build the whole page
    D-->>B: HTML with cards and their data
    B->>B: React draws the interactive parts
    B-->>You: Movies is visible
    Note over B,D: Click Movies again later: every step repeats. With the page cache, only the download is skipped.
```

### Long lists: how more items are loaded

Django always sends the first items. What follows depends on the page. [code]

| Where | Loading more | Format |
|---|---|---|
| Libraries (Movies, TV, Anime...), Collection, your lists | Django, through htmx | HTML fragment |
| Home shelves | REST `/api/v1/home/row/<id>/` | JSON |
| History | Django's own History address | JSON |

**Libraries.** The last card tells htmx to fetch the next page when it is almost on screen.
Full page and fragment share the path `/medialist/movie`; Django picks one from htmx's request header.

```mermaid
sequenceDiagram
    actor You
    participant B as Browser (htmx)
    participant D as Django
    You->>B: Open Movies
    B->>D: GET /medialist/movie
    D-->>B: Full page, titles 1 to 32
    You->>B: Scroll near the last card
    B->>D: GET /medialist/movie?page=2 (HX-Request header)
    D-->>B: HTML fragment, titles 33 to 64
    B->>B: Add the cards below the others
    Note over B,D: The new last card asks for page 3, and so on.
```

**Home.** The page brings the first shelves. The browser asks for the others over REST, and for more
items when you scroll a shelf sideways.

```mermaid
sequenceDiagram
    actor You
    participant B as Browser (React)
    participant D as Django page
    participant A as REST API
    You->>B: Open Home
    B->>D: GET /
    D-->>B: Page with the first shelves
    par Remaining shelves, a few at a time
        B->>A: GET /api/v1/home/row/2/
        A-->>B: JSON
    and
        B->>A: GET /api/v1/home/row/3/
        A-->>B: JSON
    end
    You->>B: Scroll a shelf sideways
    B->>A: GET /api/v1/home/row/2/?offset=14&limit=14
    A-->>B: JSON, next 14 items
```

What this means for caching:

- An ETag on the first page speeds up opening a tab, not scrolling. Each fragment needs its own.
- Returning to Movies starts again at title 32, even if you had scrolled to 200.
- A full page and a fragment must never be swapped, or you get cards with no menu. htmx's
  `cache-buster` parameter helps keep them apart.
- A change while you scroll can make a title appear twice or be skipped. The page cache does not change that.
- **The page cache covers the full page only,** not the cards loaded while scrolling.

### What is kept, and where

| Layer | Rule | Where |
|---|---|---|
| Full HTML pages | `private, no-cache` and an ETag: kept, checked before each use | `PageEtagMiddleware` in `src/app/middleware.py` |
| Other HTML (fragments, errors, secret pages) | `no-store`: the browser keeps nothing | Same middleware |
| Some views | Their own `never_cache` or `no-store` | pop-ups, playback, metadata API |
| Back / Forward | Reload when the copy was used without asking; htmx page history off | `src/templates/_back_reload.html`, `src/templates/base.html` |
| Service worker | Static files only | `src/static/js/serviceworker.js` |
| Static files | 30 days, immutable | `nginx.conf` |
| Images | 5 minutes to 1 year, by source | `image_cache.py`, `cover_views.py`, `cover_proxy_views.py` |
| Server side | Media list and Home results, 60 s, cleared on edits | `src/app/cache_utils.py` |

The server cache saves server work. It does not save the network trip or the download.

### Why page IDs are random

React parts find their data by ID. Django writes both halves into the same page:

```html
<script id="sidebar-3eeef7ec" type="application/json">{"userId": "1"}</script>
<div data-props-id="sidebar-3eeef7ec"></div>
```

The IDs have to be unique on the page, also after a fragment is added to a page that is already open. Random is
the easy way to get that. The side effect: two identical visits give different HTML. This only matters for the
ETag from a hash of the page (4.1), which cuts these IDs out before hashing.

### Why Django pages are harder to cache

- **Everything is in one block.** One changed rating makes the whole page out of date, menu included.
  With REST, only the reply that holds the rating would change.
- **A page depends on many things:** tracking, settings, tags, lists, artwork, date, app version, login.
  Miss one, and the page is stale.
- **It holds one-time content:** messages, security tokens and action IDs.

## 3. Where the time goes

Before choosing what to cache, we measured where a visit spends its time. **This is what guided us:** on a return
visit, the download is the largest part that can be avoided without risking old data. So that is where the page cache works.

The tests used **"slow 4G"**, the default phone profile of Google's Lighthouse, which
[represents](https://github.com/GoogleChrome/lighthouse/blob/main/docs/throttling.md) roughly the slowest quarter of 4G
connections: slow, but realistic. Faster connections gain less (see the table by speed).

**Real gains can differ.** By default, images come straight from providers such as TMDB, while the page comes from your
own server, which may be on a slower line. The simulation gives both the same speed. A slow server line means a longer
page download, so skipping it saves more; a long delay to the server means the gain is smaller.

### What each tab cost before the page cache

Slow 4G simulation (150 ms round trip, 1.6 Mbps, CPU 4x slower), 5,000 synthetic entries,
median of 4 loads. [measured]

| Tab | HTML | API calls on return | Return visit | First visit, empty browser cache |
|---|---|---|---|---|
| Home | 39 KB | 5 home rows, 1 watch-together | 0.82 s | 3.8 s |
| Movies / TV | 49 KB | none | 0.85 s | 5.3 s |
| History | 56 KB | none | not comparable | not comparable |
| Statistics | 100 KB | cache-status, talent fragment | 1.12 s | 6.3 s |
| Calendar | 28 KB | none | 0.67 s | 8.0 s |
| Collection | 38 KB | none | 0.80 s | 5.0 s |
| Lists | 26 KB | none | 0.66 s | 3.3 s |
| Discover | 21 KB | none | 0.58 s | 3.5 s |

Limits: fast development machine as server, and "first visit" means a completely empty browser cache. Once one tab has loaded, the
others reuse most scripts.

**This table loads each tab as a full page.** In daily use you click the sidebar, and htmx fetches the same page in
the background, under its own address (`?org.htmx.cache-buster=true`). The browser caches those requests the same
way. Sidebar clicks were measured after building (section 5).

### Return visits: where the time goes

![Returning to a tab: wait, download and draw time per tab](page-cache-design/chart-return-visit.svg)

- **Blue and orange are both network time.** Blue is the trip there and back, plus Django's work.
  Orange is receiving the page.
- **Orange (network download) is what an ETag removes.** Statistics gains most, then Movies.
- **Green (drawing) is the largest part** on every tab except Statistics. No page cache removes it.
- **Blue** hides Django's own time: about 0.06 s for Movies on a fast development machine. A slower server
  would make blue longer.

**Drawing is outside what a page cache can do.** It is the time the browser needs to turn the page into what you see:
reading the HTML, running the scripts, building the interactive parts. For Movies that is 0.45 s of a 0.85 s visit,
more than the round trip and the download together. A page cache cannot shorten it: the browser draws a saved page
just as it draws a new one. Making it faster is front-end work, separate from caching, and probably where the next
large gain is.

Two cautions about the number. The test slows the processor four times to imitate a cheap phone, so on a recent
device drawing takes less. And it was measured on full page loads. Whole sidebar clicks were timed after building
(section 5): drawing took 0.18 to 0.59 s there, so it stays the largest part on Movies, TV and Home.

### What skipping the download would save

If the browser can skip the download, the gain is the download's share of the total time.

By tab, on simulated slow 4G (1.6 Mbps), from the measured parts above: Statistics 43%, Movies 29%, Home 24%,
Collection 24%, Calendar 22%, Lists 20%, Discover 18%.

By speed, for Movies. Only the 1.6 Mbps row uses measured parts; the others are calculated from it, with the
same round trip (0.15 s) and drawing time:

| Speed | Download removed | Return visit faster by |
|---|---|---|
| 0.4 Mbps | 0.99 s | 62% |
| 1.6 Mbps (slow 4G) | 0.25 s | 29% |
| 5 Mbps | 0.08 s | 12% |
| 10 Mbps | 0.04 s | 6% |
| 50 Mbps | 0.01 s | 1% |

A long round trip lowers the percentage, because the browser still has to ask the server. If the network has plenty of
speed but a long delay (a VPN, for example), the gain is small.

### First visits: what is downloaded

![First visit: images, scripts and other downloads per tab](page-cache-design/chart-first-visit.svg)

- **Images dominate** on Home, Calendar, Movies and Statistics. Page caching does not touch them.
- Scripts are a one-time cost of about 0.4 MB, mostly shared between tabs.

### Which parts of Floppy are worth caching

The verdicts say what was built.

| # | Item | Gain | Risk | Verdict |
|---|---|---|---|---|
| 1 | Sidebar tab HTML | High: every tab needs it | Medium | **Included**, except Calendar (it shows a secret) |
| 2 | Home row API (6 KB each) | Low with ETag: each shelf takes about 0.25 s and would still need the 0.15 s round trip; higher with a timed cache | Medium: artwork and Up Next change on their own | **Not included.** Home's page is; its shelves loaded afterwards are still downloaded each time |
| 3 | Title detail pages | Probably high, not measured | Low with a hash: Django still builds the current page | **Included** |
| 4 | A faster Back button | High: it is a full reload | High: old pages come back with changed widgets | Separate work; the page cache only keeps it correct. Side effect: the reload after Back skips the download when nothing changed |
| 5 | Images | Little left on return; large on first visit | Low | Reduce size or number instead |
| 6 | Scripts and CSS | None left; already cached | - | Skip |
| 7 | Pop-ups, forms | Low | High: this is where the Safari bugs were | Do not cache |
| 8 | Now Playing, imports, polling, sign-in, exports | None | High | Never cache. These are data replies, page pieces, files or account pages, which the rule does not touch |

## 4. Approaches

Caching is a complex topic. It can happen at many levels: in the database, on the server, in a proxy, in the
browser, or inside the page itself. It also takes many forms: keep a copy for a fixed time, keep it until something
changes, or keep it and ask each time. Each choice trades speed against the risk of showing old data.

**Old data is always a real problem,** as Floppy's own past shows (below). The usual answer is to clear the copy
when something changes, but then every change has to be caught, everywhere. Miss one, and people see old data again.
Clearing a cache correctly can become a bigger problem than the slowness it was meant to fix.

Section 3 guided us on where a cache is worth having: **the full pages Django sends**, on return visits. The REST replies
are small (about 6 KB each) and mostly used by Home, so they can wait.

We looked at the alternatives that could make sense for Floppy. This section describes each one, and explains why we
went for the **ETag from a hash of the page**: it removes the download, which is the part we can save, without having
to track what changed.

### Already tried, and rolled back

Floppy has cached in the browser before, with a service worker: a small script that answers requests from saved copies.

| When | What it did | What went wrong, or changed |
|---|---|---|
| Nov 2025, [`4885656a5`](https://github.com/dannyvfilms/Floppy/commit/4885656a5) | Saved Home and always showed the copy | Never refreshed, and not separated by account |
| Dec 2025, [`ceafd3146`](https://github.com/dannyvfilms/Floppy/commit/ceafd3146) | Stopped saving Home, but saved everything else pages load | No expiry, so page pieces and API replies went stale |
| Dec 2025, [`a6cc4f9e4`](https://github.com/dannyvfilms/Floppy/commit/a6cc4f9e4) | Stopped saving API replies | Page pieces were still saved |
| Feb 2026, [`c9204816e`](https://github.com/dannyvfilms/Floppy/commit/c9204816e) | Saves only static files, such as scripts and styles | Still the service worker's rule |
| Aug 2026, [PR #493](https://github.com/dannyvfilms/Floppy/pull/493) | Told browsers to keep no copy of any page | Fixed old pages on iPhone. The page cache replaced this rule |

All the versions that failed share one cause: they **never asked the server if the copy was still good**. An ETag adds
exactly that question.

### Overview

| | Approach | Movies, return visit | Faster by | What it removes | Can show old data | Effort | Verdict |
|---|---|---|---|---|---|---|---|
| 4.1 | **ETag from a hash of the page** | 0.60 s | 29% | The download | **No**, with the Back fix | Small | **Chosen** |
| 4.2 | ETag from a stamp | 0.60 s or less | 29% or more | The download and Django's work | If a change is missed | Medium | Fallback, if Django is slow |
| 4.3 | Timed cache (60 s) | 0.45 s | 47% | All network time, for 60 s | Up to 60 s | Medium | Optional, later |
| 4.4 | Saved page, then refresh | 0.45 s | 47% | All network time | Briefly | Large | No |
| 4.5 | Cache only the REST APIs | 0.85 s | 0% | Nothing on Movies, only Home's shelves | Depends | Small | No |

Before the page cache Movies took 0.85 s. Times are estimates from the slow 4G test, made before building. Measured results are in section 5.

![Returning to Movies before, with an ETag and with a timed cache](page-cache-design/chart-approaches.svg)

### 4.1 ETag from a hash of the page (chosen)

The browser keeps a copy of each page, and Django sends the page again only if it is different.

**One rule, for every full page, in one place.** A single piece of code (`NoStoreHtmlMiddleware`) used to tell the
browser to keep no copy of any page. `PageEtagMiddleware` replaced that rule with the ETag, instead of adding a
second rule next to it.

**How it works.** Django builds the page as before, then makes a hash (a short fingerprint) of the HTML. If
it matches the number from the browser, Django sends "not changed" instead of the page.

```mermaid
sequenceDiagram
    participant B as Browser
    participant D as Django
    B->>D: GET /medialist/movie, "I have version abc"
    D->>D: Build the whole page
    D->>D: Compute its version and compare
    alt Same version
        D-->>B: 304 Not Modified, no body
        B->>B: Use the saved page
    else Different
        D-->>B: 200, new page and version
    end
```

**What stays as it is**

- **Pieces of a page** (pop-ups, more cards while scrolling) are not kept. They are small, and some carry extra
  instructions for the page that the hash does not see.
- **Pages that ask for `no-store` themselves** keep it. Lists did, and was moved over to the shared rule.
- **Pages that can show a secret** are never saved on the device: Settings, account pages, Calendar and a few
  setup pages (`page-cache.md`, "What a page must do").

**Pros**

- **Cannot show old data when the browser asks.** Django builds the current page every time. The Back
  button does not ask, so it gets its own fix.
- **Fails safely.** If we forget to ignore a random ID on some page, that page is downloaded in full, as before:
  slower, never wrong.
- **No monitoring.** Nothing watches database writes, and no list of changes has to be maintained.
- **Most of the gain.** It removes the download: 0.25 s for Movies, 0.49 s for Statistics on slow 4G.
- **Opening a page still saves your sort or filter,** because Django runs as usual.
- **Small and reversible.** If a page causes trouble, that page alone can ask for `no-store`.
- **Not a dead end.** The stamp (4.2) can replace the hash later without changing the browser side.

**Cons**

- Django does its full work on every visit. A slow server stays slow.
- One round trip remains, so it is faster, not instant.
- One small change on the page downloads the whole page again.
- No help on first visits or with drawing time.

**Pitfalls**

| Pitfall | What to do |
|---|---|
| Random page IDs change on every load, so the hash never matches | Ignore them in the hash. The code finds them on the page itself (below), so there is no list to maintain |
| **Back can show the saved page without asking** [measured in Chrome] | Reload when arriving through Back (`page-cache.md`, "Back and Forward") |
| Ignoring too much hides a real change, and the page goes stale | Only two kinds of value are ignored, both recognised exactly. Title IDs, dates and numbers always count. Covered by tests |
| Making the IDs predictable instead | Do not: page 1 and page 2 of a list would both have `media-card-1`, and a card could show another title's data |
| Security tokens (CSRF) also change on every load | Leave them out, but add the CSRF cookie's own value to the hash |
| `watch_operation_id` identifies one watch action, and was random | Never ignore it. It is now calculated from the title's newest play, so it only changes when a play is recorded (`page-cache.md`, "Idempotency IDs on a stored page") |
| Hashing only the titles | Do not: a new rating, status or cover would be missed. It saves only a few milliseconds |
| Full page and htmx fragment share an address | Full pages only; htmx's `cache-buster` keeps the addresses apart |
| A saved reply would repeat one-time instructions to htmx (`HX-Trigger`) | A reply that carries such a header is never saved |
| A proxy in front drops the ETag | Check for a 304 in DevTools, from outside the network. Floppy's own nginx compresses pages, which makes the ETag a "weak" one; Django accepts those [code, not tested] |
| Saved pages on a shared browser | Logging out tells the browser to drop them. Back after logout shows the login page [measured] |
| Safari and the iOS PWA caused the original bug (#442) | Tested in WebKit, Safari's engine. Real Safari and the iPhone PWA were not tested |

Images are not a pitfall: the page holds only their addresses. The browser caches each image separately.

**What the hash ignores, and why that is safe.** Two kinds of value change on every visit. You never see them, and
they say nothing about your library:

| Value | What it is for | How the code recognises it | Why ignoring it is safe |
|---|---|---|---|
| Random IDs of page parts, such as `media-card-3eeef7ec` | Tells an interactive part where its data is, and a card's button where to open its pop-up | Every one of them is written in a `data-props-id="…"` attribute on the page, or named by a card in its own data (`cardUid`, on Home's shelves). The code collects those and ignores the same value wherever it ends a name | The saved page has both halves, with the same ID, so they still match |
| Security (CSRF) token | Proves that a form comes from Floppy | Each 64-character value is checked against the CSRF cookie. Only real tokens of that cookie are ignored | Every version is valid while the cookie stays the same. The cookie's value is in the hash, and Django replaces it at login, so a new login gives a new page |

So two pages that differ only in these values look and work the same, and the saved one can be used. Everything else
counts: a title, rating, status, date, cover address or setting that shows on the page changes the hash.

**Why not a list of ID names.** The first plan was a list (`media-card-`, `sidebar-`, and so on). Floppy has about 35
of them, and every new interactive part would add one. Reading them from the page needs no list. If a random value
is ever missed, that page is downloaded in full, as before: slower, never wrong.

**Cost of the hash.** 5,000 entries, fast development machine, 5 loads per tab, measured before building: [measured]

| Tab | Build and send | Hash the page |
|---|---|---|
| Home | 15 ms | 3 ms |
| Movies | 49 ms | 8 ms |
| TV | 65 ms | 8 ms |
| History | 64 ms | 13 ms |
| Statistics | 106 ms | 18 ms |
| Calendar | 25 ms | 3 ms |
| Collection | 46 ms | 7 ms |
| Lists | 22 ms | 3 ms |
| Discover | 11 ms | 2 ms |

Before ignoring these values, no tab ever gave the same hash twice.

#### Does an ETag work with a hybrid?

Yes. ETag works per URL, and it does not matter whether the URL returns HTML or JSON. The hybrid
does add costs:

- **Two places to get right.** On Home, the page and each shelf need their own ETag. They should use
  the same "last changed" stamp, or the page and its shelves can disagree.
- **Fewer matches.** Any change to the user's data makes the whole page download again.
- **More round trips on Home:** one for the page, then more for the shelves.

### 4.2 ETag from a stamp

Like the chosen approach, but Django checks a small "last changed" marker (the stamp) instead of building the page to compare it.

**Why not picked:** it needs a write watcher to invalidate the cache: something that notices every change in the database and updates the marker. If it misses one, people see old data. It stays the fallback if Django is slow on a real server.

**What a stamp is.** A small value the server keeps, which changes every time your data changes. Think of the "last
modified" date of a file: you can tell the file changed without opening it. Rate a film, and the stamp moves from
`abc` to `xyz`.

**How it works.** Django uses the stamp as the ETag. It reads the stamp first, and if it has not moved, it answers "not
changed" without building the page. With the hash (4.1), Django has to build the page to know.

```mermaid
sequenceDiagram
    participant B as Browser
    participant D as Django
    participant S as Stamp
    B->>D: GET /medialist/movie, "I have version abc"
    D->>S: Read the current stamp
    alt Still abc
        D-->>B: 304 Not Modified, page never built
        B->>B: Use the saved page
    else Now xyz
        D->>D: Build the page
        D-->>B: 200, new page with version xyz
    end
```

**Pros**

- Django skips building the page when nothing changed. Best choice for a slow server.
- Random page IDs do not matter.
- Floppy already does this for calendar and RSS feeds, and for checks on open title pages.

**Cons**

- **Can show old data** if any change does not move the stamp.
- Needs a write watcher, or every feature must report its changes.
- Same round trip as 4.1, so on a fast server it gains little more.

**Pitfalls**

- The existing stamp (`app.live_updates.live_stamp`) covers tracking, plays and ratings. It does not cover settings,
  lists, tags, artwork refreshed in the background, or the app version. All of them would have to move it.
- Bulk writes send no Django signal, and Floppy has about 135 of them. Catching every write reliably means watching
  every SQL statement (`connection.execute_wrapper`), not each feature by hand.
- Background jobs may move the stamp so often that it never helps. This has to be measured first.
- Opening a page can save a sort or filter; an early "not changed" skips that.
- The date, app version, user and login change a page without any write, so they must be part of the number.

**How it goes wrong.** One change that does not move the stamp is enough:

```mermaid
sequenceDiagram
    actor You
    participant B as Browser
    participant D as Django
    participant S as Stamp
    You->>D: Change a setting that affects Movies
    D->>D: Save and commit
    Note over D,S: Nothing moves the stamp. It is still abc.
    B->>D: GET /medialist/movie, "I have version abc"
    D->>S: Read the stamp: abc
    D-->>B: 304 Not Modified
    B-->>You: Old page
```

This is the same stale page as in 2025, with a different cause. The hash (4.1) cannot fail this way, because it looks
at the page itself.

**If we ever build it,** these choices keep it safe:

- **Ignore a short list of tables, instead of listing the ones to watch.** A new table is then watched by default.
  Forgetting to ignore one costs speed; forgetting to watch one would show old data.
- **Start with one stamp for the whole server.** A SQL statement does not say which user it affects. The cost: one
  person's edit refreshes everyone's pages.
- **Move the stamp only after the database commit,** and read it before building the page.
- **If the stamp cannot be read, build the page.**

### 4.3 Timed cache (60 seconds)

The browser shows its saved page for up to 60 seconds, without asking the server.

**Why not picked:** it can show changes from Plex or another device up to 60 seconds late, and every kind of edit must clear it. It could be added on top of 4.1 later: after 60 seconds, the browser would ask with its ETag.

```mermaid
sequenceDiagram
    actor You
    participant B as Browser
    participant D as Django
    You->>B: Return to Movies within 60 s
    B-->>You: Saved page, no request
    You->>B: Mark a movie watched
    B->>D: POST the change
    D-->>B: Saved
    B->>B: Drop every saved page
    You->>B: Return to Movies
    B->>D: GET /medialist/movie
    D-->>B: Fresh page
    Note over B,D: A Plex scrobble does not tell the browser, so it can show up to 60 s late.
```

**Is this what Floppy had in 2025** (see "Already tried" above)**?** Close, but not the same. Both show a saved page without asking the server. The 2025
copies never expired and were not cleared after a change; these would last 60 seconds and be cleared when you edit
something. It is a safer version of the same idea, with the same weakness.

**Pros**

- Instant: no network at all.
- No work for Django.
- Never replaces a page while you use it.

**Cons**

- Changes from Plex or another device can show up to 60 seconds late.
- Helps only if you return within 60 seconds.
- The browser must do the clearing.

**Pitfalls**

- **Every** kind of edit must clear it: htmx forms, React components, logout. Miss one, and you mark a
  movie watched and still see it unwatched.
- Another open browser tab must be cleared too.
- A page with a `watch_operation_id` must not be reused after you use it.

### 4.4 Saved page, then refresh

The browser shows its saved page at once, then replaces it when the new one arrives.

**Why not picked:** too invasive. It replaces the page while you are using it.

```mermaid
sequenceDiagram
    actor You
    participant B as Browser
    participant D as Django
    You->>B: Return to Movies
    B-->>You: Saved page at once
    B->>D: GET /medialist/movie in the background
    You->>B: Start scrolling or open a panel
    D-->>B: Page has changed
    B->>B: Replace the page you are using
    Note over You,B: Risk: flicker, lost scroll position, closed panel.
```

**Pros**

- Instant, and corrects itself after a moment.
- Works however long ago you visited.

**Cons**

- Invasive: every page's scripts, scroll position and open panels must survive the swap.
- You see old data first.
- Django does its full work every time.

**Pitfalls**

- Flicker, lost scroll position, closed panels, lost typing.
- You could click something that is about to change.
- htmx's own page history was turned off because saved pages had already been changed by scripts.

### 4.5 Cache only the REST APIs

The browser keeps only the small pieces of data that some pages load later, not the pages themselves.

**Why not picked:** most tabs make no API call on load, so they would not get faster.

**Pros:** small change; Home's lower shelves could fill sooner.

**Cons:** most tabs make no API call on load, so they would not get faster.

**Pitfall:** Home's page and its shelves could disagree, if one is cached and the other is new.

### Out of scope

Two ideas came up that were not real options for a cache change:

- **Load every tab over REST.** The browser would open an empty app once, and each tab would load only its data, as the
  native app does. It is the cleanest base for caching, but it means rebuilding how every tab loads. That is an
  architecture decision for the maintainer, not a cache change. Home already does part of this: its lower shelves load
  over REST ([#1972](https://github.com/dannyvfilms/Floppy/pull/1972), [#2002](https://github.com/dannyvfilms/Floppy/pull/2002)).
- **Keep data in memory in the native app,** for about 60 seconds. It would help every screen there, but the page cache is
  about the browser. It is part of [#2509](https://github.com/dannyvfilms/Floppy/issues/2509).

## 5. Measured after building

**In one line:** from the click to the finished page, an unchanged tab is 17% to 28% faster on slow 4G. This is the
figure closest to daily use.

**Whole sidebar clicks on simulated slow 4G** (150 ms round trip, 1.6 Mbps, processor slowed four times). From the
click until the browser has finished drawing; median of 5 return visits. "Before" is the same build with the
browser's cache switched off, which is what `no-store` did. [measured, Chrome]

| Tab | Before | After | Faster by | Of which: page arrives (before, after) | Drawing |
|---|---|---|---|---|---|
| Movies | 0.87 s | 0.67 s | 23% | 0.43 s, 0.18 s | about 0.45 s |
| TV | 0.93 s | 0.77 s | 17% | 0.43 s, 0.18 s | about 0.55 s |
| Home | 0.75 s | 0.55 s | 27% | 0.38 s, 0.18 s | 0.37 s |
| Lists | 0.49 s | 0.35 s | 28% | 0.31 s, 0.17 s | 0.18 s |
| Discover | 0.47 s | 0.36 s | 23% | 0.28 s, 0.17 s | 0.19 s |

- **The download is gone.** After the change every tab arrives in about 0.18 s: the round trip plus Django's work.
- **Drawing did not change,** as expected, and is now most of what is left on Movies, TV and Home.
- **The forecast held, roughly.** Section 4 estimated 29% for Movies from full page loads; the measured figure for a
  sidebar click is 23%. TV's drawing time varied between the two runs (0.49 and 0.59 s), so its 17% is the least
  certain.
- This is one run on a fast development machine. Home's shelves, which load afterwards, are not part of the figure.

### The cost of making the ETag

The ETag is worked out on every visit, also when the answer is "not changed". So it has to cost much less than the
download it saves. The random IDs of a page's cards are cut out in one pass over the page; an earlier version made
one pass per card, and its cost grew with the number of cards multiplied by the size of the page.

| Test page | One pass per card | One pass |
|---|---|---|
| 50 cards, 128 KB | 8 ms | 2 ms |
| 200 cards, 513 KB | 110 ms | 8 ms |
| 600 cards, 1.5 MB | 1,090 ms | 23 ms |

[measured on made-up pages of repeated cards; not on a real library page]
