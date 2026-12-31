import React, { useEffect, useRef, useState } from 'react';
import { StyleSheet, Text, View, useColorScheme } from 'react-native';
import { actionIcons } from '../ui/actionIcons';
import { Button } from '../ui/Button';
import { Chip } from '../settings/Chip';
import { ConfirmDialog } from '../settings/ConfirmDialog';
import { RatingSheet } from '../ui/RatingSheet';
import { SelectField } from '../ui/SelectField';
import { IconButton } from '../ui/IconButton';
import { ExpandableRow, GroupBody, GroupNote, GroupedRow, ManagementRow, RowGroup } from '../ui/GroupedRows';
import { TextField } from '../ui/TextField';
import { usePoller } from '../ui/usePoller';
import { isLightTheme, toneText } from '../settings/statusTones';
import { themePalette } from '../ui/themePalette';

const DEFAULT_PALETTE = themePalette([
  'background', 'surface', 'surfaceStrong', 'surfaceMuted', 'border', 'text', 'textSecondary', 'textMuted',
  'accent', 'accentStrong', 'accentText', 'danger', 'success', 'warning', 'badgeBorder', 'badgeBackground',
  'badgeText', 'badgeHover',
], {
  radius: 6,
});

const DEFAULT_LABELS = {
  loading: 'Loading import activity…',
  loadError: 'Could not load import activity.',
  retry: 'Retry',
  schedulesTitle: 'Active Periodic Imports',
  noSchedules: 'No periodic imports configured',
  removeSchedule: 'Remove schedule',
  removeScheduleConfirm: 'Recurring imports from this schedule will stop.',
  editSchedule: 'Edit schedule',
  editScheduleTitle: 'Edit import frequency',
  frequency: 'Frequency',
  importTime: 'Import Time',
  saveSchedule: 'Save schedule',
  customSchedule: 'Custom schedule',
  nextImport: 'Next Import',
  actions: 'Actions',
  actionFailed: 'The request failed. Try again.',
  confirm: 'Are you sure?',
  keep: 'Cancel',
  historyTitle: 'Import History',
  noHistory: 'No imports in the last 7 days',
  importLabel: 'Import',
  cancelImport: 'Cancel import',
  cancelConfirm: 'Cancel this import?',
  showTraceback: 'Show traceback',
  showDetails: 'Show details',
  copy: 'Copy',
  copied: 'Copied!',
  copyError: 'Could not copy details.',
  previous: 'Previous',
  next: 'Next',
  runsTitle: 'Recent Import Runs',
  created: 'Created',
  updated: 'Updated',
  skipped: 'Skipped',
  failed: 'Failed',
  remaining: 'Remaining',
  undoImport: 'Undo this import',
  removeItemsConfirm: 'Remove the items this import created? This cannot be undone.',
  cleanupTitle: 'Imported Media by Source',
  deleteAll: 'Delete all',
  deleteAllConfirm: 'Permanently delete all items of this media type imported from this source? This cannot be undone.',
  detailsTitle: 'Import details',
  close: 'Close',
};

function resolveLabels(defaults, model, labels, t) {
  const translate = typeof t === 'function' ? t : text => model?.labels?.[text] ?? text;
  const translated = {};
  for (const [key, text] of Object.entries(defaults)) translated[key] = translate(text);
  return { ...translated, ...(model?.labels || {}), ...(labels || {}) };
}

function chipPalette(colors, tone) {
  if (tone === 'success') return { ...colors, badgeBorder: colors.success, badgeBackground: 'rgba(16, 185, 129, 0.15)', badgeText: toneText(colors, 'success') };
  if (tone === 'danger') return { ...colors, badgeBorder: colors.danger, badgeBackground: 'rgba(239, 68, 68, 0.15)', badgeText: toneText(colors, 'danger') };
  if (tone === 'warning') return { ...colors, badgeBorder: colors.warning, badgeBackground: 'rgba(245, 158, 11, 0.15)', badgeText: toneText(colors, 'warning') };
  if (tone === 'info') return { ...colors, badgeBorder: colors.accent, badgeBackground: 'rgba(99, 102, 241, 0.15)', badgeText: toneText(colors, 'info') };
  return colors;
}

function statusTone(status) {
  if (status === 'SUCCESS') return 'success';
  if (status === 'FAILURE') return 'danger';
  if (status === 'STARTED') return 'info';
  return 'neutral';
}

function progressPercent(current, total) {
  if (!total) return 0;
  return Math.max(0, Math.min(100, Math.round((Number(current) / Number(total)) * 100)));
}

