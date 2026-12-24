import React, { useEffect, useMemo, useRef, useState } from 'react';
import { mountRoot } from '../settings/root';
import { RatingsPageView } from './RatingsPageView';
import { useRatingSettings } from './useRatingSettings';
import { useRatingsPage } from './useRatingsPage';
import { useRatingSession } from './useRatingSession';
import { usePalette } from '../ui/ProgressDetailTheme.web';
import { useMobileGridLayout } from '../ui/shelfWidth.web';
import { RatingStarIcon } from '../ui/RatingStarIcon.web';
import { rootStyle } from '../ui/rootStyle.web';
import { createWebRequest } from '../ui/webRequest.web';
import { CRITERION_PREFIX, clampValue } from '../ui/ratingScaleModel';
import { fromDisplay, setCriterion, setOverall, toDisplay, toggleHalf, typeDigit } from '../ui/ratingSessionModel';

// Each arrow points at its answer on screen.
const COMPARE_KEYS = { ArrowLeft: 'more', ArrowDown: 'same', ArrowRight: 'less' };
const DIRECT_HINT = 'Number keys rate, . adds a half, Enter confirms, S skips, Z undoes.';
const CRITERIA_HINT = 'Number keys fill each criterion, arrow keys move between them, Enter confirms, S skips, Z undoes.';
const COMPARE_HINT = 'Left or right arrow picks a side, down arrow is about the same, Enter uses the rating so far, S if you don’t remember, Z goes back.';
const RESULT_HINT = 'Enter confirms, S skips, Z goes back.';

// Keyboard rating is web-only: the native app has no hardware-key layer, and its
// stars, number wheel and buttons cover the same steps.
function handleKey(event, state) {
  const { key } = event;
  const node = event.target;
  const typing = node instanceof Element && node.matches('input, textarea, select, [contenteditable="true"]');
  if (key === 'Escape') { state.end(); return true; }
  if (key === 'Enter') {
    // Enter on a focused button presses that button; on a star it would clear the rating just given.
    const button = node instanceof Element && node.closest('a, button, [role="button"], [role="tab"]');
    if (button && !button.hasAttribute('aria-pressed')) return false;
    if (state.mode === 'compare' && state.compare.status !== 'done') state.settleNow();
    else state.confirm();
    return true;
  }
  if (typing || !state.row) {
    if (!typing && key.toLowerCase() === 'z') { state.undo(); return true; }
    return false;
  }
  const letter = key.toLowerCase();
  if (letter === 'z' || key === 'Backspace') { state.undo(); return true; }
  if (state.mode === 'compare' && state.compare.status !== 'done') {
    if (COMPARE_KEYS[key]) { state.answer(COMPARE_KEYS[key]); return true; }
    if (letter === 's') { state.answer('skip'); return true; }
    return false;
  }
  if (letter === 's') { state.skip(); return true; }
  if (state.mode === 'compare') return false;

  const { scale, draft } = state;
  const criteria = scale.custom?.criteria;
  if (criteria && (key === 'ArrowDown' || key === 'ArrowUp')) {
    state.setActive(Math.min(criteria.length - 1, Math.max(0, state.active + (key === 'ArrowDown' ? 1 : -1))));
    return true;
  }
  const criterion = criteria ? criteria[state.active] : { min: 1, max: scale.max };
  const value = criteria ? draft[CRITERION_PREFIX + criterion.id] : toDisplay(state.score, scale) ?? '';
  const write = next => state.change(criteria ? setCriterion(draft, criterion.id, next)
    : setOverall(draft, fromDisplay(next, scale), scale));
  if (/^\d$/.test(key)) {
    const typed = typeDigit(criterion, value, Number(key));
    if (!typed) return false;
    write(typed.value);
    if (criteria && typed.complete) state.setActive(Math.min(criteria.length - 1, state.active + 1));
    return true;
  }
  if (value === '') return false;
  if (key === '.' && (state.scale.custom || state.scale.decimals)) { write(toggleHalf(criterion, value)); return true; }
  if (key === 'ArrowRight' || key === 'ArrowLeft') {
    write(clampValue(criterion, Number(value) + (key === 'ArrowRight' ? 0.5 : -0.5)));
    return true;
  }
  return false;
}

