import React, { useState } from 'react';
import { mountRoot } from '../settings/root';
import { Button } from './Button';
import { ModalSheet } from './Modal';
import { AlbumMergePicker } from './MusicParts';
import { palette } from './mountCollectionCopyFields';
import { createRemoteMusicActions, mapAlbumMergeCandidates, mapAlbumMergePlan } from '../../expo/app/data/musicTransportCore';

// Web adapter for the superuser-only "Merge albums" action: the shared picker over the same
// /api/v1 merge endpoints the app uses, with the browser's session cookie and CSRF token.
function csrfToken() {
  return document.cookie.split('; ').find(part => part.startsWith('csrftoken='))?.split('=')[1] || '';
}

async function request(path, { method = 'GET', json } = {}) {
  const response = await fetch(path, {
    method,
    credentials: 'same-origin',
    headers: { Accept: 'application/json', 'X-CSRFToken': csrfToken(), ...(json ? { 'Content-Type': 'application/json' } : {}) },
    body: json ? JSON.stringify(json) : undefined,
  });
  if (!response.ok) throw new Error(String(response.status));
  return response.status === 204 ? null : response.json();
}

const actions = createRemoteMusicActions(request);

// The first two same-title albums are the likeliest pair, so Preview works on open.
function firstPair(groups) {
  const albums = groups[0]?.albums || [];
  return { sourceId: albums[1]?.id ?? null, survivorId: albums[0]?.id ?? null };
}

function AlbumMergeIsland({ artistId, artistName, label, title }) {
  const [state, setState] = useState(null);
  const patch = values => setState(current => (current ? { ...current, ...values } : current));

  async function open() {
    setState({ groups: [], sourceId: null, survivorId: null, plan: null, busy: true, error: '' });
    try {
      const groups = mapAlbumMergeCandidates(await actions.loadAlbumMergeCandidates({ artistId }));
      patch({ groups, ...firstPair(groups), busy: false });
    } catch {
      patch({ busy: false, error: 'Duplicate albums could not be loaded.' });
    }
  }

  const pick = side => id => setState(current => {
    const next = { ...current, plan: null, error: '' };
    if (side === 'source') { next.sourceId = id; if (next.survivorId === id) next.survivorId = null; }
    else { next.survivorId = id; if (next.sourceId === id) next.sourceId = null; }
    return next;
  });

  async function preview() {
    patch({ busy: true, error: '' });
    try {
      const plan = mapAlbumMergePlan(await actions.previewAlbumMerge({ artistId, sourceAlbumId: state.sourceId, survivorAlbumId: state.survivorId }));
      patch({ busy: false, plan });
    } catch {
      patch({ busy: false, error: 'The merge preview could not be loaded.' });
    }
  }

  async function confirm() {
    patch({ busy: true, error: '' });
    try {
      await actions.mergeAlbums({ artistId, sourceAlbumId: state.sourceId, survivorAlbumId: state.survivorId });
      window.location.reload();
    } catch {
      patch({ busy: false, plan: null, error: 'This merge is blocked now; preview it again.' });
    }
  }

  return <>
    <Button label={label} tone="surface" onPress={open} />
    <ModalSheet open={Boolean(state)} title={title} subtitle={artistName} palette={palette} onClose={() => setState(null)}>
      <AlbumMergePicker palette={palette} groups={state?.groups || []} sourceId={state?.sourceId} survivorId={state?.survivorId}
        plan={state?.plan} busy={Boolean(state?.busy)} error={state?.error || ''}
        onPickSource={pick('source')} onPickSurvivor={pick('survivor')} onPreview={preview} onConfirm={confirm} />
    </ModalSheet>
  </>;
}

export function initAlbumMerge(scope = document) {
  scope.querySelectorAll('[data-album-merge-root]').forEach(host => {
    if (host.dataset.albumMergeMounted === 'true') return;
    host.dataset.albumMergeMounted = 'true';
    mountRoot(host, <AlbumMergeIsland artistId={host.dataset.artistId} artistName={host.dataset.artistName}
      label={host.dataset.label} title={host.dataset.title} />);
  });
}

if (typeof document !== 'undefined') {
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', () => initAlbumMerge(), { once: true });
  else initAlbumMerge();
}
