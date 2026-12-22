import React, { useEffect, useState } from 'react';
import { mountRoot } from '../settings/root';
import { DiscoverTabs } from '../discover/DiscoverScreen';

const palette = {
  textSecondary: 'var(--color-text-secondary)',
  surface: 'var(--color-surface)',
  border: 'var(--color-surface-border)',
  accent: 'var(--color-accent)',
  accentText: '#ffffff',
};

// The page's Alpine scope owns the selection (selectedMedia) and the switch
// (switchMedia); mirror it instead of keeping a second copy.
function Chips({ host, props }) {
  const [selected, setSelected] = useState(null);
  useEffect(() => {
    const Alpine = window.Alpine;
    if (!Alpine) return undefined;
    const runner = Alpine.effect(() => setSelected(Alpine.$data(host).selectedMedia));
    return () => Alpine.release(runner);
  }, [host]);
  return <DiscoverTabs items={props.items} label={props.label} selected={selected}
    palette={palette} onSelect={(value) => {
      // A chip with its own URL opens that page instead of switching the media type.
      const href = props.items.find(item => item.value === value)?.href;
      if (href) window.location.assign(href);
      else window.Alpine?.$data(host).switchMedia(value);
    }} />;
}

export function mountFilterChips(host, props) {
  return mountRoot(host, <Chips host={host} props={props} />);
}
