import { uiText } from '../ui/uiText';
import React from 'react';
import { mountRoot } from '../settings/root';
import { readThemePalette } from '../providers/transport.web';
import { NetflixTriage } from '../ui/NetflixTriage';

// Web transport for the Netflix review island. The server keeps the routes
// and permissions; this adapter owns the requests.

async function request(url, { csrf, body } = {}) {
  const response = await fetch(url, {
    method: body ? 'POST' : 'GET',
    credentials: 'same-origin',
    headers: { Accept: 'application/json', 'Content-Type': 'application/json', 'X-CSRFToken': csrf || '' },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!response.ok) throw new Error(uiText('Something went wrong. Try again.'));
  return response.json();
}

export function mountNetflixReview(host, props) {
  const { urls, csrf, labels } = props;
  const withQuery = (url, params) => `${url}?${new URLSearchParams(params).toString()}`;
  const transport = {
    load: () => request(urls.groups),
    loadGroup: id => request(withQuery(urls.groups, { group: id })),
    preview: body => request(urls.preview, { csrf, body }),
    apply: items => request(urls.apply, { csrf, body: { items } }),
    dismiss: ids => request(urls.dismiss, { csrf, body: { row_ids: ids } }),
    restore: ids => request(urls.restore, { csrf, body: { row_ids: ids } }),
    history: () => request(urls.history),
    rematch: () => request(urls.rematch, { csrf, body: {} }),
    search: (query, mediaType) => request(withQuery(urls.search, { q: query, type: mediaType })),
  };
  return mountRoot(host, React.createElement(NetflixTriage, { transport, labels, palette: readThemePalette() }));
}
