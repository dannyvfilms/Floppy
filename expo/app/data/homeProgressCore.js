// Request and state rules for the Home quick progress changer.

// The progress route takes the library row's identity; a season addresses the
// show plus its season number, every other type its own provider id.
export function adjustProgressRequest(identity, operation, watchOperationId) {
  const type = identity.mediaType === 'season' || identity.mediaType === 'episode'
    ? 'tv'
    : identity.mediaType;
  const season = identity.mediaType === 'season' && identity.seasonNumber != null
    ? `/${encodeURIComponent(identity.seasonNumber)}`
    : '';
  const path = `/api/v1/media/${encodeURIComponent(type)}/${encodeURIComponent(identity.source)}`
    + `/${encodeURIComponent(identity.mediaId)}${season}/progress/`;
  // The server dates a quick increase by this device's day.
  const body = { operation, timezone: Intl.DateTimeFormat().resolvedOptions().timeZone };
  if (operation === 'increase' && watchOperationId) body.watch_operation_id = watchOperationId;
  return [path, { method: 'POST', body }];
}

// One id per press: a retry after a lost response reuses it, so the server
// returns the press's original watch instead of logging the episode twice
// (the web buttons' watch-operation protection).
export function makeWatchOperationId() {
  const hex = (count) => Array.from({ length: count }, () => '0123456789abcdef'[Math.floor(Math.random() * 16)]).join('');
  return `${hex(8)}-${hex(4)}-4${hex(3)}-${'89ab'[Math.floor(Math.random() * 4)]}${hex(3)}-${hex(12)}`;
}

// Fold the server's updated row back into the control's props.
export function progressFromResponse(current, row) {
  if (!row || row.progress == null) return current;
  const progress = Number(row.progress);
  const max = row.max_progress == null ? null : Number(row.max_progress);
  return {
    ...current,
    value: String(row.formatted_progress ?? row.progress),
    canDecrease: progress > 0,
    canIncrease: max == null || progress < max,
  };
}
