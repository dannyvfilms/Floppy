import { uiMessage, uiText } from '../ui/uiText';
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Text, View } from 'react-native';
import { CatalogGrantsCard } from '../settings/AccessSettings';
import { Button } from '../ui/Button';
import { GroupNote } from '../ui/GroupedRows';

const day = value => (value ? new Date(value).toLocaleDateString() : '');
const rowsFrom = payload => (payload?.results || []).map(grant => ({
  id: grant.id, name: grant.name, createdAt: day(grant.created_at), lastUsedAt: day(grant.last_used_at),
  allowPlaybackStart: Boolean(grant.allow_playback_start),
}));

/**
 * One credential per installed Stremio add-on. The new secret stays in a ref here and is shown once; the
 * presentation receives it as a slot. The adapter owns the requests: `onLoad`, `onCreate`, `onRevoke`, `onCopy`.
 */
export function InstallCredentials({ onLoad, onCreate, onRevoke, onCopy, sessionRequired = false, palette = {} }) {
  const [grants, setGrants] = useState(null);
  const [status, setStatus] = useState({ busy: false, error: '', success: '' });
  const [oneTimeSecret, setOneTimeSecret] = useState(null);
  const secretRef = useRef(null);
  const loader = useRef(onLoad);
  loader.current = onLoad;

  const load = useCallback(async () => {
    setStatus({ busy: false, error: '', success: '' });
    try { setGrants(rowsFrom(await loader.current?.())); } catch (error) {
      setStatus({ busy: false, error: error?.message || uiText('Could not load install credentials.'), success: '' });
    }
  }, []);
  useEffect(() => { load(); return () => { secretRef.current = null; }; }, [load]);

  async function run(action, failed) {
    setStatus({ busy: true, error: '', success: '' });
    try {
      setStatus({ busy: false, error: '', success: await action() });
    } catch (error) {
      setStatus({ busy: false, error: error?.message || failed, success: '' });
      throw error;
    }
  }
  const create = values => run(async () => {
    const created = await onCreate(values);
    secretRef.current = created.secret;
    setOneTimeSecret({ id: created.id, name: created.name });
    setGrants(current => [...rowsFrom({ results: [created] }), ...current]);
    return uiMessage("Created %(value_1)s.", created.name);
  }, uiText('Could not create the install credential.'));
  const revoke = grant => run(async () => {
    await onRevoke(grant);
    setGrants(current => current.filter(entry => entry.id !== grant.id));
    if (oneTimeSecret?.id === grant.id) { secretRef.current = null; setOneTimeSecret(null); }
    return uiMessage("Revoked %(value_1)s.", grant.name);
  }, uiText('Could not revoke the install.'));
  async function copySecret() {
    try {
      if (await onCopy(secretRef.current) === false) throw new Error(uiText('Copy was cancelled.'));
      setStatus(current => ({ ...current, error: '', success: uiText('Copied.') }));
    } catch (error) {
      setStatus(current => ({ ...current, error: error?.message || uiText('The secret could not be copied.'), success: '' }));
    }
  }

  if (!grants) return <View style={{ gap: 12 }}>
    <GroupNote tone={status.error ? 'danger' : undefined} palette={palette}>{status.error || uiText('Loading install credentials…')}</GroupNote>
    {status.error ? <Button label={uiText("Retry")} tone="surface" size="base" onPress={load} /> : null}
  </View>;
  return <CatalogGrantsCard grants={grants} {...status} sessionRequired={sessionRequired} oneTimeSecret={oneTimeSecret}
    secretSlot={oneTimeSecret ? <Text selectable accessibilityLabel={uiText("New install secret")}
      style={{ color: palette.textSecondary, fontFamily: 'monospace', fontSize: 14, flex: 1 }}>{secretRef.current}</Text> : null}
    onCreate={create} onRevoke={revoke} onCopySecret={copySecret} palette={palette} />;
}