const DAY_FREQUENCIES = new Set(['daily', '2days', 'weekly']);

function ScheduleEditDialog({ schedule, frequencies, copy, colors, onAction, onClose, onSaved, renderSheet }) {
  const [frequency, setFrequency] = useState(schedule.edit?.frequency || '');
  const [time, setTime] = useState(schedule.edit?.time || '00:00');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const options = schedule.edit?.frequency
    ? frequencies
    : [{ value: '', label: copy.customSchedule, disabled: true }, ...frequencies];
  async function save() {
    if (busy || !frequency) return;
    setBusy(true); setError('');
    try {
      await onAction({ action: schedule.edit.action, values: { task_name: schedule.name, frequency, time } });
      onSaved?.();
      onClose();
    } catch (reason) { setError(reason?.message || copy.actionFailed); }
    finally { setBusy(false); }
  }
  return <RatingSheet renderSheet={renderSheet} open title={copy.editScheduleTitle} onClose={onClose} palette={colors}
    closeLabel={copy.close} cancelLabel={copy.close} primaryLabel={copy.saveSchedule} primaryBusy={busy}
    primaryDisabled={!frequency} onPrimary={save}>
    <View style={styles.stack}>
      <Text style={[styles.copy, { color: colors.textSecondary }]}>{schedule.sourceLabel || schedule.source}</Text>
      <SelectField label={copy.frequency} name="frequency" value={frequency}
        options={options} onChange={event => setFrequency(event.target.value)} palette={colors} />
      {DAY_FREQUENCIES.has(frequency) ? <TextField label={copy.importTime} name="time" value={time}
        onChangeText={setTime} type="time" palette={colors} /> : null}
      {error ? <Text accessibilityRole="alert" style={[styles.copy, { color: colors.danger }]}>{error}</Text> : null}
    </View>
  </RatingSheet>;
}

/**
 * Import activity: schedules, results, undoable runs and per-source cleanup, as grouped rows. The adapter
 * owns the requests; this keeps the current page, polling, the open details and the pending confirmation.
 *
 * onFetch({ page, signal }) -> { schedules, results, hasMore, active, runs, cleanup, scheduleFrequencies }
 * onAction({ action, values }) runs one of the actions those rows carry; onCopy(text) copies an error.
 * `showSources` names the provider in each row, for the page that lists every provider.
 */
