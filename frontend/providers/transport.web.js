import { uiText } from '../ui/uiText.js';
// Browser transport for the universal provider views. The universal components
// never touch the DOM, so this adapter owns POSTs, redirects, clipboard access
// and confirmations. Native screens supply their own transport instead.

import { rootStyle } from '../ui/rootStyle.web';

function appendValues(form, values) {
  Object.entries(values || {}).forEach(([name, value]) => {
    if (value === undefined || value === null) return;
    if (typeof value === 'boolean') {
      if (!value) return;
      const input = document.createElement('input');
      input.type = 'hidden';
      input.name = name;
      input.value = 'on';
      form.appendChild(input);
      return;
    }
    const list = Array.isArray(value) || (typeof value === 'object' && typeof value.length === 'number')
      ? Array.from(value)
      : [value];
    list.forEach(entry => {
      if (entry === undefined || entry === null) return;
      if (typeof File !== 'undefined' && entry instanceof File) {
        const input = document.createElement('input');
        input.type = 'file';
        input.name = name;
        const transfer = new DataTransfer();
        transfer.items.add(entry);
        input.files = transfer.files;
        form.appendChild(input);
        return;
      }
      const input = document.createElement('input');
      input.type = 'hidden';
      input.name = name;
      input.value = String(entry);
      form.appendChild(input);
    });
  });
}

/**
 * Post the collected universal-form values through a real browser form. This
 * keeps the server's redirect, flash message and full-page refresh behavior,
 * and it is the only place provider credentials touch a POST body.
 */
export function submitNativeForm({ action, csrf, returnTo, values, encType }) {
  if (!action) throw new Error(uiText('This action is not configured.'));
  const form = document.createElement('form');
  form.method = 'post';
  form.action = action;
  form.style.display = 'none';
  if (encType) form.enctype = encType;
  if (csrf) {
    const token = document.createElement('input');
    token.type = 'hidden';
    token.name = 'csrfmiddlewaretoken';
    token.value = csrf;
    form.appendChild(token);
  }
  if (returnTo) {
    const next = document.createElement('input');
    next.type = 'hidden';
    next.name = 'next';
    next.value = returnTo;
    form.appendChild(next);
  }
  appendValues(form, values);
  document.body.appendChild(form);
  form.submit();
  // Navigation takes over; keep the caller's pending state until it does.
  return new Promise(() => {});
}

/** Save import preferences the way the legacy card did: 204, no navigation. */
export async function savePreferenceValues({ url, csrf, values }) {
  if (!url) throw new Error(uiText('This action is not configured.'));
  const body = new URLSearchParams({
    import_frequency: values.frequency || '',
    import_time: values.time || '',
    import_mode: values.mode || '',
    watchlist_status: values.watchlistStatus || '',
    watchlist_tag: values.watchlistTag || '',
    csrfmiddlewaretoken: csrf || '',
  });
  if (values.clzWishlistStatus !== undefined) body.set('clz_wishlist_status', values.clzWishlistStatus || '');
  if (values.clzWishlistTag !== undefined) body.set('clz_wishlist_tag', values.clzWishlistTag || '');
  const response = await fetch(url, {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'X-CSRFToken': csrf || '', Accept: 'application/json' },
    body,
  });
  if (response.status !== 204 && !response.ok) throw new Error(uiText('Could not save preferences. Try again.'));
}

// A connection's on/off schedule: the field is posted only when it is on.
export async function saveConnectionChoice({ url, csrf, post, values }) {
  if (!url) throw new Error(uiText('This action is not configured.'));
  const body = new URLSearchParams({ ...post.hidden, csrfmiddlewaretoken: csrf || '' });
  if (values.frequency === post.onValue) body.set(post.field, 'on');
  const response = await fetch(url, {
    method: 'POST', credentials: 'same-origin', headers: { 'X-CSRFToken': csrf || '' }, body,
  });
  if (!response.ok) throw new Error(uiText('Could not save preferences. Try again.'));
}

export async function copyText(text) {
  if (!text) return;
  if (!navigator.clipboard?.writeText) throw new Error(uiText('Clipboard unavailable'));
  await navigator.clipboard.writeText(text);
}

export function confirmAction(message) {
  return window.confirm(message);
}

/** Browser-only picker, invoked from the active user gesture. */
export function pickBrowserFiles({ accept = '', multiple = false } = {}) {
  return new Promise(resolve => {
    const input = document.createElement('input');
    input.type = 'file';
    input.accept = accept;
    input.multiple = Boolean(multiple);
    input.setAttribute('aria-hidden', 'true');
    Object.assign(input.style, { position: 'fixed', left: '-9999px', width: '1px', height: '1px' });
    let done = false;
    const finish = () => {
      if (done) return;
      done = true;
      const files = Array.from(input.files || []);
      input.remove();
      resolve({ files });
    };
    input.addEventListener('change', finish, { once: true });
    input.addEventListener('cancel', finish, { once: true });
    document.body.appendChild(input);
    input.click();
  });
}

