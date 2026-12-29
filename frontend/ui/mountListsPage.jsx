import React from 'react';
import { mountRoot } from '../settings/root';
import { ListsPageView } from '../pages/ListsPageView';
import { PageSlot, collectPageSlots } from './PageSlot.web';
import { themePalette } from './themePalette';

const palette = themePalette([
  'background', 'surface', 'surfaceStrong', 'surfaceMuted', 'border', 'text', 'textSecondary', 'textMuted',
  'accent', 'accentText', 'danger', 'accentStrong:accent',
]);

// The release Lists hub keeps its server search/filter toolbar, htmx card grid
// and Alpine create/import modals. The shared view owns the heading, search,
// results and dialog order plus the empty/loading/error framing.
function ListsPageAdapter({ host, props }) {
  const slots = React.useMemo(() => collectPageSlots(host), [host]);
  // Web imports navigate (including Trakt OAuth). Preserve the browser's
  // multipart body and redirects while guarding the adopted dialog until
  // navigation completes. A history restore must allow another attempt.
  React.useEffect(() => {
    let pending;
    let buttons;
    function release() {
      if (!pending) return;
      pending.removeAttribute('aria-busy');
      buttons.forEach(button => { button.disabled = false; });
      pending = null;
    }
    function submit(event) {
      const dialog = event.target.closest('[data-list-import]');
      if (!dialog || event.defaultPrevented) return;
      if (pending) {
        event.preventDefault();
        return;
      }
      pending = dialog;
      dialog.setAttribute('aria-busy', 'true');
      buttons = dialog.querySelectorAll('button:enabled');
      buttons.forEach(button => { button.disabled = true; });
    }
    host.addEventListener('submit', submit);
    window.addEventListener('pageshow', release);
    window.navigation?.addEventListener('navigateerror', release);
    return () => {
      host.removeEventListener('submit', submit);
      window.removeEventListener('pageshow', release);
      window.navigation?.removeEventListener('navigateerror', release);
      release();
    };
  }, [host]);
  return <ListsPageView
    palette={palette}
    heading={<PageSlot source={slots['lists-heading']} />}
    search={<PageSlot source={slots['lists-search']} />}
    content={<PageSlot source={slots['lists-content']} />}
    dialogs={<PageSlot source={slots['lists-dialogs']} />}
    footer={<PageSlot source={slots['lists-footer']} />}
    style={styles.root}
    testID={props?.testID || 'lists-page'} />;
}

const styles = { root: { display: 'block', position: 'static', gap: 0 } };

export function mountListsPage(host, props) {
  return mountRoot(host, <ListsPageAdapter host={host} props={props} />);
}
