import React, { useEffect, useRef, useState } from 'react';
import { mountRoot } from '../settings/root';
import { RatingChip } from './RatingChip';
import { RatingCriteriaSheet } from './RatingCriteriaSheet';
import { palette as basePalette } from './mountCollectionCopyFields';

const sheetPalette = { ...basePalette, surfaceDim: 'var(--color-page-bg)' };
import { formatResult, overallSummary, ratingFormValues } from './ratingScaleModel';
import { RatingStarIcon } from './RatingStarIcon.web';
import { rootStyle } from './rootStyle.web';
import { themePalette } from './themePalette';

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

function readPalette(host) {
  const css = rootStyle();
  const token = (name, fallback) => resolveColor(css.getPropertyValue(name).trim(), fallback);
  const rem = Number.parseFloat(css.fontSize) || 16;
  const mobile = window.matchMedia('(max-width: 639.98px)').matches;
  const cardShell = host?.closest?.('.detail-score-card-shell');
  const cardHeight = Number.parseFloat(
    cardShell ? getComputedStyle(cardShell).getPropertyValue('--detail-card-height') : '',
  ) || undefined;
  return {
    lit: '#facc15',
    unlit: '#4b5563',
    cardUnlit: token('--color-text-muted', '#a1a1aa'),
    muted: token('--color-text-muted', '#a1a1aa'),
    text: token('--color-text', '#fafafa'),
    textSecondary: token('--color-text-secondary', '#d4d4d8'),
    surface: token('--color-surface', '#27272a'),
    border: token('--color-gray-700', '#3f3f46'),
    chipBackground: 'rgba(245, 158, 11, 0.07)',
    chipBorder: 'rgba(251, 191, 36, 0.18)',
    chipHoverBackground: 'rgba(245, 158, 11, 0.11)',
    chipHoverBorder: 'rgba(252, 211, 77, 0.28)',
    starBadgeBackground: 'rgba(245, 158, 11, 0.14)',
    starBadgeBorder: 'rgba(251, 191, 36, 0.28)',
    cardBackground: 'rgba(251, 191, 36, 0.10)',
    cardBorder: 'rgba(251, 191, 36, 0.26)',
    cardHeight,
    compactUnratedBorder: 'rgba(156, 163, 175, 0.28)',
    compactUnratedBackground: 'rgba(107, 114, 128, 0.14)',
    compactUnratedHoverBackground: 'rgba(107, 114, 128, 0.20)',
    compactRatedBorder: 'rgba(251, 191, 36, 0.28)',
    compactRatedBackground: 'rgba(245, 158, 11, 0.14)',
    compactRatedHoverBackground: 'rgba(245, 158, 11, 0.20)',
    compactValue: '#fcd34d',
    compactFontSize: 12,
    compactIconSize: 14,
    focusStyle: {
      outlineStyle: 'solid',
      outlineWidth: 1,
      outlineColor: token('--color-accent', '#6366f1'),
    },
    fontSize: rem * (mobile ? 0.75 : 0.875),
    chipHeight: mobile ? 30 : 32,
    starBadgeSize: mobile ? 30 : 32,
    iconSize: mobile ? 14 : 16,
    paddingRight: mobile ? 6 : 12,
    gap: mobile ? 2 : 8,
    popupWidth: 250,
    popupRadius: 8,
    popupPadding: 12,
  };
}

function readLayout(host, props = {}) {
  const detail = host.closest('.detail-carousel-grid, .detail-flat-top');
  // A custom scale's chip is always the two-row card, like the provider score cards.
  if (props.ratingScale) return 'card';
  if (!detail) return 'pill';
  if (window.innerWidth < 768) return 'card';
  const carousel = host.closest('.detail-carousel-grid')?.querySelector('#detail-carousel-wrap');
  return carousel && carousel.childElementCount > 0 ? 'card' : 'pill';
}