function usePagePalette() {
  const base = usePalette();
  return useMemo(() => {
    const css = rootStyle();
    const token = (name, fallback) => css.getPropertyValue(name).trim() || fallback;
    return {
      ...base,
      light: css.colorScheme === 'light',
      border: base.surfaceBorder,
      accent: token('--color-accent', '#6366f1'),
      accentStrong: token('--color-accent-strong', '#4f46e5'),
      accentContrast: token('--color-accent-contrast', '#ffffff'),
      accentText: token('--color-accent-contrast', '#ffffff'),
      link: token('--color-link', '#818cf8'),
      danger: token('--color-error-text', '#ef4444'),
      radiusSmall: 6,
    };
  }, [base]);
}

function open(row) {
  if (row.url) window.open(row.url, '_blank', 'noopener');
}

function Session({ page, request, palette }) {
  const state = useRatingSession({ request, session: page.session, onEnd: page.endSession });
  const latest = useRef(state);
  latest.current = state;
  const [keyboard] = useState(() => window.matchMedia('(hover: hover) and (pointer: fine)').matches);

  useEffect(() => {
    window.scrollTo(0, 0);
    const onKey = event => {
      if (event.defaultPrevented || event.metaKey || event.ctrlKey || event.altKey) return;
      // An open menu or dialog owns the keyboard.
      if (document.querySelector('[role="dialog"], [aria-modal="true"]')) return;
      if (event.repeat && !event.key.startsWith('Arrow')) return;
      if (handleKey(event, latest.current)) { event.preventDefault(); event.stopPropagation(); }
    };
    window.addEventListener('keydown', onKey, true);
    // Back leaves the session, not the page.
    window.history.pushState({ ratingSession: true }, '');
    const onBack = () => latest.current.end();
    window.addEventListener('popstate', onBack);
    return () => {
      window.removeEventListener('keydown', onKey, true);
      window.removeEventListener('popstate', onBack);
      if (window.history.state?.ratingSession) window.history.back();
    };
  }, []);

  const hint = state.mode === 'compare' ? state.compare.status === 'done' ? RESULT_HINT : COMPARE_HINT : state.scale.custom ? CRITERIA_HINT : state.scale.decimals ? DIRECT_HINT : DIRECT_HINT.replace(' . adds a half,', '');
  return <RatingsPageView page={page} session={state} palette={palette} renderStar={RatingStarIcon} onOpenTitle={open} newTab
    keyboardHint={keyboard ? hint : undefined} testID="ratings-page" />;
}

function RatingsPageAdapter({ csrfToken }) {
  const palette = usePagePalette();
  const mobileGridLayout = useMobileGridLayout();
  const request = useMemo(() => createWebRequest({ csrfToken }), [csrfToken]);
  const page = useRatingsPage({ request, initial: useMemo(() => Object.fromEntries(new URLSearchParams(window.location.search)), []) });
  const settings = useRatingSettings({ request, onChange: page.refresh });
  const search = new URLSearchParams(page.route).toString();
  useEffect(() => {
    if (page.session) return;
    window.history.replaceState(window.history.state, '', `${window.location.pathname}${search ? `?${search}` : ''}`);
  }, [search, page.session]);
  return page.session ? <Session page={page} request={request} palette={palette} />
    : <RatingsPageView page={page} settings={settings} palette={palette} mobileGridLayout={mobileGridLayout} testID="ratings-page" />;
}

export function mountRatingsPage(host, props = {}) {
  return mountRoot(host, <RatingsPageAdapter {...props} />);
}
