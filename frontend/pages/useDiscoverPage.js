import { useEffect, useRef, useState } from 'react';
import { usePoller } from '../ui/usePoller';

// The Discover page's state, shared by web and Expo: the selected tab, its
// shelves, the rebuild it waits for, and the toast with its undo. The caller
// supplies the transport and decides what a card's action does.
//
//   transport.load({ mediaType, showMore })    -> { rows, hidden, loading, mediaOptions? }
//   transport.status({ mediaType, showMore })  -> { refreshing }
//   transport.refresh({ mediaType, showMore })

const POLL_MS = 4000;
const POLL_LIMIT = 45;
const REFRESH_NOTICE_MS = 5000;
const TOAST_MS = 8000;

const emptyPage = { mediaType: 'all', rows: [], hidden: { entries: [] }, mediaOptions: [], loading: false };
const quiet = { visible: false, message: '' };

/** The page without one card, so a shelf that held only that card goes too. */
export function withoutCard(page, cardKey) {
  const keep = item => item.cardKey !== cardKey;
  return {
    ...page,
    rows: (page.rows || [])
      .map(row => ({ ...row, items: (row.items || []).filter(keep) }))
      .filter(row => row.items.length),
    hidden: { entries: (page.hidden?.entries || []).filter(keep) },
  };
}