function readAnchor(host, layout) {
  const trigger = host.querySelector('[role="button"]') || host;
  const rect = trigger.getBoundingClientRect();
  const width = 250;
  const preferred = layout === 'compact' ? rect.right - width : rect.left;
  const left = Math.max(8, Math.min(preferred, window.innerWidth - width - 8));
  const top = rect.bottom + 92 > window.innerHeight
    ? Math.max(8, rect.top - 88)
    : rect.bottom + 8;
  return { left, top };
}

function star(lit, size = 20) {
  return RatingStarIcon(lit, size);
}

// The server keeps the legacy chip as the fallback; React replaces it on mount.
// The write stays on htmx so the server's out-of-band chip and card swaps apply.
function Adapter({ host, props }) {
  const [value, setValue] = useState(props.value ?? null);
  const [favorited, setFavorited] = useState(Boolean(props.favorited));
  const [open, setOpen] = useState(false);
  const [anchor, setAnchor] = useState(null);
  const [palette, setPalette] = useState(() => readPalette(host));
  const [layout, setLayout] = useState(() => props.layout || readLayout(host, props));
  const wrapper = host.parentElement;

  useEffect(() => {
    const button = wrapper?.querySelector(':scope > button');
    const card = wrapper?.querySelector(':scope > .detail-personal-score-card');
    const hidden = [button, card].filter(Boolean).map(element => [element, element.style.display]);
    hidden.forEach(([element]) => { element.style.display = 'none'; });
    return () => hidden.forEach(([element, display]) => { element.style.display = display; });
  }, [wrapper]);

  useEffect(() => {
    const update = () => { setPalette(readPalette(host)); setLayout(props.layout || readLayout(host, props)); };
    update();
    const observer = new MutationObserver(update);
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ['class', 'style'] });
    const carousel = host.closest('.detail-carousel-grid')?.querySelector('#detail-carousel-wrap');
    if (carousel) observer.observe(carousel, { childList: true });
    const scheme = window.matchMedia('(prefers-color-scheme: dark)');
    const mobile = window.matchMedia('(max-width: 639.98px)');
    const narrow = window.matchMedia('(max-width: 767.98px)');
    scheme.addEventListener('change', update);
    mobile.addEventListener('change', update);
    narrow.addEventListener('change', update);
    return () => {
      observer.disconnect();
      scheme.removeEventListener('change', update);
      mobile.removeEventListener('change', update);
      narrow.removeEventListener('change', update);
    };
  }, [host, props.layout]);

  useEffect(() => {
    setValue(props.value ?? null);
  }, [props.value]);

  useEffect(() => {
    setFavorited(Boolean(props.favorited));
  }, [props.favorited, props.favoriteItemId]);

  useEffect(() => {
    if (!open) return undefined;
    const dismiss = () => setOpen(false);
    window.addEventListener('resize', dismiss);
    window.addEventListener('detail-score-row-scroll', dismiss);
    return () => {
      window.removeEventListener('resize', dismiss);
      window.removeEventListener('detail-score-row-scroll', dismiss);
    };
  }, [open]);

  function onOpenChange(next) {
    if (next) setAnchor(readAnchor(host, layout));
    setOpen(next);
  }

  // Custom rating scale: criterion values live here until Done, then post together.
  const scale = props.ratingScale || null;
  const [sheet, setSheet] = useState(false);
  const [shownText, setShownText] = useState(null);
  const [form, setForm] = useState(() => (scale ? { ...ratingFormValues(scale), score: props.value ?? '' } : {}));
  useEffect(() => {
    if (scale) setForm({ ...ratingFormValues(scale), score: props.value ?? '' });
  }, [props.postUrl, props.value, props.ratingScale]);
  const changeForm = (name, next) => setForm(current => ({ ...current, [name]: next }));
  const snapshot = useRef(form);
  const openSheet = () => { snapshot.current = form; setSheet(true); };
  function saveCriteria() {
    const summary = overallSummary(scale, form);
    setValue(summary.shown);
    setShownText(formatResult(summary.shown));
    window.htmx?.ajax('POST', props.postUrl, {
      source: host, swap: 'none',
      headers: { 'X-CSRFToken': props.csrfToken },
      values: { ...form, score: summary.manual ? form.score : '' },
    });
  }

  // The heart writes only tag membership. The score and the popup stay as they are,
  // and a failed write puts the previous state back.
  async function toggleFavorite(next) {
    const previous = favorited;
    setFavorited(next);
    try {
      const response = await fetch(props.favoriteUrl, {
        method: 'POST',
        credentials: 'same-origin',
        headers: {
          'X-CSRFToken': props.csrfToken,
          'Content-Type': 'application/x-www-form-urlencoded',
        },
        body: `item_id=${encodeURIComponent(props.favoriteItemId)}`,
      });
      if (!response.ok) throw new Error(`favorite failed: ${response.status}`);
    } catch {
      setFavorited(previous);
    }
  }

  function onSelect(score) {
    setValue(score);
    window.htmx?.ajax('POST', props.postUrl, {
      source: host, swap: 'none',
      headers: { 'X-CSRFToken': props.csrfToken },
      values: { score: score ?? value, toggle: true },
    });
  }

  return <><RatingChip
    scale={scale}
    onOpenSheet={openSheet}
    value={value}
    favorited={favorited}
    onFavoriteToggle={props.favoriteItemId ? toggleFavorite : undefined}
    scaleMax={props.scaleMax}
    displayValue={shownText ?? props.displayValue}
    cardDisplayValue={shownText ?? props.cardDisplayValue}
    derived={props.derived}
    layout={layout}
    labels={props.labels}
    renderStar={star}
    onSelect={onSelect}
    palette={palette}
    open={open}
    onOpenChange={onOpenChange}
    anchor={anchor} />
  {scale ? <RatingCriteriaSheet open={sheet} scale={scale} values={form} onChange={changeForm}
    onClose={() => { setSheet(false); saveCriteria(); }}
    onCancel={() => { setForm(snapshot.current); setSheet(false); }} palette={sheetPalette} subtitle={scale.name} /> : null}
  </>;
}

