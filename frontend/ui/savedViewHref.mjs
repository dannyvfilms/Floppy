// Effective-filter comparison for saved views, shared by the web sidebar
// and the native drawer. Mirrors `users.models.normalized_saved_view_pairs`:
// ordering, encoding, blank values, paging and the saved-view marker never
// change the items shown, and neither do the filter form's "all" defaults.

const TRANSIENT_PARAMS = new Set(['page', 'saved_view']);
const DEFAULT_PARAMS = {
  status: 'All',
  rating: 'all',
  collection: 'all',
  progress: 'all',
  release: 'all',
  group_by: 'item',
};

export function normalizedSavedViewPairs(query) {
  const params = new URLSearchParams(query || '');
  const pairs = [];
  params.forEach((value, key) => {
    if (!value.trim() || TRANSIENT_PARAMS.has(key)) return;
    if (DEFAULT_PARAMS[key] === value) return;
    pairs.push([key, value]);
  });
  return pairs.sort(([aKey, aValue], [bKey, bValue]) => (
    aKey === bKey ? (aValue < bValue ? -1 : 1) : (aKey < bKey ? -1 : 1)
  ));
}

function splitHref(href) {
  const text = String(href || '');
  const queryStart = text.indexOf('?');
  if (queryStart === -1) return { path: text.split('#')[0], query: '' };
  return { path: text.slice(0, queryStart), query: text.slice(queryStart + 1).split('#')[0] };
}

// The web address ends a media list path with "/", while the native app keeps
// the bare route; both name the same page.
export function sameViewPath(firstHref, secondHref) {
  const normalize = href => splitHref(href).path.replace(/\/+$/, '') || '/';
  return normalize(firstHref) === normalize(secondHref);
}

// `item.active` is the server's answer for `serverHref` and knows more than the
// address does (a detail page keeps its media type lit), so it wins until the
// path changes. After that, a `section` link covers its sibling pages, as
// Settings does in `sidebar_model()`; other links match their own page.
export function sidebarLinkActive(item, currentHref, serverHref, { section = false } = {}) {
  if (sameViewPath(currentHref, serverHref)) return Boolean(item.active);
  if (!item.href) return false;
  if (!section) return sameViewPath(item.href, currentHref);
  const root = splitHref(item.href).path.replace(/[^/]+\/?$/, '');
  return splitHref(currentHref).path.startsWith(root);
}

export function savedViewHrefMatches(viewHref, currentHref) {
  const view = splitHref(viewHref);
  const current = splitHref(currentHref);
  if (!view.path || !sameViewPath(viewHref, currentHref)) return false;
  const viewPairs = normalizedSavedViewPairs(view.query);
  const currentPairs = normalizedSavedViewPairs(current.query);
  return viewPairs.length === currentPairs.length
    && viewPairs.every(([key, value], index) => key === currentPairs[index][0] && value === currentPairs[index][1]);
}

// Mark at most one view current per group: the first whose effective
// filters match the current href.
export function markCurrentSavedViews(views, currentHref) {
  let claimed = false;
  return (views || []).map(view => {
    const current = !claimed && savedViewHrefMatches(view.href, currentHref);
    claimed = claimed || current;
    return { ...view, current };
  });
}
