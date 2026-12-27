import React, { useEffect, useRef, useState } from 'react';
import { Linking, ScrollView, StyleSheet, Text } from 'react-native';
import { ConfirmDialog } from '../../../frontend/settings/ConfirmDialog';
import { GroupedTextRow, RowGroup } from '../../../frontend/ui/GroupedRows';
import { MdblistConnect } from '../../../frontend/ui/MdblistConnect';
import { FormError, FormStatus } from '../../../frontend/ui/MediaCardFormControls';
import { usePoller } from '../../../frontend/ui/usePoller';
import { pickTextFile } from '../data/fileFlows';
import { renderSelectRowPicker } from '../surfaces/SelectRowPicker';
import { palette, spacing } from '../theme';
import { renderBrowseSheet } from './AdaptivePresentationSheet';

const TITLES = { trakt: 'Trakt', mdblist: 'MDBList', csv: 'CSV import' };

export function ListImportDialog({ kind, transport, onClose, onDone }) {
  const [status, setStatus] = useState(null);
  const [attempt, setAttempt] = useState(0);
  const [busy, setBusy] = useState(false);
  const pending = useRef(false);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [discard, setDiscard] = useState(false);
  const [fields, setFields] = useState({ clientId: '', clientSecret: '', reference: '', apiKey: '' });
  const [device, setDevice] = useState(null);
  const needsStatus = kind !== 'csv' && !status;

  useEffect(() => {
    if (!needsStatus) return undefined;
    let active = true;
    transport.loadImportStatus().then(payload => {
      if (active) setStatus(payload);
    }).catch(cause => {
      if (active) setError(cause?.message || 'The import status could not be loaded.');
    });
    return () => { active = false; };
  }, [transport, attempt, needsStatus]);

  const set = key => value => setFields(current => ({ ...current, [key]: value }));
  const frequency = fields.frequency ?? status?.mdblist?.default_frequency;
  const dirty = !message && (device || fields.clientId || fields.clientSecret || fields.apiKey ||
    fields.reference || frequency !== status?.mdblist?.default_frequency);

  function requestClose() {
    if (pending.current) return;
    if (dirty) setDiscard(true);
    else onClose();
  }

  // A picker can return after dismissal and a poll can queue an import. Lock
  // synchronously, including the gap before the toolbar re-renders.
  async function guard(work) {
    if (pending.current) return;
    pending.current = true;
    setBusy(true);
    setError('');
    try {
      await work();
    } catch (cause) {
      setError(cause?.message || 'The import could not be started.');
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  function finish(result) {
    setMessage(result?.detail || 'The import started in the background.');
    onDone?.(result?.detail);
  }

  async function submit() {
    if (kind === 'csv') {
      const file = await pickTextFile();
      if (file) finish(await transport.importCsv({ text: file.text }));
    } else if (kind === 'mdblist') {
      finish(await transport.importMdblist(status.mdblist.connected
        ? { action: 'import', list_reference: fields.reference }
        : { action: 'connect', api_key: fields.apiKey, sync_frequency: frequency }));
    } else if (status.trakt.has_credentials) {
      setDevice(await transport.importTrakt({ action: 'start' }));
    } else {
      await transport.importTrakt({
        action: 'credentials', client_id: fields.clientId, client_secret: fields.clientSecret,
      });
      setFields(current => ({ ...current, clientId: '', clientSecret: '' }));
      setStatus(current => ({ ...current, trakt: { has_credentials: true } }));
    }
  }

  // Approval happens in the browser. Pause between requests while confirming
  // cancellation so a late approval cannot race an explicit discard.
  usePoller(async ({ isCurrent }) => {
    let again = false;
    await guard(async () => {
      try {
        const result = await transport.importTrakt({ action: 'poll' });
        if (!isCurrent()) return;
        if (result?.status !== 'authorized') {
          again = true;
          return;
        }
        setDevice(null);
        finish(result);
      } catch (cause) {
        if (isCurrent()) {
          setDevice(null);
          setError(cause?.message || 'The Trakt authorization failed.');
        }
      }
    });
    return again;
  }, {
    enabled: !!device && !discard,
    restartKey: device?.user_code,
    intervalMs: Math.max(2, Number(device?.interval) || 5) * 1000,
    background: true,
  });

  function openLink(url) {
    Linking.openURL(url).catch(() => setError('The link could not be opened.'));
  }

  let action;
  let content;
  const input = { palette, editable: !busy, autoComplete: 'off', autoCapitalize: 'none' };
  if (message) {
    content = <FormStatus message={message} palette={palette} />;
  } else if (needsStatus) {
    if (error) action = { label: 'Retry', onPress: () => { setError(''); setAttempt(value => value + 1); } };
    else content = <FormStatus tone="loading" message="Checking connection…" palette={palette} />;
  } else if (kind === 'csv') {
    action = { label: 'Choose file' };
    content = <Text style={styles.copy}>Choose a CSV file exported from Floppy. It is imported as a new list.</Text>;
  } else if (kind === 'mdblist' && status.mdblist.connected) {
    action = { label: 'Import', disabled: !fields.reference.trim() };
    content = <RowGroup variant="inset" palette={palette}>
      <GroupedTextRow {...input} label="List URL or ID" value={fields.reference} onChangeText={set('reference')} />
    </RowGroup>;
  } else if (kind === 'mdblist') {
    action = { label: 'Connect', disabled: !fields.apiKey.trim() || !frequency };
    content = <MdblistConnect choices={status.mdblist.frequency_choices} busy={busy} palette={palette}
      apiKey={fields.apiKey} onApiKeyChange={set('apiKey')} frequency={frequency} onFrequencyChange={set('frequency')}
      renderPicker={renderSelectRowPicker} onOpenPreferences={() => openLink('https://mdblist.com/preferences/')} />;
  } else if (device) {
    action = { label: 'Activate', onPress: () => openLink(device.verification_url) };
    content = <>
      <Text style={styles.copy}>Enter this code at trakt.tv/activate, then come back. Floppy imports your lists when you approve.</Text>
      <Text style={styles.code} selectable>{device.user_code}</Text>
    </>;
  } else if (status.trakt.has_credentials) {
    action = { label: 'Authorize' };
    content = <Text style={styles.copy}>Trakt credentials are saved. Authorize Floppy to import your lists.</Text>;
  } else {
    action = { label: 'Save', disabled: !fields.clientId.trim() };
    content = <>
      <Text style={styles.copy}>Create a Trakt API application at trakt.tv/oauth/applications, then enter its client ID.</Text>
      <RowGroup variant="inset" palette={palette}>
        <GroupedTextRow {...input} label="Client ID" value={fields.clientId} onChangeText={set('clientId')} />
        <GroupedTextRow {...input} label="Client secret" placeholder="Optional" secure value={fields.clientSecret} onChangeText={set('clientSecret')} />
      </RowGroup>
    </>;
  }

  return renderBrowseSheet({
    open: true, editor: true, title: TITLES[kind],
    onClose: requestClose, onRequestClose: requestClose, dismissGuarded: Boolean(dirty || busy),
    cancelLabel: message ? 'Done' : 'Cancel',
    primaryAction: action && { busy, onPress: () => guard(submit), ...action },
    children: <>
      <ScrollView keyboardShouldPersistTaps="handled" nestedScrollEnabled contentContainerStyle={styles.body}>
        {content}
        <FormError message={error} palette={palette} />
      </ScrollView>
      <ConfirmDialog systemAlert visible={discard} title={device ? 'Stop authorization?' : 'Discard changes?'}
        message={device ? 'Floppy will stop checking for approval.' : 'Your unsaved changes will be lost.'}
        confirmLabel={device ? 'Stop' : 'Discard'} cancelLabel="Keep Editing" palette={palette}
        onCancel={() => setDiscard(false)} onConfirm={onClose} />
    </>,
  });
}

const styles = StyleSheet.create({
  body: { padding: spacing.lg, gap: spacing.md },
  copy: { color: palette.textSecondary, fontSize: 14, lineHeight: 20 },
  code: { color: palette.text, fontSize: 28, fontWeight: '700', letterSpacing: 4, textAlign: 'center' },
});
