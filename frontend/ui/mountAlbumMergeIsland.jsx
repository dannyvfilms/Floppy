import { uiMessage, uiText } from './uiText';
import React, { useRef, useState } from 'react';
import { View } from 'react-native';
import { mountRoot } from '../settings/root';
import { RatingSheet } from './RatingSheet';
import { ConfirmDialog } from '../settings/ConfirmDialog';
import { actionIcons } from './actionIcons';
import { DropdownItem, DropdownMenu } from './DropdownMenu';
import { IconButton } from './IconButton';
import { AlbumMergePicker } from './MusicParts';
import { palette as pagePalette } from './mountCollectionCopyFields';
import { createRemoteMusicActions, mapAlbumMergeCandidates, mapAlbumMergePlan } from '../../expo/app/data/musicTransportCore';

// Web follows the page theme's corner for the sheet's buttons; the shared Button reads it from the palette.
const palette = { ...pagePalette, radiusSmall: 'var(--theme-radius, 6px)' };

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

function AlbumMergeIsland({ artistId, artistName, title }) {
  const [state, setState] = useState(null);
  const [asking, setAsking] = useState(false);
  const [menu, setMenu] = useState({ open: false, anchor: null });
  const trigger = useRef(null);
  const patch = values => setState(current => (current ? { ...current, ...values } : current));

  async function open() {
    setState({ groups: [], sourceId: null, survivorId: null, plan: null, busy: true, error: '' });
    try {
      const groups = mapAlbumMergeCandidates(await actions.loadAlbumMergeCandidates({ artistId }));
      patch({ groups, ...firstPair(groups), busy: false });
    } catch {
      patch({ busy: false, error: uiText('Duplicate albums could not be loaded.') });
    }
  }

  const pick = side => id => setState(current => {
    // busy is cleared too: a preview still in flight for the old pair is ignored below.
    const next = { ...current, plan: null, error: '', busy: false };
    if (side === 'source') { next.sourceId = id; if (next.survivorId === id) next.survivorId = null; }
    else { next.survivorId = id; if (next.sourceId === id) next.sourceId = null; }
    return next;
  });

  async function preview() {
    const { sourceId, survivorId } = state;
    patch({ busy: true, error: '' });
    // A preview answers only the pair it was asked about; the person may have chosen another while it ran.
    const stillAsked = now => now && now.sourceId === sourceId && now.survivorId === survivorId;
    try {
      const plan = mapAlbumMergePlan(await actions.previewAlbumMerge({ artistId, sourceAlbumId: sourceId, survivorAlbumId: survivorId }));
      setState(now => (stillAsked(now) ? { ...now, busy: false, plan } : now));
    } catch {
      setState(now => (stillAsked(now) ? { ...now, busy: false, error: uiText('The merge preview could not be loaded.') } : now));
    }
  }

  async function runMerge() {
    patch({ busy: true, error: '' });
    try {
      await actions.mergeAlbums({ artistId, sourceAlbumId: state.sourceId, survivorAlbumId: state.survivorId });
      window.location.reload();
    } catch {
      patch({ busy: false, plan: null, error: uiText('This merge is blocked now; preview it again.') });
    }
  }

  return <>
    <View ref={trigger} collapsable={false}>
      <IconButton icon={actionIcons.ellipsis} label={uiText("More actions")} size={44} palette={palette}
        style={{ borderRadius: 12, borderWidth: 1, borderColor: palette.border }}
        onPress={() => {
          if (trigger.current?.measureInWindow) {
            trigger.current.measureInWindow((x, y, width, height) => setMenu({ open: true, anchor: { x, y, width, height } }));
          } else setMenu({ open: true, anchor: null });
        }} />
    </View>
    <DropdownMenu open={menu.open} anchor={menu.anchor} palette={palette} closeLabel={uiText("Close menu")}
      onClose={() => setMenu(current => ({ ...current, open: false }))}>
      <DropdownItem label={uiText("Merge albums")} palette={palette} onPress={() => { setMenu(current => ({ ...current, open: false })); open(); }} />
    </DropdownMenu>
    <RatingSheet open={Boolean(state)} title={title} subtitle={artistName} palette={palette} onClose={() => setState(null)}
      primaryLabel={uiText("Merge")} primaryBusy={Boolean(state?.busy)} primaryDisabled={!state?.plan?.eligible || Boolean(state?.busy)} onPrimary={() => setAsking(true)}>
      <AlbumMergePicker palette={palette} groups={state?.groups || []} sourceId={state?.sourceId} survivorId={state?.survivorId}
        plan={state?.plan} busy={Boolean(state?.busy)} error={state?.error || ''}
        onPickSource={pick('source')} onPickSurvivor={pick('survivor')} onPreview={preview} />
    </RatingSheet>
    <ConfirmDialog visible={asking} title={uiText("Merge albums?")} palette={palette} confirmLabel={uiText("Merge")}
      message={uiMessage('“%(value_1)s” will be removed and its plays moved to the album you keep. This cannot be undone.', state?.plan?.source?.title || uiText('This album'))}
      onCancel={() => setAsking(false)} onConfirm={() => { setAsking(false); runMerge(); }} />
  </>;
}

export function initAlbumMerge(scope = document) {
  scope.querySelectorAll('[data-album-merge-root]').forEach(host => {
    if (host.dataset.albumMergeMounted === 'true') return;
    host.dataset.albumMergeMounted = 'true';
    mountRoot(host, <AlbumMergeIsland artistId={host.dataset.artistId} artistName={host.dataset.artistName}
      title={host.dataset.title} />);
  });
}

if (typeof document !== 'undefined') {
  // A boosted navigation swaps in a new root but does not evaluate this module URL again, so a later artist page
  // would lose its menu; htmx announces each swapped subtree and the window flag keeps the listener single.
  if (!window.__albumMergeBound) {
    window.__albumMergeBound = true;
    document.addEventListener('htmx:load', event => initAlbumMerge(event.detail?.elt || document));
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', () => initAlbumMerge(), { once: true });
  else initAlbumMerge();
}
