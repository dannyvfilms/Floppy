import React, { useEffect, useMemo, useState } from 'react';
import { mountRoot } from '../settings/root';
import { HomeView } from '../pages/HomeView';
import { useShelfCardWidth } from './shelfWidth.web';
import { MediaCard } from './MediaCard.web';
import { ProgressChanger, progressControlHeight } from './ProgressChangerTheme.web';
import { createViewportRowWatcher } from './homeRowWatcher.web';
import { createRemoteHomeActions, mergeHomeRowPage } from './homeTransportCore';
import { createWebRequest } from './webRequest.web';
import { WatchInvitations } from './WatchTogether';
import { createWatchTogether } from './watchTogetherApi';
import { rootStyle } from './rootStyle.web';
import { theme } from './theme';

const canvas = document.createElement('canvas');
canvas.width = canvas.height = 1;
const ctx = canvas.getContext('2d');

function resolveColor(value, fallback) {
  if (!value) return fallback;
  if (/^(?:#|rgba?\()/i.test(value.trim())) return value.trim();
  if (!ctx) return fallback;
  ctx.clearRect(0, 0, 1, 1);
  ctx.fillStyle = fallback;
  ctx.fillStyle = value;
  ctx.fillRect(0, 0, 1, 1);
  const [r, g, b, a] = ctx.getImageData(0, 0, 1, 1).data;
  return `rgba(${r}, ${g}, ${b}, ${a / 255})`;
}

function readPalette() {
  const css = rootStyle();
  const token = (name, fallback) => css.getPropertyValue(name).trim() || fallback;
  const color = (name, fallback) => resolveColor(token(name, fallback), fallback);
  return {
    background: color('--color-page-bg', '#18181b'),
    surface: color('--color-surface', '#27272a'),
    surfaceStrong: color('--color-surface-strong', '#3f3f46'),
    surfaceMuted: color('--color-surface-muted', '#52525b'),
    surfaceHover: color('--color-surface-strong', '#3f3f46'),
    border: color('--color-surface-border', '#3f3f46'),
    text: color('--color-text', '#fafafa'),
    textSecondary: color('--color-text-secondary', '#d4d4d8'),
    textMuted: color('--color-text-muted', '#a1a1aa'),
    accent: color('--color-accent', '#6366f1'),
    accentStrong: color('--color-accent-strong', '#4f46e5'),
    fill: color('--color-accent', '#6366f1'),
    link: color('--color-link', '#818cf8'),
    danger: color('--color-danger', '#ef4444'),
    warning: '#f59e0b',
    success: '#10b981',
    arrow: color('--color-text-muted', '#a1a1aa'),
    arrowDisabled: color('--color-surface-muted', '#52525b'),
    loading: color('--color-accent', '#6366f1'),
    focus: color('--color-accent', '#6366f1'),
    card: color('--color-surface', '#27272a'),
    star: theme.star,
    chipBackground: 'rgba(24, 24, 27, 0.92)',
    chipText: '#ffffff',
    placeholder: color('--color-surface-strong', '#3f3f46'),
    progressTrack: 'rgba(24, 24, 27, 0.6)',
    progressFill: color('--color-accent', '#6366f1'),
    progressPaused: 'rgba(99, 102, 241, 0.4)',
  };
}

// Waiting Home rows take the height loaded rows had on this browser last time.
const ROW_HEIGHTS_KEY = 'floppy.home.rowHeights';
let rememberedHeights = null;
function loadRememberedHeights() {
  if (rememberedHeights) return rememberedHeights;
  try {
    rememberedHeights = JSON.parse(window.localStorage.getItem(ROW_HEIGHTS_KEY) || '{}') || {};
  } catch (error) {
    rememberedHeights = {};
  }
  return rememberedHeights;
}
const rowHeightMemory = {
  get: key => loadRememberedHeights()[key],
  set(key, height) {
    loadRememberedHeights()[key] = height;
    try {
      window.localStorage.setItem(ROW_HEIGHTS_KEY, JSON.stringify(rememberedHeights));
    } catch (error) {
      // Private windows and blocked storage just estimate again next visit.
    }
  },
};

function assign(url) {
  if (url) window.location.assign(url);
}

function Adapter({ host, props }) {
  const [palette, setPalette] = useState(readPalette);
  const [refreshSignal, setRefreshSignal] = useState(0);
  const itemWidth = useShelfCardWidth();
  // The same Home endpoints the Expo app calls, over the page's cookie session.
  const [request] = useState(() => createWebRequest({ csrfToken: props.csrfToken }));
  const [home] = useState(() => createRemoteHomeActions(request));
  const [together] = useState(() => createWatchTogether(request));
  const rowLimit = props.itemsLimit || undefined;
  // Rows below the fold load as they come within reach of the viewport.
  const [watchRow] = useState(() => createViewportRowWatcher());
  // The progress control's height follows the same breakpoint as card width.
  const progressHeight = useMemo(() => progressControlHeight(host), [host, itemWidth]);

  useEffect(() => {
    const update = () => setPalette(readPalette());
    const observer = new MutationObserver(update);
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ['class', 'style'] });
    const scheme = window.matchMedia('(prefers-color-scheme: dark)');
    scheme.addEventListener('change', update);
    return () => {
      observer.disconnect();
      scheme.removeEventListener('change', update);
    };
  }, []);

  // The episode save dispatches this after it swaps; an Up Next card then shows
  // the next queued episode, so its row is read again.
  useEffect(() => {
    const saved = () => setRefreshSignal(n => n + 1);
    window.addEventListener('detail-progress-updated', saved);
    return () => window.removeEventListener('detail-progress-updated', saved);
  }, []);

  function loadRow(rowId, limit) {
    return home.loadRow({ rowId, limit: limit ?? rowLimit });
  }

  // The score POST the card's own fallback used to make, now returned so
  // HomeShelves can reload the row once the rating has landed (a filtered
  // row such as Not Yet Rated drops the item just rated).
  function rateOnHome(score, item) {
    const rating = item?.card?.rating;
    if (!rating?.rateUrl) return undefined;
    const values = { score: score ?? rating.value ?? '', toggle: 'true' };
    const csrfToken = props.csrfToken || item.card.csrfToken || '';
    if (window.htmx?.ajax) {
      return window.htmx.ajax('POST', rating.rateUrl, {
        swap: 'none',
        headers: { 'X-CSRFToken': csrfToken },
        values,
      });
    }
    return fetch(rating.rateUrl, {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'X-CSRFToken': csrfToken, 'Content-Type': 'application/x-www-form-urlencoded' },
      body: new URLSearchParams({ score: String(values.score), toggle: 'true' }),
    }).then(response => {
      if (!response.ok) throw new Error(`Rating failed (${response.status})`);
      return response;
    });
  }

  async function loadMore(row) {
    const page = await home.loadRow({ rowId: row.rowId, offset: row.loadedCount || 0, seed: row.seed ?? '', limit: rowLimit });
    return page ? mergeHomeRowPage(row, page) : null;
  }

  function sortRow(row) {
    return home.sortRow({ rowId: row.rowId });
  }

  function refreshCovers(ids, pending) {
    return home.refreshCovers({ ids, pending });
  }

  function renderCard(item, row, handlers) {
    return <MediaCard model={item.card} labels={props.labels} host={host} standalone
      onRate={handlers?.rate ? score => handlers.rate(score) : undefined}
      variant={item.card?.shape === 'square' ? 'grid-square' : 'grid'} />;
  }

  function renderProgress(progress) {
    return <ProgressChanger host={host} props={progress} />;
  }

  const settingsUrl = props.settingsUrl || '/settings/home-screen';
  return <HomeView
    notice={props.readOnly ? null : <WatchInvitations api={together} palette={palette} itemWidth={itemWidth}
      renderCard={(card, onAction) => <MediaCard model={card} labels={props.labels} host={host} standalone onAction={onAction}
        variant={card.shape === 'square' ? 'grid-square' : 'grid'} />}
      onAdded={() => setRefreshSignal(n => n + 1)} />}
    groups={props.groups || []}
    deferredGroups={props.deferredGroups || []}
    showMediaTypeHeaders={!!props.showMediaTypeHeaders}
    labels={props.labels}
    palette={palette}
    readOnly={!!props.readOnly}
    itemWidth={itemWidth}
    renderCard={renderCard}
    renderProgress={renderProgress}
    onOpenCard={item => assign(item.card.href)}
    onOpenLink={href => assign(href)}
    onOpenRowTitle={href => assign(href)}
    onLoadRow={loadRow}
    refreshSignal={refreshSignal}
    watchRow={watchRow}
    rowHeights={rowHeightMemory}
    progressHeight={progressHeight}
    onLoadMore={loadMore}
    onRate={rateOnHome}
    onSortRow={sortRow}
    onRefreshCovers={refreshCovers}
    onOpenSettings={() => assign(settingsUrl)}
    settingsLinkProps={{ href: settingsUrl, hrefAttrs: { target: '_blank', rel: 'noopener noreferrer' } }} />;
}

export function mountHome(host, props) {
  return mountRoot(host, <Adapter host={host} props={props} />);
}
