import { uiText } from '../ui/uiText';
import React, { useState } from 'react';
import { StyleSheet, View } from 'react-native';
import { Button } from '../ui/Button';
import { Chip } from '../settings/Chip';
import { MediaTypesRow } from './MediaTypesRow';
import { GroupNote, GroupedRow, RowGroup } from '../ui/GroupedRows';

/**
 * Import from a saved account: what it brings in, when it last ran and Sync now. A provider that holds
 * several servers lists each with its own Sync; one that is not connected yet only links to Connection.
 * Presentation only: `onSync(instanceId)` returns a promise, so a failure shows here with the button still usable.
 */
export function ProviderImportPanel({ model, preferences, onSync, onOpenConnection, t = uiText, palette = {} }) {
  const [pending, setPending] = useState(null);
  const [status, setStatus] = useState({ message: '', ok: true });
  const [types, setTypes] = useState(model.mediaChoice?.value);

  async function sync(id) {
    if (pending !== null) return;
    setPending(id ?? 'all');
    setStatus({ message: '', ok: true });
    try {
      const result = await onSync?.(id, model.mediaChoice ? { ...preferences, media_types: types } : preferences);
      setStatus({ message: result?.messages?.at(-1) || t('Import queued. Progress appears under Activity.'), ok: true });
    } catch (reason) {
      setStatus({ message: reason?.message || t('Could not start the import.'), ok: false });
    } finally {
      setPending(null);
    }
  }

  const title = model.cardTitle || t('Import options');
  const syncLabel = model.scheduleLabels && preferences?.frequency
    ? model.scheduleLabels[preferences.frequency === 'once' ? 'once' : 'recurring'] : model.syncLabel;
  if (model.connect) return <View testID="provider-import-panel" style={styles.stack}>
    <RowGroup title={title} palette={palette}>
      <GroupedRow label={model.connect.text} palette={palette} />
    </RowGroup>
    <Button label={model.connect.label} width="full" size="base" onPress={onOpenConnection} />
  </View>;

  const facts = (model.facts || []).filter(row => row.value);
  const notes = facts.map(row => row.help).filter(Boolean);
  return <View testID="provider-import-panel" style={styles.stack}>
    <RowGroup title={title} intro={model.description} note={notes.join(' ') || null} palette={palette}>
      {facts.map(row => <GroupedRow key={row.label} label={row.label} value={row.value} palette={palette} />)}
      {(model.instances || []).map(row => <GroupedRow key={row.id} multiline label={row.name} detail={row.error || row.url} palette={palette}
        accessory={<Button label={syncLabel} tone="surface" size="sm" width="auto" busy={pending === row.id}
          disabled={pending !== null || !row.connected} accessibilityLabel={`${syncLabel}: ${row.name}`}
          onPress={() => sync(row.id)} />}>
        {row.connected ? null : <Chip label={t('Not connected')} palette={palette} />}
      </GroupedRow>)}
      {!facts.length && !model.instances?.length ? <GroupedRow label={t('Connected')} palette={palette} /> : null}
      {model.mediaChoice ? <MediaTypesRow key="media-types" id="sync-media-types" field={model.mediaChoice} value={types}
        palette={palette} onChange={setTypes} /> : null}
    </RowGroup>
    {model.error ? <GroupNote tone="danger" palette={palette}>{model.error}</GroupNote> : null}
    {model.syncLabel && !model.instances?.length ? <Button label={syncLabel} width="full" size="base"
      busy={pending !== null} disabled={pending !== null} onPress={() => sync()} /> : null}
    {status.message ? <GroupNote tone={status.ok ? 'success' : 'danger'} palette={palette}>{status.message}</GroupNote> : null}
  </View>;
}

const styles = StyleSheet.create({ stack: { gap: 12, minWidth: 0 } });
