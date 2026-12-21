import { uiLabels, uiText } from '../ui/uiText';
import React, { useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';
import { Button } from '../ui/Button';
import { ConfirmDialog } from '../settings/ConfirmDialog';
import { GroupNote, GroupedRow, GroupedTextRow, RowGroup } from '../ui/GroupedRows';

const USERNAME_LABELS = {
  mal: uiText('MyAnimeList Username'),
  anilist: uiText('AniList Username'),
  kitsu: uiText('Kitsu User ID'),
  steam: 'Steam ID',
};

const DEFAULT_LABELS = uiLabels({
  importTitle: 'Import options',
  syncTitle: 'Sync now',
  syncCopy: 'Import the latest data from your connected account.',
  syncAction: 'Sync now',
  syncing: 'Syncing…',
  start: 'Import',
  starting: 'Starting…',
  scheduleTitle: 'Import schedules',
  noSchedules: 'No recurring imports are scheduled.',
  nextRun: 'Next import',
  lastRun: 'Last run',
  deleteSchedule: 'Delete schedule',
  keep: 'Keep schedule',
  deleteTitle: 'Delete schedule',
  deleteMessage: 'Recurring imports from this schedule will stop.',
  unavailable: 'Imports for this provider are started from the web app.',
  activityTitle: 'Recent activity',
  noActivity: 'No import activity in the last seven days.',
  queued: 'Request sent.',
});

function formatWhen(value) {
  if (!value) return '';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? String(value) : date.toLocaleString();
}

/**
 * Import tab body: sync now, a username import (one time or recurring) and the
 * provider's schedules. Presentation only; the adapter owns every request and
 * returns a promise from each handler so failures show here with a retry path.
 */
export function ProviderImportPanel({
  slug,
  connection = {},
  schedules = [],
  defaults = {},
  labels,
  onSync,
  onImport,
  onDeleteSchedule,
  hasFileImport = false,
  palette = {},
  buttonPalette = {},
}) {
  const copy = { ...DEFAULT_LABELS, ...(labels || {}) };
  const [username, setUsername] = useState('');
  // Mode, frequency and time are chosen in the import preferences card above.
  const form = {
    username,
    mode: defaults.mode || 'new',
    frequency: defaults.frequency || 'once',
    time: defaults.time || '03:00',
  };
  const [pending, setPending] = useState('');
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  const [deleteTarget, setDeleteTarget] = useState(null);

  async function run(kind, action) {
    if (pending) return;
    setPending(kind);
    setError('');
    setNotice('');
    try {
      const result = await action();
      setNotice(result?.messages?.[result.messages.length - 1] || copy.queued);
    } catch (reason) {
      setError(reason?.message || uiText('The request failed. Try again.'));
    } finally {
      setPending('');
    }
  }

  const unavailable = !connection.canSync && !connection.canSchedule && !hasFileImport;

  return <View testID="provider-import-panel" style={styles.stack}>
    {connection.canSync ? <View style={styles.section}>
      <RowGroup title={copy.syncTitle} palette={palette} note={copy.syncCopy} />
      <Button label={pending === 'sync' ? copy.syncing : copy.syncAction} busy={pending === 'sync'} width="full"
        disabled={!!pending} onPress={() => run('sync', () => onSync?.())} palette={buttonPalette} />
    </View> : null}
    {connection.canSchedule ? <View style={styles.section}>
      <RowGroup title={copy.importTitle} palette={palette}>
        <GroupedTextRow id="import-username" label={USERNAME_LABELS[slug] || 'Username'} autoComplete="off"
          autoCapitalize="none" value={username} onChangeText={setUsername} palette={palette} />
      </RowGroup>
      <Button label={pending === 'import' ? copy.starting : copy.start} busy={pending === 'import'} width="full"
        disabled={!!pending || !form.username.trim()} onPress={() => run('import', () => onImport?.(form))}
        palette={buttonPalette} />
    </View> : null}
    {unavailable ? <GroupNote palette={palette}>{copy.unavailable}</GroupNote> : null}
    {notice ? <GroupNote tone="success" palette={palette}>{notice}</GroupNote> : null}
    {error ? <GroupNote tone="danger" palette={palette}>{error}</GroupNote> : null}
    {connection.canSchedule || schedules.length ? <RowGroup title={copy.scheduleTitle} palette={palette}>
      {schedules.length ? schedules.map(row => <GroupedRow key={row.task_name} multiline palette={palette}
        label={[row.source, row.username].filter(Boolean).join(' · ') || row.task_name}
        detail={[row.frequency, row.next_run ? `${copy.nextRun}: ${formatWhen(row.next_run)}` : '',
          row.last_run ? `${copy.lastRun}: ${formatWhen(row.last_run)}` : ''].filter(Boolean).join(' · ')}
        accessory={<Button label={copy.deleteSchedule} tone="danger-solid" size="sm" disabled={!!pending}
          onPress={() => setDeleteTarget(row)} palette={buttonPalette} />} />)
        : <GroupedRow key="none" label={copy.noSchedules} multiline palette={palette} />}
    </RowGroup> : null}
    <ConfirmDialog visible={!!deleteTarget} title={copy.deleteTitle} message={copy.deleteMessage}
      confirmLabel={copy.deleteSchedule} cancelLabel={copy.keep} busy={pending === 'delete'}
      palette={palette} buttonPalette={buttonPalette}
      onCancel={() => setDeleteTarget(null)}
      onConfirm={() => {
        const target = deleteTarget;
        setDeleteTarget(null);
        run('delete', () => onDeleteSchedule?.(target.task_name));
      }} />
  </View>;
}

/** Activity tab body: the provider's recent import runs and schedules. */
export function ProviderActivityList({ activity = [], schedules = [], labels, palette = {} }) {
  const copy = { ...DEFAULT_LABELS, ...(labels || {}) };
  return <View testID="provider-activity-list" style={styles.stack}>
    <RowGroup title={copy.activityTitle} palette={palette}>
      {activity.length ? activity.map((row, index) => <GroupedRow key={`${row.date}-${index}`} multiline palette={palette}
        label={row.status} detail={[formatWhen(row.date), row.summary].filter(Boolean).join(' · ')} />)
        : <GroupedRow key="none" label={copy.noActivity} multiline palette={palette} />}
    </RowGroup>
    {schedules.length ? <RowGroup title={copy.scheduleTitle} palette={palette}>
      {schedules.map(row => <GroupedRow key={row.task_name} multiline palette={palette}
        label={[row.username, row.frequency].filter(Boolean).join(' · ') || row.task_name}
        detail={row.next_run ? formatWhen(row.next_run) : undefined} />)}
    </RowGroup> : null}
  </View>;
}

const styles = StyleSheet.create({
  stack: { gap: 16, minWidth: 0 },
  section: { gap: 10 },
});
