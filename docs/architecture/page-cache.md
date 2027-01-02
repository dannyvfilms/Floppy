# Browser page cache

The browser keeps a copy of each full page and asks the server before every use.
An unchanged page is answered with an empty `304 Not Modified`, so a return
visit skips the download. One middleware owns the rule for every page.

Server-side caches are a different subject: see `view-caches.md`. Why the rule looks
this way, with the measurements and the approaches that were set aside, is in
`page-cache-design.md`.

## The rule

`app.middleware.PageEtagMiddleware` sets the cache headers on every HTML
response.

| Response | Headers |
|----------|---------|
| Full HTML page: GET, status 200, not an htmx fragment | `Cache-Control: private, no-cache` and an `ETag` |
| Any other HTML: htmx fragments, errors, non-GET, streaming, any `HX-*` response header | `no-store, must-revalidate` |
| A page that can show a secret (`_NO_STORE_PATHS`) | `no-store, must-revalidate` |
| A view that set its own `Cache-Control` | Left alone |
| Non-HTML, `/static/`, `/media/` | Left alone |

`no-cache` does keep a copy; it means "ask before using it". A boosted sidebar
click (`HX-Boosted`) is a full page and follows the first row.

The page is rendered on every request. The 304 saves the transfer, not the
server's work, and that is why it cannot show old data: the ETag comes from
the page that would have been sent.

## Fragments

Two rules, each with one owner. Both exist because full pages are now stored.

**A fragment view sets no `Cache-Control`.** The middleware marks every HTMX
fragment `no-store`. It also skips any response that already has a
`Cache-Control`, so a view that sets its own leaves the shared rule without
saying so, and a later change to the rule does not reach it. The Lists grid
did this, with a value that differed from the middleware's; it was removed.
Its `Vary` header stays, because that address answers with a fragment or the
full page depending on the request headers.

**A page does not set `getCacheBusterParam`.** A fragment and its full page
often share an address (sorting the Lists grid asks for `/lists`). Now that the
browser stores the full page under that address, a fragment request to it
could be answered from, or checked against, the stored page. htmx's
`getCacheBusterParam` adds `org.htmx.cache-buster=true` to every HTMX GET, so
the two never share an address. Every page needs it, so the two shells
(`base.html`, `base_public.html`) set it. A per-page copy suggests a page can
go without, and on the public shell that was true: only pages carrying their
own copy had it.

## The ETag

`page_etag()` hashes the finished HTML. Two kinds of value change on every
render without changing what the page shows or does, and are left out:

| Value | How it is recognised |
|-------|----------------------|
| Random IDs that join React props to their mount point | Read from the page: every `data-props-id="…-<id>"`, and `"cardUid"` on cards sent as data only (Home's shelves) |
| Masked CSRF tokens | Each 64-character value that unmasks to the CSRF cookie's secret |

The CSRF cookie's secret is added to the hash, so a new login gets new pages.
Nothing else is ignored: a title, rating, date or setting that reaches the HTML
changes the ETag.

`page_etag()` uses `django.middleware.csrf._unmask_cipher_token`, a private
Django function. `app.tests.test_middleware` fails if a Django upgrade renames
it.

## What a page must do

- **Print no per-render value.** A timestamp, a random ID outside
  `data-props-id`, or a nonce makes the page differ on every visit. Nothing
  breaks, but that page is downloaded in full every time. Derive the value from
  data, or name it the way cards do with `cardUid`.
- **Print no secret, or opt out.** A page that shows a token, a webhook or feed
  URL holding one, or a device code must not be stored. Add its path to
  `_NO_STORE_PATHS`. Everything under `/settings/`, `/accounts/` and `/setup/`
  is covered already. `/calendar` is listed because its feed links hold the
  account token.
- **Keep one-time instructions out of full pages.** A response with an `HX-*`
  header is never stored, because a 304 would replay the saved copy's header.
- **Set no `Cache-Control` on a fragment, and no `getCacheBusterParam` on a
  page.** The middleware and the shells own these; see "Fragments" for why.
- **Opt out with its own `Cache-Control`** if it has another reason never to be
  stored. Avoid `@never_cache` on a full page without one: it only removes the
  gain.

A mistake in the first point costs speed. A mistake in the second stores a
secret on the device. That is the one to review.

## Idempotency IDs on a stored page

The quick "mark next episode watched" button carries a `watch_operation_id`,
which the server uses to ignore a repeated click. It is not random:
`_watch_operation_id` in `app/media_card_model.py` derives it from the server
secret, the user, the title and the title's newest `Episode` row.

- An unchanged page holds the same ID, so it can be reused.
- Recording a play changes the newest row, so a used ID is never issued again.
- Do not derive it from progress or dates. Those can return to an earlier
  value, and a used ID would come back: the next click would be dropped as a
  repeat, with no error.

Two open pages hold the same ID, so a click on a stale second page repeats the
first click instead of recording a further episode.

IDs in pop-ups stay random: fragments are never stored.

## Back and Forward

With `no-cache` the browser may show its copy on Back without asking the server.
`templates/_back_reload.html`, included by `base.html` and `base_public.html`,
reloads the page once on `pageshow` when the copy was used unasked: the page
was restored from memory (`event.persisted`), or the navigation type is
`back_forward` and nothing was transferred. It waits for `pageshow` so the
restored scroll position survives the reload.

The script is left off pages the browser never stores (`never_stored_path`,
the same list the middleware reads). They have no saved copy that could be
old, and a reload there would throw away text typed into a form: Settings
keeps a form's state when the browser restores the page from memory.

Do not add a per-page copy of this script.

## Logout

A POST to `account_logout` sends `Clear-Site-Data: "cache"`, so stored pages do
not outlive the session on a shared browser. Browsers honour it on HTTPS and
localhost only.

## Tests

- `app.tests.test_middleware.PageEtagMiddlewareTest`: the rule table, what the
  ETag ignores and what it must not.
- `app.tests.views.test_media_details`, `lists.tests.test_views`: a real page
  answers 304.
- `app.tests.views.test_progress`: the watch ID repeats until it is used, never
  returns, and a second stale page repeats the first click.