export function useDiscoverPage({ transport, enabled = true, unavailable = '', initial = null, labels = {} }) {
  const [tab, setTab] = useState({ mediaType: initial?.mediaType || 'all', showMore: !!initial?.showMore });
  const [page, setPage] = useState(() => ({ ...emptyPage, ...(initial || {}) }));
  const [loading, setLoading] = useState(!initial && enabled);
  const [building, setBuilding] = useState(!!initial?.loading);
  const [requesting, setRequesting] = useState(false);
  const [error, setError] = useState('');
  const [reloads, setReloads] = useState(0);
  const [refreshStatus, setRefreshStatus] = useState(quiet);
  const [toast, setToast] = useState({ ...quiet, undoToken: '' });
  const currentTab = useRef(tab);
  currentTab.current = tab;
  const loadedWith = useRef(initial ? transport : null);
  const skipLoad = useRef(!!initial);
  // A newer load, or an action's answer, outranks a load still on its way.
  const loads = useRef(0);
  const actions = useRef({ started: 0, answered: 0 });
  const announceDone = useRef(false);
  const undoAction = useRef(null);
  const statusTimer = useRef(null);
  const toastTimer = useRef(null);

  function show(next, mediaType) {
    loads.current += 1;
    setPage(current => ({ ...current, ...next, mediaType }));
    setBuilding(!!next.loading);
    setLoading(false);
    setError('');
  }

  useEffect(() => {
    if (skipLoad.current) {
      skipLoad.current = false;
      return;
    }
    const mine = ++loads.current;
    // Another account's shelves never stay on screen.
    if (loadedWith.current !== transport) setPage(emptyPage);
    loadedWith.current = transport;
    if (!enabled) {
      setPage(emptyPage);
      setLoading(false);
      setBuilding(false);
      setError(unavailable);
      return;
    }
    setLoading(true);
    setError('');
    transport.load(tab).then(next => {
      if (mine === loads.current) show(next, tab.mediaType);
    }).catch(cause => {
      if (mine !== loads.current) return;
      // Shelves of this tab stay under the notice; another tab's would mislead.
      setPage(current => (current.mediaType === tab.mediaType ? current
        : { ...current, mediaType: tab.mediaType, rows: [], hidden: emptyPage.hidden }));
      setError(cause?.message || labels.error);
      setLoading(false);
    });
  }, [transport, enabled, tab, reloads]);

  useEffect(() => () => {
    loads.current += 1;
    clearTimeout(statusTimer.current);
    clearTimeout(toastTimer.current);
  }, []);

  const reload = () => setReloads(count => count + 1);

  // The server rebuilds a tab in the background. Wait for it, then read the
  // shelves again.
  function finishBuilding() {
    setBuilding(false);
    if (announceDone.current) {
      announceDone.current = false;
      clearTimeout(statusTimer.current);
      setRefreshStatus({ visible: true, message: labels.refreshDone });
      statusTimer.current = setTimeout(dismissRefreshStatus, REFRESH_NOTICE_MS);
    }
    reload();
  }

  usePoller(async ({ isCurrent }) => {
    const status = await transport.status(tab);
    if (!isCurrent()) return false;
    if (status?.refreshing) return true;
    finishBuilding();
    return false;
  }, {
    enabled: enabled && building,
    restartKey: `${tab.mediaType}|${tab.showMore}`,
    intervalMs: POLL_MS,
    maxChecks: POLL_LIMIT,
    onLimit: finishBuilding,
  });

  function dismissRefreshStatus() {
    clearTimeout(statusTimer.current);
    setRefreshStatus(quiet);
  }

  function dismissToast() {
    clearTimeout(toastTimer.current);
    undoAction.current = null;
    setToast({ ...quiet, undoToken: '' });
  }

  /** `undo` is a function that reverses the action; it may return the page to show. */
  function showToast(message, undo) {
    clearTimeout(toastTimer.current);
    undoAction.current = undo || null;
    setToast({ visible: Boolean(message), message, undoToken: undo ? 'undo' : '' });
    toastTimer.current = setTimeout(dismissToast, TOAST_MS);
  }

  function switchTab(change) {
    announceDone.current = false;
    dismissRefreshStatus();
    setBuilding(false);
    setTab(current => ({ ...current, ...change }));
  }

  async function refresh() {
    if (requesting || building || !enabled) return;
    const asked = tab;
    setRequesting(true);
    setError('');
    dismissRefreshStatus();
    try {
      await transport.refresh(asked);
      if (currentTab.current !== asked) return;
      announceDone.current = true;
      setBuilding(true);
    } catch (cause) {
      if (currentTab.current === asked) setError(cause?.message || labels.actionFailed);
    } finally {
      setRequesting(false);
    }
  }

  // An answer that carries the page shows it only while its tab is open and no
  // later action has already answered.
  function settle(answer, started) {
    const next = answer?.page;
    if (!next || started < actions.current.answered) return false;
    actions.current.answered = started;
    const { mediaType, showMore } = currentTab.current;
    if (next.mediaType !== mediaType || !!next.showMore !== showMore) return false;
    show(next, mediaType);
    return true;
  }

  /** Run a card action: `run` resolves to { message, undo?, page? }. */
  async function act(run) {
    const started = ++actions.current.started;
    try {
      const answer = await run();
      settle(answer, started);
      showToast(answer?.message || '', answer?.undo);
    } catch (cause) {
      if (cause?.reload) reload();
      showToast(cause?.message || labels.actionFailed);
    }
  }

  async function undo() {
    const pending = undoAction.current;
    dismissToast();
    if (!pending || !enabled) return;
    const started = ++actions.current.started;
    try {
      if (!settle(await pending(), started)) reload();
    } catch (cause) {
      showToast(cause?.message || labels.actionFailed);
      reload();
    }
  }

  return {
    page,
    act,
    reload,
    showToast,
    dropCard: cardKey => setPage(current => withoutCard(current, cardKey)),
    toastProps: { toast, refreshStatus, onUndo: undo, onDismissToast: dismissToast, onDismissRefreshStatus: dismissRefreshStatus },
    viewProps: {
      mediaOptions: page.mediaOptions,
      selectedMediaType: tab.mediaType,
      // The last shelves stay up until the chosen tab's arrive.
      shownMediaType: page.mediaType,
      onSelectMedia: mediaType => { if (mediaType !== tab.mediaType) switchTab({ mediaType }); },
      showMore: tab.showMore,
      onToggleShowMore: () => switchTab({ showMore: !tab.showMore }),
      onRefresh: refresh,
      refreshing: requesting || building,
      rows: page.rows,
      hidden: page.hidden,
      loading: loading || building,
      error,
      onRetry: reload,
    },
  };
}