/** Read the page's theme tokens so universal components follow the browser theme. */
export function readThemePalette() {
  const css = rootStyle();
  const token = (name, fallback) => (css.getPropertyValue(name) || '').trim() || fallback;
  return {
    background: token('--color-surface', '#27272a'),
    surface: token('--color-surface', '#27272a'),
    surfaceStrong: token('--color-surface-strong', '#3f3f46'),
    surfaceMuted: token('--color-surface-muted', '#52525b'),
    border: token('--color-surface-border', '#3f3f46'),
    text: token('--color-text', '#fafafa'),
    textSecondary: token('--color-text-secondary', '#d4d4d8'),
    textMuted: token('--color-text-muted', '#a1a1aa'),
    link: token('--color-link', '#818cf8'),
    accent: token('--color-accent', '#6366f1'),
    accentStrong: token('--color-accent', '#4f46e5'),
    accentText: token('--color-accent-contrast', '#ffffff'),
    danger: token('--color-error-text', '#ef4444'),
    success: token('--color-success-text', '#10b981'),
    warning: token('--color-warning-text', '#f59e0b'),
    focus: token('--color-accent', '#6366f1'),
    infoBadgeText: token('--color-info-text', '#c7d2fe'),
    // Chips and status badges read these; without them a neutral badge drew a black border.
    badgeBorder: token('--color-surface-border', '#52525b'),
    badgeBackground: token('--color-surface-strong', '#3f3f46'),
    badgeText: token('--color-text-secondary', '#d4d4d8'),
    badgeHover: token('--color-surface-muted', '#52525b'),
    radius: 'var(--theme-radius, 18px)',
    focusStyle: {},
  };
}

/** Call the app's own JSON API with the signed-in session, as the device-code link flow does. */
export async function linkRequest({ url, method = 'POST', csrf, values }) {
  if (new URL(url, window.location.href).origin !== window.location.origin) throw new Error(uiText('This action must use the same Floppy server.'));
  const response = await fetch(url, {
    method,
    credentials: 'same-origin',
    headers: { 'X-CSRFToken': csrf || '', Accept: 'application/json', 'Content-Type': 'application/json' },
    body: method === 'GET' ? undefined : JSON.stringify(values || {}),
  });
  let body = {};
  try { body = await response.json(); } catch { /* an empty reply is handled below */ }
  if (!response.ok) throw new Error(body.detail || body.error || uiText('Something went wrong. Try again.'));
  return body;
}

/** The `request(path, { method, body, query })` the shared provider actions expect, over the signed-in session. */
export const sessionRequest = csrf => (path, { method = 'GET', body, query } = {}) => {
  const params = new URLSearchParams(Object.entries(query || {}).filter(([, value]) => value !== undefined && value !== ''));
  return linkRequest({ url: `${path}${params.size ? `?${params}` : ''}`, method, csrf, values: body });
};

/** A session view that answers JSON: POST the values as a form, or GET with none. Lists repeat their name. */
export async function formRequest({ url, csrf, values, query }) {
  const target = new URL(url, window.location.href);
  if (target.origin !== window.location.origin) throw new Error(uiText('This action must use the same Floppy server.'));
  Object.entries(query || {}).forEach(([name, value]) => target.searchParams.set(name, value));
  const response = await fetch(target, {
    method: values ? 'POST' : 'GET',
    credentials: 'same-origin',
    headers: { 'X-CSRFToken': csrf || '', Accept: 'application/json' },
    body: values ? new URLSearchParams(Object.entries(values).flatMap(([name, value]) => (
      Array.isArray(value) ? value.map(entry => [name, entry]) : [[name, value]]))) : undefined,
  });
  return response.json();
}

/** One step of a tracker sync. Starting a sync is a real form post, so the page reloads with the server's message. */
export async function trackerRequest(model, step, { values, query } = {}) {
  const url = model.urls[step];
  if (step === 'sync' || step === 'retry') return submitNativeForm({ action: url, csrf: model.csrf, returnTo: model.next, values });
  const reply = await formRequest({ url, csrf: model.csrf, values, query });
  if (reply?.error) throw new Error(reply.error);
  return reply;
}

export function openExternal(url) {
  if (url) window.open(url, '_blank', 'noopener,noreferrer');
}
