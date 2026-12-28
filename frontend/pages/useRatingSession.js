import { useCallback, useEffect, useRef, useState } from 'react';
import {
  COMPARE_START, compareAnswer, compareDone, compareQuery, compareSuggestion, draftBody, draftFor, draftScore,
  mergeRows, nextOffset, previousBody, sameRating, setOverall,
} from '../ui/ratingSessionModel';

// Rapid Rating's state, shared by web and Expo: a queue of titles, the draft for
// the current one, similar titles to weigh it against, and undo. Moving on never
// waits for the save; saves go out one at a time and in order.

const AHEAD = 5;

function references(request, row, query) {
  return request('/api/v1/ratings/references/', {
    query: { media_type: row.media_type, kind: row.kind, item_id: row.item_id, ...query },
  });
}

export function useRatingSession({ request, session, onEnd }) {
  const { scale, query } = session;
  const [rows, setRows] = useState(session.rows);
  const [hasMore, setHasMore] = useState(session.hasMore);
  const [index, setIndex] = useState(session.index);
  // By title, so undo comes back to what was entered.
  const [drafts, setDrafts] = useState({});
  const [active, setActive] = useState(0);
  const [mode, setMode] = useState(session.mode || 'direct');
  // Changing one suggestion by hand is not a change of method; the next title starts the way the person chose.
  const chosenMode = useRef(session.mode || 'direct');
  const [history, setHistory] = useState([]);
  const [failures, setFailures] = useState([]);
  const [similar, setSimilar] = useState({ status: 'idle', rows: [] });
  const [compare, setCompare] = useState({ ...COMPARE_START, status: 'idle', anchor: null });
  // The questions already answered for this title, so undo can go back one.
  const [trail, setTrail] = useState([]);
  const asking = useRef(0);
  // Set once the person picks the rating themselves. Kept apart from `compare`, which a
  // question still loading replaces with what it knew before the pick.
  const own = useRef(false);
  const [loadError, setLoadError] = useState(false);
  const chain = useRef(Promise.resolve());
  const loading = useRef(false);
  const changed = useRef(false);
  const saved = useRef({});
  const live = useRef({});

  const row = rows[index] || null;
  const draft = row ? drafts[row.id] || draftFor(row, scale) : null;
  const score = row ? draftScore(draft, scale) : null;
  live.current = { rows, row };

  const save = useCallback((target, body, value) => {
    changed.current = true;
    chain.current = chain.current.then(() => request('/api/v1/ratings/', {
      method: 'POST', body: { kind: target.kind, instance_id: target.instance_id, ...body },
    }).then(() => { saved.current[target.id] = value; }).catch(() => setFailures(current => [
      ...current.filter(item => item.row.id !== target.id), { row: target, body, value },
    ])));
  }, [request]);

  const retry = useCallback(() => {
    setFailures([]);
    failures.forEach(item => save(item.row, item.body, item.value));
  }, [failures, save]);

  // Fetch the next titles after pending saves, so the server's list and `saved` agree.
  const loadMore = useCallback(() => {
    if (loading.current) return;
    loading.current = true;
    setLoadError(false);
    chain.current = chain.current.then(() => request('/api/v1/ratings/', {
      query: { ...query, offset: nextOffset(live.current.rows, saved.current, query) },
    }))
      .then(data => {
        setRows(current => mergeRows(current, data.results || []));
        setHasMore(Boolean(data.pagination?.has_more));
      })
      .catch(() => setLoadError(true))
      .finally(() => { loading.current = false; });
  }, [request, query]);

  useEffect(() => {
    if (hasMore && !loadError && index >= rows.length - AHEAD) loadMore();
  }, [index, rows.length, hasMore, loadError, loadMore]);

  const goTo = useCallback(next => {
    setIndex(next);
    setMode(chosenMode.current);
    setActive(0);
    asking.current += 1;
    own.current = false;
    setTrail([]);
    setCompare({ ...COMPARE_START, status: 'idle', anchor: null });
  }, []);

  const confirm = useCallback(() => {
    if (!row || score == null) return;
    const kept = sameRating(draft, row, scale);
    if (!kept) save(row, draftBody(draft, scale), score);
    setHistory(current => [...current, { index, action: kept ? 'keep' : 'rate' }]);
    goTo(index + 1);
  }, [row, score, draft, scale, index, save, goTo]);

  const skip = useCallback(() => {
    if (!row) return;
    setHistory(current => [...current, { index, action: 'skip' }]);
    goTo(index + 1);
  }, [row, index, goTo]);

  const undo = useCallback(() => {
    if (mode === 'compare' && trail.length) {
      const back = trail[trail.length - 1];
      asking.current += 1;
      setTrail(current => current.slice(0, -1));
      setDrafts(current => ({ ...current, [row.id]: back.draft }));
      setCompare(back.compare);
      own.current = back.own;
      return;
    }
    const last = history[history.length - 1];
    if (!last) return;
    const target = rows[last.index];
    if (last.action === 'rate') {
      setFailures(current => current.filter(item => item.row.id !== target.id));
      save(target, previousBody(target, scale), null);
    }
    setHistory(current => current.slice(0, -1));
    goTo(last.index);
  }, [mode, trail, row, history, rows, scale, save, goTo]);

  // "Rated around 7.5": follows the draft, keeping the last row while the next one loads.
  useEffect(() => {
    if (!row || score == null) {
      setSimilar({ status: 'idle', rows: [] });
      return undefined;
    }
    let stale = false;
    setSimilar(current => ({ ...current, status: 'loading' }));
    const timer = setTimeout(() => {
      references(request, row, { score })
        .then(found => { if (!stale) setSimilar({ status: 'ready', rows: found.results || [], score }); })
        .catch(() => { if (!stale) setSimilar({ status: 'error', rows: [] }); });
    }, 150);
    return () => { stale = true; clearTimeout(timer); };
  }, [request, row, score]);

  // The answers become a rating to look over, never one saved outright.
  const settle = useCallback((done, target) => {
    setCompare({ ...done, status: 'done', anchor: null });
  }, []);

  // The rating on screen follows each answer, until the person sets it themselves.
  const suggest = useCallback((state, target) => {
    if (own.current || !state.asked) return;
    setDrafts(current => ({ ...current,
      [target.id]: setOverall(current[target.id] || draftFor(target, scale), compareSuggestion(state, scale), scale) }));
  }, [scale]);

  const ask = useCallback((state, target, shown = null) => {
    asking.current += 1;
    const turn = asking.current;
    if (compareDone(state)) { settle(state, target); return; }
    // The last pair stays up while the next one loads, so the page never blinks.
    setCompare({ ...state, status: 'loading', anchor: shown });
    const { probe, ...query } = compareQuery(state);
    references(request, target, { compare: 1, ...query, exclude: state.seen.join(','), limit: 1 }).then(({ results, middle }) => {
      if (asking.current !== turn) return;
      const [anchor] = results || [];
      const known = { ...state, middle: state.middle ?? middle ?? null };
      if (anchor) setCompare({ ...known, probe, status: 'asking', anchor });
      // Nothing far enough away, better or worse, to test with: ask the next best question instead.
      else if (probe === 'wide') ask({ ...known, wide: known.wide + 1 }, target, shown);
      else if (probe) ask({ ...known, [probe]: true }, target, shown);
      else if (compareDone(known, true)) settle(known, target);
      else setCompare({ ...known, status: 'none', anchor: null });
    }).catch(() => {
      if (asking.current === turn) setCompare({ ...state, status: 'error', anchor: null });
    });
  }, [request, settle]);

  useEffect(() => {
    if (mode === 'compare' && row && compare.status === 'idle') ask(COMPARE_START, row);
  }, [mode, row, compare.status, ask]);

  const answer = useCallback(value => {
    if (compare.status !== 'asking') return;
    const { status, anchor, ...state } = compare;
    setTrail(current => [...current, { compare, draft, own: own.current }]);
    // Remembered so this title is offered less next time; missing it loses nothing.
    if (value === 'skip') {
      request('/api/v1/ratings/references/', { method: 'POST', body: { item_id: anchor.item_id } }).catch(() => {});
    }
    const next = compareAnswer(state, value, anchor);
    suggest(next, row);
    ask(next, row, anchor);
  }, [compare, ask, row, draft, request, suggest]);

  const change = useCallback(next => {
    if (!row) return;
    setDrafts(current => ({ ...current, [row.id]: next }));
    own.current = true;
  }, [row]);
  const chooseMode = useCallback(next => {
    asking.current += 1;
    own.current = false;
    setTrail([]);
    setCompare({ ...COMPARE_START, status: 'idle', anchor: null });
    chosenMode.current = next;
    setMode(next);
  }, []);

  // Leaving waits for saves on their way, so the page behind reloads with them in it.
  const end = useCallback(() => {
    const pending = chain.current;
    if (!changed.current) { onEnd(false); return; }
    pending.finally(() => onEnd(true));
  }, [onEnd]);

  const count = action => history.filter(item => item.action === action).length;
  return {
    scale, row, index, total: Math.max(session.total, rows.length),
    status: row ? 'rating' : loadError ? 'error' : hasMore ? 'loading' : 'done',
    draft, change, score, active, setActive, unchanged: row ? row.score != null && sameRating(draft, row, scale) : false,
    mode, chooseMode, compare, answer,
    retryCompare: () => { const { status, anchor, ...state } = compare; ask(state, row, anchor); },
    similar, confirm, skip, undo, canUndo: history.length > 0 || (mode === 'compare' && trail.length > 0),
    rated: count('rate'), kept: count('keep'), skipped: count('skip'),
    failures, retry, loadMore, end,
  };
}
