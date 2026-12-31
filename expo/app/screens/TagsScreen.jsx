import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { TagsPageView } from '../../../frontend/pages/TagsPageView';
import { TagNameDialog } from '../../../frontend/ui/TagManagement';
import { tagLabel } from '../../../frontend/ui/tagTypes';
import { renderBrowseSheet } from '../components/AdaptivePresentationSheet';
import { CoverDialog } from '../surfaces/CoverDialog';
import { ConfirmDialog } from '../../../frontend/settings/ConfirmDialog';
import { createTagsTransport } from '../data/tagsTransport';
import { sortTags, tagsFromPayload } from '../data/tagsTransportCore';
import { Screen } from '../components/Screen';
import { palette } from '../theme';

export const surface = {
  id: 'TAGS',
  status: 'ported',
  title: 'Tag index with real counts and delete',
  where: 'Tags page; the assignment, bulk-tag and settings filter surfaces stay with TagManagement consumers',
  note: 'Tag list, counts, name, artwork, delete.',
};

const SIGNED_OUT_ERROR = {
  title: 'Sign in to see your tags',
  body: 'Connect your Floppy server to load the tags you created.',
  retryLabel: 'Sign In',
};

export default function TagsScreen({ onBack, navigate }) {
  const [transport] = useState(() => createTagsTransport());
  const [tags, setTags] = useState([]);
  const [loading, setLoading] = useState(transport.mode === 'server');
  const [loadError, setLoadError] = useState('');
  const [reloadToken, setReloadToken] = useState(0);
  const [sort, setSort] = useState('name');
  const [deleteTarget, setDeleteTarget] = useState(null);
  const [deleteBusy, setDeleteBusy] = useState(false);
  const [deleteError, setDeleteError] = useState('');
  const [naming, setNaming] = useState(null);
  const [artwork, setArtwork] = useState(null);

  const loaded = useRef(false);

  const signedOut = transport.mode !== 'server';

  useEffect(() => {
    if (!signedOut) {
      let active = true;
      // A reload after an edit keeps the list (and its media type filter) on screen.
      setLoading(!loaded.current);
      setLoadError('');
      transport.load()
        .then(payload => {
          if (!active) return;
          loaded.current = true;
          setTags(tagsFromPayload(payload));
          setLoading(false);
        })
        .catch(cause => {
          if (!active) return;
          setTags([]);
          setLoadError(cause?.message || 'Tags could not load');
          setLoading(false);
        });
      return () => { active = false; };
    }
    setLoading(false);
    setTags([]);
    setLoadError('');
    return undefined;
  }, [transport, reloadToken, signedOut]);

  const loadCovers = useCallback(async () => {
    const answer = await transport.loadCovers({ tagId: artwork.id });
    return {
      custom: Boolean(answer.custom),
      current: answer.current || '',
      candidates: (answer.candidates || []).map((row, index) => ({ ...row, id: row.id ?? `${index}-${row.image}`, uri: row.image })),
    };
  }, [transport, artwork]);

  const refresh = () => setReloadToken(current => current + 1);

  const visibleTags = useMemo(() => sortTags(tags, sort), [tags, sort]);

  const state = signedOut
    ? 'error'
    : loading
      ? 'loading'
      : loadError
        ? 'error'
        : 'ready';

  async function confirmDelete() {
    if (!deleteTarget || deleteBusy) return;
    setDeleteBusy(true);
    setDeleteError('');
    try {
      await transport.remove({ tagId: deleteTarget.id });
      setDeleteTarget(null);
      setReloadToken(current => current + 1);
    } catch (cause) {
      setDeleteError(cause?.message || `Could not delete "${deleteTarget.name}".`);
    } finally {
      setDeleteBusy(false);
    }
  }

  return <Screen onBack={onBack}>
    <TagsPageView
      tags={visibleTags}
      sort={sort}
      palette={palette}
      state={state}
      error={signedOut
        ? SIGNED_OUT_ERROR
        : { title: 'Tags could not load', body: loadError }}
      onRetry={signedOut
        ? () => navigate?.('Auth')
        : () => setReloadToken(current => current + 1)}
      onSortChange={setSort}
      onDelete={setDeleteTarget}
      onEditName={setNaming}
      onEditArtwork={setArtwork}
      onOpenType={(tag, type) => (type.key === 'people'
        ? navigate?.('TagPeople', { tagId: tag.id })
        : navigate?.('Library', { mediaType: type.key, tag: tag.name }))} />
    {naming ? <TagNameDialog tag={naming} palette={palette} renderSheet={renderBrowseSheet}
      onSave={async displayName => { await transport.rename({ tagId: naming.id, displayName }); refresh(); }}
      onClose={() => setNaming(null)} /> : null}
    {artwork ? <CoverDialog open load={loadCovers} palette={{ ...palette, ...palette.mediaCard }}
      labels={{ title: 'Tag artwork', remove: 'Remove artwork' }}
      save={cover => transport.saveCover({ tagId: artwork.id, ...cover })}
      remove={artwork.image ? () => transport.removeCover({ tagId: artwork.id }) : undefined}
      onSaved={() => { setArtwork(null); refresh(); }}
      onClose={() => setArtwork(null)} /> : null}
    <ConfirmDialog
      visible={!!deleteTarget}
      title="Delete tag"
      message={deleteTarget ? `Delete the "${tagLabel(deleteTarget)}" tag from your library? This removes it from every item and person.` : ''}
      warning={deleteTarget ? 'This removes the tag from every item and person that uses it.' : ''}
      confirmLabel="Delete tag"
      cancelLabel="Keep tag"
      busy={deleteBusy}
      error={deleteError}
      palette={palette}
      onCancel={() => { if (!deleteBusy) { setDeleteTarget(null); setDeleteError(''); } }}
      onConfirm={confirmDelete} />
  </Screen>;
}
