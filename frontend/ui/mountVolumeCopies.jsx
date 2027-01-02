import React, { useCallback, useEffect, useLayoutEffect, useMemo, useState } from 'react';
import { mountRoot } from '../settings/root';
import { palette } from './mountCollectionCopyFields';
import { WebCoverDialog } from './mountArtworkPicker';
import { WantedCopyList } from './VolumeCopies';
import { CollectionCopyRow } from './CollectionCopies';
import { createWebRequest } from './webRequest.web';
import { FormError } from './MediaCardFormControls';
import { ConfirmDialog } from '../settings/ConfirmDialog';

const COVER_LABELS = { title: 'Volume cover', remove: 'Use default cover' };

// The server row stays behind the shared one: its buttons still edit (Alpine)
// and delete (htmx), and it is what shows if this island never loads.
function CopyRowAdapter({ host, props }) {
  const [covering, setCovering] = useState(false);
  const fallback = host.closest('[data-collection-entry-id]').querySelector('[data-copy-row-fallback]');
  useLayoutEffect(() => {
    fallback.hidden = true;
    return () => { fallback.hidden = false; };
  }, [fallback]);
  // The server's two buttons: delete posts through htmx, the other opens the form.
  const press = selector => {
    const button = fallback.querySelector(selector);
    return button ? () => button.click() : undefined;
  };
  const { copy } = props;
  return <>
    <CollectionCopyRow copy={copy} palette={palette} canMutate flush
      onEdit={press('button:not([hx-post])')} onRemove={press('button[hx-post]')} onCover={() => setCovering(true)} />
    {covering ? <WebCoverDialog url={copy.coverPath} csrfToken={props.csrfToken} labels={COVER_LABELS} palette={palette}
      onSaved={() => window.location.reload()} onClose={() => setCovering(false)} /> : null}
  </>;
}

function WantedAdapter({ props }) {
  const request = useMemo(() => createWebRequest({ csrfToken: props.csrfToken }), [props.csrfToken]);
  const [wanted, setWanted] = useState([]);
  const [busyId, setBusyId] = useState(null);
  const [coverId, setCoverId] = useState(null);
  const [removing, setRemoving] = useState(null);
  const [error, setError] = useState('');
  const load = useCallback(() => request(props.url).then(payload => setWanted(payload.wanted || [])), [request, props.url]);
  useEffect(() => { load().catch(() => setWanted([])); }, [load]);
  const run = async (copy, path, method, done) => {
    setBusyId(copy.id);
    setError('');
    try {
      await request(`/api/v1/collection/wanted/${copy.id}/${path}`, { method });
      await done();
    } catch (cause) {
      setError(cause?.detail || 'That did not work. Try again.');
    } finally {
      setBusyId(null);
    }
  };
  return <>
    <WantedCopyList wanted={wanted} palette={palette} busyId={busyId}
      // The owned list above is server-rendered, so buying one reloads the page.
      onAcquire={copy => run(copy, 'acquire/', 'POST', async () => window.location.reload())}
      onCover={copy => setCoverId(copy.id)}
      onRemove={setRemoving} />
    <FormError message={error} palette={palette} />
    <ConfirmDialog visible={Boolean(removing)} title="Remove from wanted?"
      message={removing?.label || 'This copy'} confirmLabel="Remove" cancelLabel="Cancel" palette={palette}
      onCancel={() => setRemoving(null)}
      onConfirm={() => { const copy = removing; setRemoving(null); run(copy, '', 'DELETE', load); }} />
    {coverId ? <WebCoverDialog url={`/api/v1/collection/wanted/${coverId}/cover/`} csrfToken={props.csrfToken}
      labels={COVER_LABELS} palette={palette} onSaved={() => load()} onClose={() => setCoverId(null)} /> : null}
  </>;
}

export function mountCopyRow(host, props) {
  return mountRoot(host, <CopyRowAdapter host={host} props={props} />);
}

export function mountWantedCopies(host, props) {
  return mountRoot(host, <WantedAdapter props={props} />);
}
