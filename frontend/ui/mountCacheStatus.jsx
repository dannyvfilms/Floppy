import React, { useEffect, useState } from 'react';
import { mountRoot } from '../settings/root';
import { CacheStatusCard } from './CacheStatusCard';
import { getCacheStatus } from './serviceWorkerStatus';
import { themePalette } from './themePalette';

const palette = themePalette([
  'text', 'textSecondary', 'textMuted', 'surface', 'surfaceStrong', 'surfaceMuted', 'border', 'success',
  'danger', 'badgeBorder', 'badgeBackground', 'badgeText', 'badgeHover', 'background:surface',
], {
  radius: 8,
  focusStyle: {},
});

function CacheStatusAdapter({ props }) {
  const [status, setStatus] = useState({ loading: true, supported: true });

  const refresh = async () => {
    setStatus(current => ({ ...current, loading: true }));
    const next = await getCacheStatus();
    setStatus({ ...next, loading: false });
  };

  useEffect(() => {
    let live = true;
    getCacheStatus().then(next => {
      if (live) setStatus({ ...next, loading: false });
    });
    return () => { live = false; };
  }, []);

  return <CacheStatusCard status={status} onRefresh={refresh} busy={status.loading}
    copy={props.labels} palette={{ ...palette, link: 'var(--color-link)' }} section icons={props.icons} />;
}

export function mountCacheStatus(host, props) {
  return mountRoot(host, <CacheStatusAdapter props={props} />);
}