export function ProviderActivityView({ renderSheet,
  model = {},
  t,
  labels,
  palette = {},
  initialData = null,
  pollInterval = 5000,
  onFetch,
  onCopy,
  onAction,
  showSources = false,
  headingLevel,
}) {
  const light = isLightTheme(palette, useColorScheme());
  const colors = { ...DEFAULT_PALETTE, ...palette, isLight: light };
  const copy = resolveLabels(DEFAULT_LABELS, model, labels, t);
  const [data, setData] = useState(initialData);
  const [page, setPage] = useState(1);
  const [error, setError] = useState(false);
  const [retry, setRetry] = useState(0);
  const [detail, setDetail] = useState(null);
  const [editingSchedule, setEditingSchedule] = useState(null);
  const [copied, setCopied] = useState('');
  const [pending, setPending] = useState(null);
  const [acting, setActing] = useState(false);
  const [actionError, setActionError] = useState('');
  const copyTimer = useRef(null);
  const onFetchRef = useRef(onFetch);
  onFetchRef.current = onFetch;
  const abortRef = useRef(null);
  const dataRef = useRef(data);
  dataRef.current = data;

  useEffect(() => () => clearTimeout(copyTimer.current), []);

  // Paused while a dialog is open, so a redraw cannot replace the rows under it.
  usePoller(async ({ isCurrent }) => {
    const loader = onFetchRef.current;
    if (typeof loader !== 'function') {
      if (!dataRef.current) setError(true);
      return false;
    }
    const controller = new AbortController();
    abortRef.current = controller;
    try {
      const next = await loader({ page, signal: controller.signal });
      if (!isCurrent()) return false;
      if (!next) throw new Error('Activity response missing');
      setData(next);
      setError(false);
      return !!next.active;
    } catch {
      // The error card has its own Retry.
      if (isCurrent()) setError(true);
      return false;
    }
  }, {
    enabled: !detail && !editingSchedule && !pending,
    restartKey: `${page}|${retry}`,
    intervalMs: pollInterval,
    firstDelayMs: 0,
  });
  useEffect(() => () => abortRef.current?.abort(), [page, retry, detail, editingSchedule, pending]);

  function changePage(nextPage) {
    if (nextPage < 1) return;
    setData(null);
    setError(false);
    setPage(nextPage);
  }

  function reload() {
    setError(false);
    setRetry(value => value + 1);
  }

  // Every action here removes or stops something, so each one names its consequence first.
  async function act() {
    setActing(true);
    setActionError('');
    try {
      await onAction?.({ action: pending.action, values: pending.values || {} });
      setPending(null);
      reload();
    } catch (reason) {
      setActionError(reason?.message || copy.actionFailed);
    } finally {
      setActing(false);
    }
  }
  const ask = next => { setActionError(''); setPending(next); };

  async function copyDetails(result) {
    try {
      if (typeof onCopy !== 'function') throw new Error('Clipboard adapter missing');
      await onCopy(result.errors);
      setCopied(result.id);
      clearTimeout(copyTimer.current);
      copyTimer.current = setTimeout(() => setCopied(''), 2000);
    } catch {
      setCopied('error');
    }
  }

  const schedules = data?.schedules || [];
  const results = data?.results || [];
  const runs = data?.runs || [];
  const cleanup = data?.cleanup || [];
  const paging = page > 1 || Boolean(data?.hasMore);
  const named = (row, ...rest) => [showSources ? row.sourceLabel || row.source : '', ...rest].filter(Boolean).join(' · ');
  const empty = text => <GroupedRow key="empty" label={text} palette={colors} />;

  return <View testID="provider-activity" style={styles.container}>
    {error ? <View accessibilityRole="alert" style={styles.section}>
      <GroupNote tone="danger" palette={colors}>{copy.loadError}</GroupNote>
      <Button label={copy.retry} tone="surface" width="auto" onPress={reload} size="base" />
    </View> : null}
    {!data && !error ? <GroupNote palette={colors}>{copy.loading}</GroupNote> : null}

    {data ? <>
      <RowGroup title={copy.schedulesTitle} palette={colors} headingLevel={headingLevel}>
        {schedules.length ? schedules.map(schedule => {
          const remove = {
            label: copy.removeSchedule, destructive: true,
            onPress: () => ask({ action: schedule.action, values: { task_name: schedule.name },
              title: copy.removeSchedule, message: copy.removeScheduleConfirm }),
          };
          const title = named(schedule, schedule.username, schedule.schedule);
          const detailText = `${copy.nextImport}: ${schedule.nextRun || '-'}`;
          return schedule.edit ? <ManagementRow key={schedule.id} title={title} detail={detailText} palette={colors}
            primary={{ label: copy.editSchedule, onPress: () => setEditingSchedule(schedule) }}
            actions={[remove]} menuLabel={`${copy.actions}: ${title}`} closeLabel={copy.close} />
            : <GroupedRow key={schedule.id} label={title} detail={detailText} multiline palette={colors}
              accessory={<Button label={remove.label} tone="ghost-danger" size="sm" width="auto" onPress={remove.onPress} />} />;
        }) : empty(copy.noSchedules)}
      </RowGroup>

      <View style={styles.section}>
        <RowGroup title={copy.historyTitle} palette={colors} headingLevel={headingLevel}>
          {results.length ? results.flatMap(result => {
            // A task that runs all day is one row; opening it lists what it did.
            if (result.items) return [<ExpandableRow key={result.id} label={result.title} palette={colors}
              detail={[result.summary, result.date].filter(Boolean).join(' · ')}
              accessory={<Chip label={result.statusLabel} palette={colors} />}
              items={result.items.map(item => ({ ...item, swatch: false }))} />];
            const rows = [<GroupedRow key={result.id} multiline palette={colors}
              label={named(result, result.date)} detail={result.summary || undefined}
              accessibilityLabel={result.errors ? `${result.status === 'FAILURE' ? copy.showTraceback : copy.showDetails}: ${result.date}` : undefined}
              onPress={result.errors ? () => setDetail(result) : undefined} chevron={Boolean(result.errors)}
              accessory={result.cancelAction ? <Button label={copy.cancelImport} tone="ghost-danger" size="sm" width="auto"
                onPress={() => ask({ action: result.cancelAction, title: copy.cancelImport, message: copy.cancelConfirm })} /> : undefined}>
              <Chip label={result.statusLabel} palette={chipPalette(colors, statusTone(result.status))} />
            </GroupedRow>];
            if (result.status === 'STARTED' && result.current != null) rows.push(<GroupBody key={`${result.id}-progress`}>
              <Text style={[styles.copy, { color: colors.textMuted }]}>
                {result.progressLabel || copy.importLabel}: {result.current}{result.total ? ` / ${result.total}` : ''}
              </Text>
              {result.total ? <View accessibilityRole="progressbar"
                accessibilityLabel={result.progressLabel || copy.importLabel}
                accessibilityValue={{ min: 0, max: Number(result.total), now: Number(result.current) }}
                style={[styles.progressTrack, { backgroundColor: colors.surfaceStrong }]}>
                <View style={[styles.progressFill, {
                  backgroundColor: colors.accent, width: `${progressPercent(result.current, result.total)}%`,
                }]} />
              </View> : null}
            </GroupBody>);
            return rows;
          }) : empty(copy.noHistory)}
        </RowGroup>
        {paging ? <View style={styles.pagination}>
          <IconButton icon={actionIcons.chevronLeft} label={copy.previous} size={44} palette={colors}
            disabled={page === 1} onPress={() => changePage(page - 1)} />
          <Text style={[styles.copy, { color: colors.textSecondary }]}>{page}</Text>
          <IconButton icon={actionIcons.chevronRight} label={copy.next} size={44} palette={colors}
            disabled={!data.hasMore} onPress={() => changePage(page + 1)} />
        </View> : null}
      </View>

      {runs.length ? <RowGroup title={copy.runsTitle} palette={colors} headingLevel={headingLevel}>
        {runs.map(run => {
          const running = run.status === 'running';
          const label = running ? copy.cancelImport : copy.undoImport;
          return <GroupedRow key={run.id} multiline palette={colors} label={named(run, run.date)}
            detail={[[copy.created, run.created], [copy.updated, run.updated], [copy.skipped, run.skipped],
              [copy.failed, run.failed], [copy.remaining, run.remaining]]
              .filter(([, count]) => count).map(([name, count]) => `${name}: ${count}`).join(' · ') || run.statusLabel}
            accessory={<Button label={label} tone="ghost-danger" size="sm" width="auto"
              onPress={() => ask({ action: run.action, title: label, message: running ? copy.cancelConfirm : copy.removeItemsConfirm })} />} />;
        })}
      </RowGroup> : null}

      {cleanup.length ? <RowGroup title={copy.cleanupTitle} palette={colors} headingLevel={headingLevel}>
        {cleanup.map(row => <GroupedRow key={`${row.source || ''}-${row.mediaType}`} palette={colors}
          label={named(row, row.mediaLabel)} detail={String(row.count)}
          accessory={<Button label={copy.deleteAll} tone="ghost-danger" size="sm" width="auto"
            onPress={() => ask({ action: row.action, title: copy.deleteAll, message: row.confirm || copy.deleteAllConfirm })} />} />)}
      </RowGroup> : null}
    </> : null}

    {editingSchedule ? <ScheduleEditDialog schedule={editingSchedule}
      frequencies={data?.scheduleFrequencies || []} copy={copy} colors={colors} onAction={onAction}
      onClose={() => setEditingSchedule(null)} onSaved={reload} renderSheet={renderSheet} /> : null}

    <ConfirmDialog visible={Boolean(pending)} title={pending?.title || copy.confirm} message={pending?.message}
      confirmLabel={pending?.title} cancelLabel={copy.keep} busy={acting} error={actionError} palette={colors}
      onCancel={() => setPending(null)} onConfirm={act} />

    {detail ? <RatingSheet renderSheet={renderSheet} open fitContent title={detail.statusLabel || copy.detailsTitle}
      closeLabel={copy.close} onClose={() => setDetail(null)} palette={colors}>
      <View style={styles.stack}>
        {detail.errors ? <Text selectable style={[styles.copy, { color: colors.textSecondary }]}>{detail.errors}</Text> : null}
        {copied === 'error' ? <GroupNote tone="danger" palette={colors}>{copy.copyError}</GroupNote> : null}
        <Button label={copied === detail.id ? copy.copied : copy.copy} tone="surface" size="base"
          onPress={() => copyDetails(detail)} />
      </View>
    </RatingSheet> : null}
  </View>;
}

const styles = StyleSheet.create({
  container: { gap: 24, minWidth: 0 },
  section: { gap: 12, minWidth: 0 },
  stack: { gap: 12 },
  copy: { fontSize: 13, lineHeight: 19 },
  progressTrack: { height: 6, borderRadius: 3, overflow: 'hidden' },
  progressFill: { height: 6 },
  actions: { flexDirection: 'row', flexWrap: 'wrap', gap: 8, paddingTop: 2 },
  pagination: { flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 12 },
});
