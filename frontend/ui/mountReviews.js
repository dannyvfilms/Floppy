// An adapter only: createElement, no presentation of its own.
import { createElement as h, useState } from 'react';
import { mountRoot } from '../settings/root';
import { ReviewList, ReviewPanel } from './Reviews';
import { rootStyle } from './rootStyle.web';
import { shareLink } from './shareLink.web';

function readPalette() {
  const css = rootStyle();
  const token = (name, fallback) => css.getPropertyValue(name).trim() || fallback;
  return {
    surface: token('--color-surface', '#27272a'),
    surfaceStrong: token('--color-surface-strong', '#3f3f46'),
    surfaceMuted: token('--color-surface-hover', '#52525b'),
    border: token('--color-surface-border', '#3f3f46'),
    text: token('--color-text', '#fafafa'),
    textSecondary: token('--color-text-secondary', '#d4d4d8'),
    textMuted: token('--color-text-muted', '#a1a1aa'),
    accent: token('--color-accent', '#6366f1'),
    accentStrong: token('--color-accent-strong', '#4f46e5'),
    accentContrast: '#ffffff',
    danger: token('--color-error-text', '#f87171'),
    inputBackground: token('--color-page-bg', '#18181b'),
  };
}

function ListAdapter({ props }) {
  const [palette] = useState(readPalette);
  return h(ReviewList, { ...props, palette, linkProps: review => ({ href: review.href }) });
}

function PanelAdapter({ props }) {
  const [palette] = useState(readPalette);
  const [owner, setOwner] = useState(props.owner);
  const [url, setUrl] = useState(props.url);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [shared, setShared] = useState('');
  const { labels } = props;

  // Settings apply as they change; a refusal puts the old choice back.
  async function save(fields) {
    const previous = owner;
    setOwner(current => ({ ...current, ...fields.owner }));
    setBusy(true);
    setError('');
    setShared('');
    try {
      const response = await window.fetch(window.location.pathname, {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'X-CSRFToken': props.csrfToken, Accept: 'application/json' },
        body: new URLSearchParams(fields.body),
      });
      if (!response.ok) throw new Error('Save failed');
      const result = await response.json();
      if (result.redirect) window.location.assign(result.redirect);
      else setUrl(result.url);
    } catch {
      setOwner(previous);
      setError(labels.saveFailed);
    } finally {
      setBusy(false);
    }
  }

  const change = next => {
    const state = { ...owner, ...next };
    save({ owner: next, body: {
      action: 'save',
      review_visibility: state.visibility,
      ...(state.spoilers ? { review_contains_spoilers: 'on' } : {}),
    } });
  };
  const share = url ? () => shareLink(url)
    .then(result => setShared(result === 'copied' ? labels.share.copied : ''))
    .catch(() => setShared(labels.share.shareFailed)) : undefined;

  return h(ReviewPanel, {
    owner, busy, error, labels, palette,
    shareLabel: shared || labels.share.share,
    onShare: share,
    onVisibilityChange: visibility => change({ visibility }),
    onSpoilersChange: spoilers => change({ spoilers }),
    onRemove: () => save({ owner: {}, body: { action: 'delete' } }),
  });
}

export function mountReviewList(host, props) {
  return mountRoot(host, h(ListAdapter, { props }));
}

export function mountReviewPanel(host, props) {
  return mountRoot(host, h(PanelAdapter, { props }));
}
