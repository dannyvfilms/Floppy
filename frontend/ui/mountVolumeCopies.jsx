import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { mountRoot } from '../settings/root';
import { palette } from './mountCollectionCopyFields';
import { WebCoverDialog } from './mountArtworkPicker';
import { CopyAction, CopyThumb, WantedCopyList } from './VolumeCopies';
import { actionIcons } from './actionIcons';
import { createWebRequest } from './webRequest.web';
import { FormError } from './MediaCardFormControls';
import { ConfirmDialog } from '../settings/ConfirmDialog';
import { View } from 'react-native';

const COVER_LABELS = { title: 'Volume cover', remove: 'Use default cover' };

function CoverButton({ url, csrfToken, image, label }) {
  const [open, setOpen] = useState(false);
  return <View style={{ flexDirection: 'row', alignItems: 'center', gap: 8 }}>
    <CopyThumb uri={image} label={`Cover of ${label}`} palette={palette} />
    <CopyAction icon={actionIcons.image} color={palette.accent} label={`Change cover of ${label}`}
      onPress={() => setOpen(true)} />
    {open ? <WebCoverDialog url={url} csrfToken={csrfToken} labels={COVER_LABELS} palette={palette}
      onSaved={() => window.location.reload()} onClose={() => setOpen(false)} /> : null}
  </View>;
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

export function mountCopyCover(host, props) {
  return mountRoot(host, <CoverButton {...props} />);
}

export function mountWantedCopies(host, props) {
  return mountRoot(host, <WantedAdapter props={props} />);
}