export function mountRatingChip(host, props) {
  return mountRoot(host, <Adapter host={host} props={props} />);
}

// One source's score (the shared detail chip), drawn inside the page's link to
// that source. The page lays sources out as cards on phones and beside a filled
// carousel, and as pills elsewhere; only the card layouts set the card width.
const SOURCE_ACCENTS = { backloggd: { fill: 'rgba(99, 102, 241, 0.10)', border: 'rgba(129, 140, 248, 0.26)' } };
const isCard = host => Boolean(getComputedStyle(host).getPropertyValue('--detail-card-width').trim());

function SourceScore({ host, chip, ScoreChip }) {
  const [card, setCard] = React.useState(() => isCard(host));
  React.useEffect(() => {
    const update = () => setCard(isCard(host));
    const grid = host.closest('.detail-carousel-grid');
    const observer = new MutationObserver(update);
    if (grid) observer.observe(grid, { childList: true, subtree: true });
    window.addEventListener('resize', update);
    return () => { observer.disconnect(); window.removeEventListener('resize', update); };
  }, [host]);
  const palette = { ...themePalette(['text', 'textSecondary', 'textMuted', 'surface', 'badgeBorder']), scoreAccents: SOURCE_ACCENTS };
  return <ScoreChip chip={chip} palette={palette} compact={!card}
    countStyle={{ fontWeight: '400', color: palette.textSecondary }}
    style={card ? { width: '100%', boxShadow: '0 4px 12px rgba(0, 0, 0, 0.12)' } : null} />;
}

export function mountScoreChip(host, props) {
  // Loaded only here, so rating chips elsewhere do not download the detail page
  // module. The server chip stays until it arrives.
  let dispose;
  let gone = false;
  import('./DetailPage').then(({ ScoreChip }) => {
    if (!gone) dispose = mountRoot(host, <SourceScore host={host} chip={props.chip} ScoreChip={ScoreChip} />);
  });
  return () => { gone = true; dispose?.(); };
}
