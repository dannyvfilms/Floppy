import React, { useMemo, useState } from 'react';
import { mountRoot } from '../settings/root';
import { AnimeSeasonsPageView } from './AnimeSeasonsPageView';
import { animeSeasonsParams, applyAnimeSeasonsIntent } from './useAnimeSeasonsPage';
import { PageSlot, collectPageSlots } from '../ui/PageSlot.web';
import { themePalette } from '../ui/themePalette';

const palette = themePalette([
  'background', 'surface', 'surfaceStrong', 'surfaceMuted', 'surfaceHover', 'text', 'textSecondary', 'textMuted',
  'accent', 'accentStrong:accent', 'accentText', 'danger', 'disabled', 'overlay', 'border:surfaceBorder',
]);

// The server renders the page model and the media cards. The shared view owns
// the heading, filters and states; the cards stay server media cards
// (Track popup, status chip, hover actions) adopted through a page slot. A
// filter change loads the page for the new query.
function AnimeSeasonsPageAdapter({ host, props }) {
  const slots = useMemo(() => collectPageSlots(host), [host]);
  const [busy, setBusy] = useState(false);

  function go(intent) {
    const next = applyAnimeSeasonsIntent(props.query, intent);
    if (next === props.query) return;
    setBusy(true);
    const search = new URLSearchParams(animeSeasonsParams(next)).toString();
    window.location.assign(`${window.location.pathname}${search ? `?${search}` : ''}`);
  }

  return <AnimeSeasonsPageView page={props} palette={palette} busy={busy}
    content={<PageSlot source={slots['anime-seasons-content']} />}
    onChange={go}
    onOpenSettings={href => window.location.assign(href)}
    onRetry={() => window.location.reload()}
    testID="anime-seasons-page" />;
}

export function mountAnimeSeasonsPage(host, props) {
  return mountRoot(host, <AnimeSeasonsPageAdapter host={host} props={props} />);
}
