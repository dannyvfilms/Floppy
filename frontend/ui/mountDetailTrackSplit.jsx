import React, { useEffect, useState } from 'react';
import { useWindowDimensions } from 'react-native';
import { mountRoot } from '../settings/root';
import { DetailTrackSplit } from './DetailTrackSplit';
import { themePalette } from './themePalette';

// The server's button works before this one arrives, so its menu may already be open. Take that over: hiding it
// closed would make the menu vanish just as someone reaches for it.
function takeOpenMenu(host) {
  const state = window.Alpine?.$data?.(host);
  if (!state?.trackMenuOpen) return false;
  state.trackMenuOpen = false;
  return true;
}

function Adapter({ host, actions, startOpen }) {
  const [open, setOpen] = useState(startOpen);
  const [palette, setPalette] = useState(null);
  const [pending, setPending] = useState(false);
  const { width } = useWindowDimensions();
  useEffect(() => {
    const fallback = host.parentElement.querySelector('[data-track-split-fallback]');
    const updatePalette = () => {
      const css = getComputedStyle(document.documentElement);
      const token = (name, defaultValue) => css.getPropertyValue(name).trim() || defaultValue;
      setPalette({ ...themePalette(['accent', 'accentStrong', 'accentContrast:onAccentStrong']), hoveredAccent: 'var(--button-action-hover)',
        surfaceStrong: token('--color-surface-strong', '#27272a'),
        surfaceMuted: token('--color-surface-hover', '#3f3f46'),
        border: token('--color-surface-border', '#52525b'),
        textSecondary: token('--color-text-secondary', '#d4d4d8') });
    };
    updatePalette();
    const observer = new MutationObserver(updatePalette);
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ['class', 'style'] });
    const scheme = window.matchMedia('(prefers-color-scheme: dark)');
    // The visible button clicks a hidden fallback button, which is where HTMX
    // marks a request as running; mirror that here so a slow save is seen.
    const container = host.parentElement;
    const track = running => event => {
      if (event.detail?.requestConfig?.verb === 'post'
        && event.target.closest?.('[data-track-action-key]')) setPending(running);
    };
    const started = track(true);
    const finished = track(false);
    container.addEventListener('htmx:beforeRequest', started);
    container.addEventListener('htmx:afterRequest', finished);
    scheme.addEventListener('change', updatePalette);
    if (fallback) fallback.style.display = 'none';
    const dismiss = event => {
      if (event.type === 'keydown' ? event.key === 'Escape' : !host.contains(event.target)) setOpen(false);
    };
    document.addEventListener('pointerdown', dismiss);
    document.addEventListener('keydown', dismiss);
    return () => {
      if (fallback) fallback.style.display = '';
      observer.disconnect();
      container.removeEventListener('htmx:beforeRequest', started);
      container.removeEventListener('htmx:afterRequest', finished);
      scheme.removeEventListener('change', updatePalette);
      document.removeEventListener('pointerdown', dismiss);
      document.removeEventListener('keydown', dismiss);
    };
  }, [host]);
  if (!palette || !actions.length) return null;
  const run = action => {
    setOpen(false);
    host.parentElement.querySelector(`[data-track-split-fallback] [data-track-action-key="${action.key}"]`)?.click();
  };
  const icon = value => value === 'chevron-down' ? 'chevronDown' : value;
  const map = action => ({ ...action, icon: icon(action.icon),
    label: action.key === 'edit' && action === actions[0] ? host.dataset.statusLabel : action.label,
    onPress: () => run(action) });
  const rest = actions.slice(1);
  // Web keeps the anchored detail menu; native opens its existing adaptive sheet.
  const edit = rest.length > 1
    ? { label: host.dataset.moreLabel, icon: 'chevronDown', accessibilityState: { expanded: open }, onPress: () => setOpen(value => !value) }
    : rest.length ? { ...map(rest[0]), label: rest[0].key === 'edit' ? host.dataset.editLabel : rest[0].label } : null;
  return <DetailTrackSplit primary={{ ...map(actions[0]), busy: pending }} edit={edit} palette={palette} inline={width >= 768} horizontalPadding={20} secondaryWidth={40} secondaryIconSize={16}
    menu={rest.length > 1 ? rest.map(map) : []} menuOpen={open} />;
}

export function mountDetailTrackSplit(host, props) {
  return mountRoot(host, <Adapter host={host} actions={props} startOpen={takeOpenMenu(host)} />);
}
