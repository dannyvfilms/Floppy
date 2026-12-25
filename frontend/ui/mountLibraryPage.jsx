import React from 'react';
import { mountRoot } from '../settings/root';
import { MusicLibrary } from '../pages/MusicLibrary';
import { LibraryPageView } from '../pages/LibraryPageView';
import { PageSlot, collectPageSlots } from './PageSlot.web';

const palette = {
  background: 'var(--color-page-bg)',
  surface: 'var(--color-surface)',
  surfaceStrong: 'var(--color-surface-strong)',
  surfaceMuted: 'var(--color-surface-muted)',
  border: 'var(--color-surface-border)',
  text: 'var(--color-text)',
  textSecondary: 'var(--color-text-secondary)',
  textMuted: 'var(--color-text-muted)',
  accent: 'var(--color-accent)',
  accentStrong: 'var(--color-accent)',
  accentText: 'var(--color-accent-contrast)',
  danger: 'var(--color-error-text)',
};

// The release library keeps its server heading, Alpine filter toolbar and htmx
// table/grid as the platform implementation. The shared view owns their order
// and the loading/empty/error framing, so no table, filter or column-menu
// behaviour is reimplemented in React.
function LibraryPageAdapter({ host, props }) {
  const slots = React.useMemo(() => collectPageSlots(host), [host]);
  return <LibraryPageView
    palette={palette}
    heading={<PageSlot source={slots['library-heading']} />}
    filterForm={<PageSlot source={slots['library-filter-form']} />}
    filters={<PageSlot source={slots['library-filters']} />}
    selection={<PageSlot source={slots['library-selection']} />}
    groupBanner={<PageSlot source={slots['library-group-banner']} />}
    content={<PageSlot source={slots['library-content']} />}
    bulkBar={<PageSlot source={slots['library-bulk-bar']} />}
    footer={<PageSlot source={slots['library-footer']} />}
    style={styles.root}
    testID={props?.testID || 'library-page'} />;
}

const styles = { root: { display: 'block', position: 'static', gap: 0 } };

function musicRequest({ url, csrf }) {
  return async (path, { method = 'GET', query, json } = {}) => {
    const target = new URL(url, window.location.href);
    target.pathname = target.pathname.replace(/library\/?$/, path.slice('/api/v1/music/'.length));
    if (query) target.search = new URLSearchParams(query).toString();
    const response = await fetch(target, {
      method,
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf },
      body: JSON.stringify(json),
    });
    if (!response.ok) throw new Error('Could not complete the music request. Please try again.');
    return response.status === 204 ? null : response.json();
  };
}

function musicNavigation() {
  return {
    initial: window.history.state?.music,
    push(music, previous) {
      window.history.replaceState({ ...window.history.state, music: previous }, '');
      window.history.pushState({ music }, '');
    },
    back: () => window.history.back(),
    subscribe(listener) {
      const change = event => listener(event.state?.music);
      window.addEventListener('popstate', change);
      return () => window.removeEventListener('popstate', change);
    },
  };
}

function MusicAdapter({ host, config }) {
  const request = React.useMemo(() => musicRequest(config), [config]);
  const navigation = React.useMemo(musicNavigation, []);
  // Retain the server library until the shared screen has mounted successfully.
  React.useLayoutEffect(() => {
    const slots = Object.values(collectPageSlots(host));
    slots.forEach(slot => { slot.hidden = true; });
    return () => slots.forEach(slot => { slot.hidden = false; });
  }, [host]);
  return <MusicLibrary palette={palette} request={request}
    resolveImage={src => src} navigation={navigation}
    onAdvanced={() => window.location.assign('?subview=artists')} />;
}

export function mountLibraryPage(host, props) {
  if (props?.music) {
    return mountRoot(host, <MusicAdapter host={host} config={props.music} />);
  }
  return mountRoot(host, <LibraryPageAdapter host={host} props={props} />);
}
