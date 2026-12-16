import React from 'react';
import { mountRoot } from '../settings/root';
import { readThemePalette, submitNativeForm } from '../providers/transport.web';
import { NetflixTriage } from '../ui/NetflixTriage';

// Web transport for the Netflix review island. The server keeps the routes,
// permissions and the no-JavaScript fallback; this adapter owns the requests.

async function request(url, { csrf, body } = {}) {
  const response = await fetch(url, {
    method: body ? 'POST' : 'GET',
    credentials: 'same-origin',
    headers: { Accept: 'application/json', 'Content-Type': 'application/json', 'X-CSRFToken': csrf || '' },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!response.ok) throw new Error('Something went wrong. Try again.');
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
    search: async (query, mediaType) => {
      const body = await request(withQuery(urls.search, { format: 'json', q: query, type: mediaType }));
      return (body.results || []).map(result => ({
        id: String(result.media_id), title: result.title, year: result.year, mediaType,
      }));
    },
  };
  return mountRoot(host, React.createElement(NetflixTriage, {
    transport,
    // The server header above the island already introduces the page.
    labels: { ...labels, intro: '' },
    palette: readThemePalette(),
    onOpenHistory: () => window.location.assign(urls.history),
    onRematch: () => submitNativeForm({ action: urls.rematch, csrf }),
  }));
}
