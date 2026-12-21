import { uiText } from './uiText';
import React, { useEffect, useMemo, useState } from 'react';
import { mountRoot } from '../settings/root';
import { RequestPanel } from './IntegrationPanels';
import { linkProps, palette } from './mountIntegrationPanels';
import { createWebRequest } from './webRequest.web';

// Web adapter: the session-authenticated API the app also uses.
function createCall(csrfToken) {
  const request = createWebRequest({ csrfToken });
  return (url, body) => request(url, body === undefined ? {} : { method: 'POST', body }).catch(error => {
    throw new Error(error.detail || uiText('Could not load. Try again shortly.'));
  });
}

function WebRequestPanel({ host, plexUrl, plexLogo, seerrUrl, seerrLogo, csrfToken }) {
  const [refreshKey, setRefreshKey] = useState(0);
  useEffect(() => {
    const refresh = () => setRefreshKey(key => key + 1);
    host.addEventListener('request-panel-refresh', refresh);
    return () => host.removeEventListener('request-panel-refresh', refresh);
  }, [host]);
  const call = useMemo(() => createCall(csrfToken), [csrfToken]);
  return <RequestPanel refreshKey={refreshKey} variant="web" palette={palette} linkProps={linkProps}
    plex={plexUrl ? { logo: plexLogo, load: () => call(plexUrl), toggle: () => call(plexUrl, {}) } : null}
    seerr={seerrUrl ? {
      logo: seerrLogo,
      load: () => call(seerrUrl),
      request: seasons => call(seerrUrl, seasons.length ? { seasons } : {}),
    } : null} />;
}

export function mountRequestPanel(host, props) {
  return mountRoot(host, <WebRequestPanel host={host} {...props} />);
}
