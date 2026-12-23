import React, { useEffect, useState } from 'react';
import { mountRoot } from '../settings/root';
import { DropdownItem } from './DropdownMenu';

// The web list page's "More list actions" rows. The server draws the dropdown and its links; these rows
// replace the links once the bundle loads, so without it the list can still be edited and exported.
const palette = {
  textSecondary: 'var(--color-text-secondary)', textMuted: 'var(--color-text-muted)',
  surfaceMuted: 'var(--color-surface-hover)', accent: 'var(--color-accent)', danger: 'var(--color-danger)',
};

// The pin is owned by savedViews.js, which wraps this menu in its `sidebarListPin` Alpine component.
const pinOf = host => window.Alpine?.$data(host.closest('[data-list-pin]') || host);

// The answer is a redirect whose message shows on the next page load, so load this page again.
async function post(url, csrfToken) {
  await fetch(url, { method: 'POST', credentials: 'same-origin', redirect: 'manual', headers: { 'X-CSRFToken': csrfToken } });
  window.location.reload();
}

function Menu({ host, props }) {
  const [pinned, setPinned] = useState(() => Boolean(pinOf(host)?.pinned));
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    const update = () => { const pin = pinOf(host); pin?.refresh?.(); setPinned(Boolean(pin?.pinned)); };
    update();
    window.addEventListener('sidebar-pins-changed', update);
    return () => window.removeEventListener('sidebar-pins-changed', update);
  }, [host]);
  const close = () => host.dispatchEvent(new CustomEvent('list-menu-close', { bubbles: true }));
  const actions = {
    edit: () => { close(); window.dispatchEvent(new CustomEvent('open-list-edit-modal')); },
    pin: () => { pinOf(host)?.toggle?.(); close(); },
    sync: entry => { setBusy(true); post(entry.url, props.csrfToken).catch(() => setBusy(false)); },
  };
  return <>{props.entries.map(entry => <DropdownItem key={entry.key} palette={palette} linkProps={entry.href ? { href: entry.href } : undefined}
    label={entry.key === 'pin' && pinned ? props.unpinLabel : entry.label} disabled={entry.key === 'sync' && busy}
    onPress={entry.href ? close : () => actions[entry.key](entry)} />)}</>;
}

export function mountListActionsMenu(host, props) {
  return mountRoot(host, <Menu host={host} props={props} />);
}
