import { uiCount, uiLabels, uiMessage, uiText } from '../ui/uiText';
import React, { useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';
import { Button } from '../ui/Button';
import { ExpandableRow, GroupBody, GroupNote, GroupedRow, GroupedSelectRow, GroupedSwitchRow, GroupedTextRow, RowGroup } from '../ui/GroupedRows';
import { BackupStatus } from './BackupStatus';
import { MediaTypesRow } from '../providers/MediaTypesRow';
import { actionIcons } from '../ui/actionIcons';
import { ConfirmDialog } from './ConfirmDialog';
import { themePalette } from '../ui/themePalette';

const defaultPalette = themePalette([
  'background', 'surface', 'surfaceStrong', 'surfaceMuted', 'border', 'text', 'textSecondary', 'textMuted',
  'accent', 'accentStrong', 'success', 'warning', 'danger',
], {
  radius: 6,
  focusStyle: {},
});

const defaultLabels = uiLabels({
  title: 'Export CSV',
  description: 'A data export, not a database backup.',
  frequency: 'Repeat',
  time: 'Time',
  mediaTypes: 'Media types',
  lists: 'Custom Lists',
  collection: 'Collection',
  submitOnce: 'Export CSV',
  submitScheduled: 'Export and Save Schedule',
  submitBusy: 'Preparing export…',
  noneSelected: 'Choose at least one thing to export.',
  scheduledTitle: 'Schedules',
  scheduledEmpty: 'No schedules',
  deleteSchedule: 'Delete schedule',
  deleteScheduleTitle: 'Delete export schedule?',
  deleteScheduleCopy: 'This stops the recurring CSV export. Files already written stay on the server.',
  historyTitle: 'History',
  historyNote: 'The last 7 days.',
  historyEmpty: 'No recent exports',
  rssTitle: 'RSS feed',
  rssDescription: 'Feed a Discover row to another app.',
  mediaType: 'Media type',
  row: 'Row',
  skipPlanning: 'Skip Planning',
  skipCollected: 'Skip Collected',
  feedUrl: 'Feed URL',
  copy: 'Copy',
  preview: 'Preview',
  previewLoading: 'Loading preview…',
  previewEmpty: 'Nothing in this row',
  feedHint: 'A new API token breaks old feed links.',
});

const frequencyOptions = [
  { value: 'once', label: uiText('Once') },
  { value: 'daily', label: uiText('Every Day') },
  { value: '2days', label: uiText('Every 2 Days') },
  { value: 'weekly', label: uiText('Weekly') },
];

const statusLabels = uiLabels({ SUCCESS: 'Success', STARTED: 'Started', FAILURE: 'Failed', PENDING: 'Pending' });

const SESSION_NOTE = uiText('Sign in with your username and password to manage this.');

function StatusNote({ busy, error, success, palette }) {
  if (error) return <GroupNote tone="danger" palette={palette}>{error}</GroupNote>;
  if (success) return <GroupNote tone="success" palette={palette}>{success}</GroupNote>;
  return busy ? <GroupNote palette={palette}>{typeof busy === 'string' ? busy : uiText('Working…')}</GroupNote> : null;
}

export function ExportScheduleCard({
  model = {},
  busy = false,
  error,
  success,
  palette = {},
  backup = [],
  onChange,
  onSubmit,
}) {
  const colors = { ...defaultPalette, ...palette };
  const labels = { ...defaultLabels, ...(model.labels || {}) };
  const selected = model.selectedMediaTypes || [];
  const scheduled = model.frequency && model.frequency !== 'once';
  const hasContent = selected.length > 0 || model.includeLists || model.includeCollection;
  const update = changes => onChange?.({ ...model, ...changes });

  return <View style={styles.stack}>
    <RowGroup title={labels.title} note={labels.description} palette={colors}>
      <GroupedSelectRow label={labels.frequency} name="frequency" value={model.frequency}
        options={model.frequencyOptions || frequencyOptions} palette={colors}
        onChange={event => update({ frequency: event.target.value })} />
      {scheduled ? <GroupedTextRow label={labels.time} value={model.time} placeholder="03:00" palette={colors}
        onChangeText={time => update({ time })} /> : null}
      <GroupedSwitchRow id="export-lists" label={labels.lists} value={Boolean(model.includeLists)} palette={colors}
        onValueChange={includeLists => update({ includeLists })} />
      <GroupedSwitchRow id="export-collection" label={labels.collection} value={Boolean(model.includeCollection)} palette={colors}
        onValueChange={includeCollection => update({ includeCollection })} />
      {/* The long list of types comes last and stays closed, with everything on. */}
      <MediaTypesRow id="export-types" palette={colors} allowEmpty value={selected}
        field={{ label: labels.mediaTypes, allLabel: uiText('All'), options: model.mediaTypes || [] }}
        onChange={selectedMediaTypes => update({ selectedMediaTypes })} />
    </RowGroup>
    {!hasContent ? <GroupNote tone="danger" palette={colors}>{labels.noneSelected}</GroupNote> : null}
    <StatusNote error={error} success={success} palette={colors} />
    <Button label={busy ? labels.submitBusy : scheduled ? labels.submitScheduled : labels.submitOnce}
      busy={busy} width="full" disabled={!hasContent || busy} onPress={onSubmit} />
    <BackupStatus sections={backup} palette={colors} />
  </View>;
}

// Copies of the library in shapes other apps read. `onPortable` is web only: native
// has no flow that saves a binary ZIP yet.
export function ExportOtherSitesCard({ busy = false, error, success, palette = {}, letterboxdLogo, onLetterboxd, onPortable }) {
  const colors = { ...defaultPalette, ...palette };
  return <View style={styles.stack}>
    <RowGroup title={uiText("Export to other apps")} palette={colors}>
      <GroupedRow image={letterboxdLogo} label={uiText("Letterboxd")} detail={uiText("Watched movies and ratings")} chevron
        disabled={busy} palette={colors} onPress={onLetterboxd} />
      {onPortable ? <GroupedRow icon={actionIcons.download} label={uiText("Spreadsheets")} detail={uiText("ZIP of plain CSV files")} chevron
        palette={colors} onPress={onPortable} /> : null}
    </RowGroup>
    <StatusNote busy={busy ? uiText('Preparing export…') : false} error={error} success={success} palette={colors} />
  </View>;
}

export function ScheduledExportsCard({ schedules = [], busyId, error, success, palette = {}, onDelete }) {
  const colors = { ...defaultPalette, ...palette };
  const labels = defaultLabels;
  const [pending, setPending] = useState(null);
  const [confirmError, setConfirmError] = useState('');
  const busy = Boolean(busyId);

  async function confirm() {
    setConfirmError('');
    try {
      await onDelete?.(pending);
      setPending(null);
    } catch (failure) {
      setConfirmError(failure?.message || uiText('Could not delete the schedule.'));
    }
  }

  return <View style={styles.stack}>
    <RowGroup title={labels.scheduledTitle} palette={colors}>
      {schedules.length ? schedules.map(schedule => <ExpandableRow key={schedule.id} label={schedule.schedule} palette={colors}>
        <GroupedRow label={uiText("Media types")} value={schedule.mediaTypesLabel} multiline wrap palette={colors} />
        <GroupedRow label={labels.lists} value={schedule.includeLists ? uiText('Included') : uiText('Excluded')} palette={colors} />
        <GroupedRow label={labels.collection} value={schedule.includeCollection ? uiText('Included') : uiText('Excluded')} palette={colors} />
        <GroupedRow label={uiText("Last run")} value={schedule.lastRun || uiText('Never')} multiline palette={colors} />
        <GroupedRow label={uiText("Next run")} value={schedule.nextRun || uiText('Not scheduled')} multiline palette={colors} />
        <GroupedRow label={labels.deleteSchedule} tone="danger" disabled={busy} palette={colors}
          onPress={() => { setConfirmError(''); setPending(schedule); }} />
      </ExpandableRow>) : <GroupedRow label={labels.scheduledEmpty} palette={colors} />}
    </RowGroup>
    <StatusNote error={error} success={success} palette={colors} />
    <ConfirmDialog visible={Boolean(pending)} title={labels.deleteScheduleTitle} message={labels.deleteScheduleCopy}
      warning={pending ? uiMessage("%(value_1)s stops running immediately.", pending.schedule) : undefined}
      confirmLabel={labels.deleteSchedule} busy={busy} error={confirmError}
      palette={colors}
      onCancel={() => setPending(null)} onConfirm={confirm} />
  </View>;
}

export function ExportHistoryCard({ results = [], palette = {} }) {
  const colors = { ...defaultPalette, ...palette };
  const labels = defaultLabels;
  return <RowGroup title={labels.historyTitle} note={labels.historyNote} palette={colors}>
    {results.length ? results.map(result => {
      const status = statusLabels[result.status] || statusLabels.PENDING;
      const lines = [result.summary, ...String(result.errors || '').split('\n')].filter(Boolean);
      return <ExpandableRow key={result.id} label={result.date} summary={status} palette={colors}>
        {lines.length ? <GroupBody>{lines.map((line, index) => <Text key={index} selectable
          style={[styles.line, { color: index || !result.summary ? colors.danger : colors.textSecondary }]}>{line}</Text>)}</GroupBody> : null}
      </ExpandableRow>;
    }) : <GroupedRow label={labels.historyEmpty} palette={colors} />}
  </RowGroup>;
}

export function RssFeedCard({
  model = {},
  busy = false,
  error,
  success,
  palette = {},
  feedSlot,
  onChange,
  onCopy,
}) {
  const colors = { ...defaultPalette, ...palette };
  const labels = { ...defaultLabels, ...(model.labels || {}) };
  const values = model.values || {};
  const preview = model.preview || {};
  const update = changes => onChange?.({ ...values, ...changes });

  if (model.sessionRequired) return <RowGroup title={labels.rssTitle} note={SESSION_NOTE} palette={colors} />;

  return <View style={styles.stack}>
    <RowGroup title={labels.rssTitle} note={labels.rssDescription} palette={colors}>
      <GroupedSelectRow label={labels.mediaType} name="mediaType" value={values.mediaType} options={model.mediaTypes || []}
        palette={colors} onChange={event => update({ mediaType: event.target.value })} />
      <GroupedSelectRow label={labels.row} name="rowKey" value={values.rowKey} options={model.rows || []}
        palette={colors} onChange={event => update({ rowKey: event.target.value })} />
      <GroupedSwitchRow id="rss-planning" label={labels.skipPlanning} value={Boolean(values.skipPlanning)} palette={colors}
        onValueChange={skipPlanning => update({ skipPlanning })} />
      <GroupedSwitchRow id="rss-collected" label={labels.skipCollected} value={Boolean(values.skipCollected)} palette={colors}
        onValueChange={skipCollected => update({ skipCollected })} />
    </RowGroup>
    <RowGroup title={labels.feedUrl} note={labels.feedHint} palette={colors}>
      <GroupBody style={styles.feedRow}>
        {feedSlot || <>
          <Text selectable style={[styles.feedUrl, { color: colors.textSecondary }]}>{model.feedUrl || uiText('Choose a media type and row.')}</Text>
          <Button label={labels.copy} tone="surface" size="sm" width="auto" disabled={!model.feedUrl} onPress={onCopy} />
        </>}
      </GroupBody>
    </RowGroup>
    <RowGroup title={labels.preview} palette={colors}>
      {preview.state === 'loading' ? <GroupedRow label={labels.previewLoading} palette={colors} />
        : preview.items?.length ? preview.items.map(item => <GroupedRow key={item.id} label={item.title}
          detail={item.subtitle} multiline palette={colors} />)
          : <GroupedRow label={labels.previewEmpty} palette={colors} />}
    </RowGroup>
    <StatusNote busy={busy} error={error} success={success} palette={colors} />
  </View>;
}

const maintenanceLabels = uiLabels({
  repairTitle: 'Library repair',
  repairCopy: 'Runs in the background.',
  repair: 'Repair duplicate anime',
  convert: 'Move TV to default provider',
  sourcesTitle: 'Imported media',
  sourcesCopy: 'Delete one source before re-importing.',
  dangerTitle: 'Delete library',
  dangerCopy: 'Removes all tracking for a type.',
  mediaTypeToDelete: 'Media type',
  choose: 'Choose',
  deleteMetadata: 'Remove unused metadata',
  deleteType: 'Delete Selected Type',
  confirmTitle: 'Are you sure?',
});

// Library repair and permanent deletion, on the Advanced page. The adapter
// supplies what can be deleted; every action resolves or rejects with an Error.
export function LibraryMaintenanceCard({
  mediaTypes = [],
  importSources = [],
  duplicateAnimeCount,
  busy = false,
  error,
  success,
  palette = {},
  labels = {},
  onRepairAnime,
  onDeleteSource,
  onDelete,
}) {
  const colors = { ...defaultPalette, ...palette };
  const copy = { ...maintenanceLabels, ...labels };
  const [mediaType, setMediaType] = useState('');
  const [deleteMetadata, setDeleteMetadata] = useState(false);
  const [pending, setPending] = useState(null);
  const [confirmError, setConfirmError] = useState('');
  const options = [{ value: '', label: copy.choose }, ...mediaTypes];
  const label = mediaTypes.find(option => option.value === mediaType)?.label || mediaType;

  async function confirm() {
    setConfirmError('');
    try {
      if (pending.source) await onDeleteSource?.(pending);
      else await onDelete?.({ mediaType, deleteMetadata });
      setPending(null);
      setMediaType('');
      setDeleteMetadata(false);
    } catch (failure) {
      setConfirmError(failure?.message || uiText('Could not delete.'));
    }
  }

  const open = item => { setConfirmError(''); setPending(item); };

  return <View style={styles.stack}>
    {duplicateAnimeCount == null || duplicateAnimeCount > 0 ? <RowGroup title={copy.repairTitle} note={copy.repairCopy} palette={colors}>
      <GroupedRow label={copy.repair} disabled={busy} chevron palette={colors} onPress={onRepairAnime} />
    </RowGroup> : null}
    {importSources.length ? <RowGroup title={copy.sourcesTitle} note={copy.sourcesCopy} palette={colors}>
      {importSources.map(row => <GroupedRow key={`${row.source}-${row.media_type}`} label={row.label}
        detail={uiCount('%(count)s item', '%(count)s items', row.count)} palette={colors}
        accessory={<Button label={uiText("Delete all")} tone="ghost-danger" size="sm" width="auto" disabled={busy}
          onPress={() => open(row)} />} />)}
    </RowGroup> : null}
    <RowGroup title={copy.dangerTitle} note={copy.dangerCopy} palette={colors}>
      <GroupedSelectRow label={copy.mediaTypeToDelete} name="mediaType" value={mediaType} options={options}
        palette={colors} onChange={event => setMediaType(event.target.value)} />
      <GroupedRow label={copy.deleteType} tone="danger" disabled={!mediaType || busy} palette={colors}
        onPress={() => open({ mediaType })} />
    </RowGroup>
    <StatusNote busy={busy} error={error} success={success} palette={colors} />
    <ConfirmDialog visible={Boolean(pending)} title={copy.confirmTitle}
      message={pending?.source ? uiMessage("This permanently deletes every %(value_1)s entry.", pending.label) : uiMessage("This permanently deletes every %(value_1)s entry in your account.", label)}
      warning={uiText("This cannot be undone.")} requirePhrase="DELETE" phraseLabel={uiText("Type DELETE to confirm.")}
      confirmLabel={pending?.source ? uiText('Delete all') : copy.deleteType} busy={busy} error={confirmError} palette={colors}
      onCancel={() => setPending(null)} onConfirm={confirm}>
      {pending && !pending.source ? <RowGroup palette={colors}>
        <GroupedSwitchRow id="delete-metadata" label={copy.deleteMetadata} value={deleteMetadata} palette={colors}
          onValueChange={setDeleteMetadata} />
      </RowGroup> : null}
    </ConfirmDialog>
  </View>;
}

const styles = StyleSheet.create({
  stack: { gap: 12, minWidth: 0 },
  line: { fontSize: 13, lineHeight: 18 },
  feedRow: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 8 },
  feedUrl: { fontSize: 13, flexShrink: 1, flexGrow: 1, minWidth: 180 },
});
