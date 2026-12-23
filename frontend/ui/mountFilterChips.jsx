import React, { useCallback, useEffect, useState } from 'react';
import { mountRoot } from '../settings/root';
import { DiscoverTabs } from '../discover/DiscoverScreen';

const palette = {
  textSecondary: 'var(--color-text-secondary)',
  surfaceStrong: 'var(--color-surface-strong)',
  border: 'var(--color-surface-border)',
  accent: 'var(--color-accent)',
  link: 'var(--color-link)',
  focusStyle: { outlineStyle: 'solid', outlineWidth: 2, outlineColor: 'var(--color-accent)', outlineOffset: -2 },
};

// The page's Alpine scope owns the selection (selectedMedia) and the switch
// (switchMedia); mirror it instead of keeping a second copy. The host is a
// `ui-scroll-row`, whose stylesheet fades the sides marked as holding more.
function Chips({ host, props }) {
  const [selected, setSelected] = useState(null);
  useEffect(() => {
    const Alpine = window.Alpine;
    if (!Alpine) return undefined;
    const runner = Alpine.effect(() => setSelected(Alpine.$data(host).selectedMedia));
    return () => Alpine.release(runner);
  }, [host]);
  const markEdges = useCallback(({ start, end }) => {
    host.toggleAttribute('data-more-start', start);
    host.toggleAttribute('data-more-end', end);
  }, [host]);
  return <DiscoverTabs items={props.items} label={props.label} selected={selected}
    palette={palette} onEdgeChange={markEdges}
    onSelect={value => window.Alpine?.$data(host).switchMedia(value)} />;
}

export function mountFilterChips(host, props) {
  return mountRoot(host, <Chips host={host} props={props} />);
}
