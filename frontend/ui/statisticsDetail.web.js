import { uiText } from './uiText.js';
import { useCallback, useMemo, useRef, useState } from 'react';

// Reads the deferred parts of the Statistics model (statistics_detail view).
// One store per detail URL, which names the page's range, comparison and
// snapshot: a rebuilt or re-ranged page starts empty, and an answer that
// arrives for an old URL lands in the old store, never in the newer page.
// Every request is made once; a failed one may be asked for again. A 202
// (snapshot still building) is not an answer: it is asked for again shortly.
// A 409 means a newer snapshot replaced the one this page shows, so the page
// reloads once rather than mixing the two.
const RETRY_MS = 3000;
let reloaded = false;

export function useStatisticsDetail(detailUrl) {
  const [, rerender] = useState(0);
  const store = useMemo(() => ({ results: new Map(), pending: new Map() }), [detailUrl]);
  const live = useRef(store);
  live.current = store;

  const request = useCallback((key, query) => {
    if (!detailUrl || store.results.has(key) || store.pending.has(key)) return;
    const url = `${detailUrl}&${new URLSearchParams(query)}`;
    const pending = fetch(url, { headers: { Accept: 'application/json' }, credentials: 'same-origin' })
      .then(response => {
        if (response.status === 409 && !reloaded) {
          reloaded = true;
          window.location.reload();
          return null;
        }
        if (response.status === 202) {
          setTimeout(() => { if (live.current === store) request(key, query); }, RETRY_MS);
          return null;
        }
        if (!response.ok) throw new Error(String(response.status));
        return response.json();
      })
      .then(body => {
        if (!body) return;
        store.results.set(key, body);
        if (live.current === store) rerender(count => count + 1);
      })
      .catch(failure => console.warn(uiText('Statistics detail could not be loaded'), failure))
      .finally(() => store.pending.delete(key));
    store.pending.set(key, pending);
  }, [detailUrl, store]);

  return { results: store.results, request, version: store.results.size };
}
