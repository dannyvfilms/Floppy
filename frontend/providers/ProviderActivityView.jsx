import { uiLabels, uiText } from '../ui/uiText';
import React, { useEffect, useRef, useState } from 'react';
import { Image, Pressable, StyleSheet, Text, View, useColorScheme } from 'react-native';
import { ActivityList } from '../ui/controls/ActivityList';
import { Button } from '../ui/Button';
import { Chip } from '../settings/Chip';
import { Dialog } from '../ui/controls/Dialog';
import { Form, useForm } from '../ui/controls/Form';
import { SelectField } from '../ui/SelectField';
import { SettingsCard } from '../settings/SettingsCard';
import { TextField } from '../ui/TextField';
import { Icon } from '../ui/Icon';
import { isLightTheme, toneText } from '../settings/statusTones';

const DEFAULT_PALETTE = {
  background: '#18181b',
  surface: '#27272a',
  surfaceStrong: '#3f3f46',
  surfaceMuted: '#52525b',
  border: '#3f3f46',
  text: '#fafafa',
  textSecondary: '#d4d4d8',
  textMuted: '#a1a1aa',
  accent: '#6366f1',
  accentStrong: '#4f46e5',
  accentText: '#ffffff',
  danger: '#ef4444',
  success: '#10b981',
  warning: '#f59e0b',
  badgeBorder: '#3f3f46',
  badgeBackground: '#3f3f46',
  badgeText: '#d4d4d8',
  badgeHover: '#52525b',
  radius: 6,
};

const DEFAULT_BUTTON_PALETTE = {
  primary: { background: '#4f46e5', pressed: '#4338ca', hovered: '#4338ca', text: '#ffffff', border: 'transparent' },
  surface: { background: '#3f3f46', pressed: '#52525b', hovered: '#52525b', text: '#fafafa', border: '#3f3f46' },
  'danger-solid': { background: '#dc2626', pressed: '#b91c1c', hovered: '#b91c1c', text: '#ffffff', border: 'transparent' },
  radius: 6,
};

const DEFAULT_LABELS = uiLabels({
  loading: 'Loading import activity…',
  loadError: 'Could not load import activity.',
  retry: 'Retry',
  schedulesTitle: 'Active Periodic Imports',
  noSchedules: 'No periodic imports configured',
  removeSchedule: 'Remove schedule',
  editSchedule: 'Edit schedule',
  editScheduleTitle: 'Edit import frequency',
  frequency: 'Frequency',
  importTime: 'Import Time',
  saveSchedule: 'Save schedule',
  customSchedule: 'Custom schedule',
  username: 'Username',
  mode: 'Mode',
  lastImport: 'Last Import',
  nextImport: 'Next Import',
  historyTitle: 'Import History',
  historyWindow: 'Showing import activity from the last 7 days.',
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
  runsWindow: 'Counts and undo options for supported imports.',
  created: 'Created',
  updated: 'Updated',
  skipped: 'Skipped',
  failed: 'Failed',
  remaining: 'Remaining',
  undoImport: 'Undo this import',
  removeItemsConfirm: 'Remove the items this import created? This cannot be undone.',
  cleanupTitle: 'Imported Media by Source',
  cleanupWindow: 'Permanently delete everything of a media type imported from this source.',
  deleteAll: 'Delete all',
  deleteAllConfirm: 'Permanently delete all items of this media type imported from AniList? This cannot be undone.',
  detailsTitle: 'Import details',
  close: 'Close',
});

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

function Section({ title, description, colors, children, headingLevel, icon }) {
  return <SettingsCard title={title} palette={colors} headingLevel={headingLevel}
    icon={icon ? <Icon spec={icon} color={colors.link || colors.accent} size={24} /> : null}>
    {description ? <Text style={[styles.description, { color: colors.textMuted }, colors.pageCards && { fontSize: 14, lineHeight: 20, marginBottom: 4 }]}>{description}</Text> : null}
    {children}
  </SettingsCard>;
}

function Source({ row, colors }) {
  return <View style={{ flexDirection: 'row', alignItems: 'center', gap: 8, flexShrink: 1 }}>
    {row.sourceLogo ? <Image source={{ uri: row.sourceLogo }} accessibilityLabel="" style={{ width: 24, height: 24 }} resizeMode="contain" /> : null}
    <Text style={[styles.rowTitle, { color: colors.text }, colors.pageCards && { fontSize: 16, lineHeight: 24, fontWeight: '500' }]}>{row.sourceLabel || row.source}</Text>
  </View>;
}

// The universal Form owns transport, so its buttons ask the form context to
// submit instead of relying on browser submit semantics.
function SubmitButton({ label, tone, palette, textOnly = false }) {
  const form = useForm();
  if (textOnly) return <Pressable accessibilityRole="button" accessibilityLabel={label}
    accessibilityState={{ disabled: form.isSubmitting, busy: form.isSubmitting }} disabled={form.isSubmitting}
    onPress={() => form.submit()} style={{ alignSelf: 'flex-start' }}>
    <Text style={{ color: palette['ghost-danger']?.text || palette['danger-solid']?.background,
      fontSize: 12, lineHeight: 16 }}>{label}</Text>
  </Pressable>;
  return <Button label={label} tone={tone} palette={palette}
    busy={form.isSubmitting} disabled={form.isSubmitting}
    onPress={() => form.submit()} />;
}

const DAY_FREQUENCIES = new Set(['daily', '2days', 'weekly']);

function ScheduleEditDialog({ schedule, frequencies, csrf, returnTo, copy, colors, buttons, onSubmit, onClose, onSaved }) {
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
      const result = await onSubmit({
        action: schedule.edit.action, csrf, returnTo,
        values: { task_name: schedule.name, frequency, time },
      });
      if (result === false) return;
      onSaved?.();
      onClose();
    } catch (reason) { setError(reason?.message || uiText('The request failed. Try again.')); }
    finally { setBusy(false); }
  }
  return <Dialog open title={copy.editScheduleTitle} onClose={onClose} palette={colors}
    closeLabel={copy.close}>
    <View style={styles.stack}>
      <Text style={[styles.copy, { color: colors.textSecondary }]}>{schedule.sourceLabel || schedule.source}</Text>
      <SelectField label={copy.frequency} name="frequency" value={frequency}
        options={options} onChange={event => setFrequency(event.target.value)} palette={colors} />
      {DAY_FREQUENCIES.has(frequency) ? <TextField label={copy.importTime} name="time" value={time}
        onChangeText={setTime} type="time" palette={colors} /> : null}
      {error ? <Text accessibilityRole="alert" style={[styles.copy, { color: colors.danger }]}>{error}</Text> : null}
      <View style={styles.actions}>
        <Button label={copy.saveSchedule} busy={busy} disabled={busy || !frequency} onPress={save} palette={buttons} />
        <Button label={copy.close} tone="surface" disabled={busy} onPress={onClose} palette={buttons} />
      </View>
    </View>
  </Dialog>;
}

/**
 * Universal provider activity tab. The adapter owns the activity request,
 * paging destination, clipboard and form transport; this component only keeps
 * the transient snapshot, polling, expanded-detail and copy-feedback state.
 *
 * onFetch({ page, signal }) -> { schedules, results, hasMore, active, runs, cleanup }
 * onPageChange(nextPage), onCopy(text), onSubmit({ action, csrf, returnTo, values, event }),
 * onConfirm(message) and optional onRetry() are supplied by the platform adapter.
 */
export function ProviderActivityView({
  model = {},
  t,
  labels,
  palette = {},
  buttonPalette = {},
  page: pageProp,
  initialData = null,
  pollInterval = 5000,
  onFetch,
  onPageChange,
  onCopy,
  onSubmit,
  onConfirm,
  onRetry,
  showSources = false,
  headingLevel,
  icons = {},
}) {
  const light = isLightTheme(palette, useColorScheme());
  const colors = { ...DEFAULT_PALETTE, ...palette, isLight: light };
  const buttons = { ...DEFAULT_BUTTON_PALETTE, ...buttonPalette };
  const copy = resolveLabels(DEFAULT_LABELS, model, labels, t);
  const [data, setData] = useState(initialData);
  const [internalPage, setInternalPage] = useState(1);
  const [error, setError] = useState(false);
  const [retry, setRetry] = useState(0);
  const [openDetails, setOpenDetails] = useState(() => new Set());
  const [detail, setDetail] = useState(null);
  const [editingSchedule, setEditingSchedule] = useState(null);
  const [copied, setCopied] = useState('');
  const copyTimer = useRef(null);
  const onFetchRef = useRef(onFetch);
  onFetchRef.current = onFetch;
  const dataRef = useRef(data);
  dataRef.current = data;
  const page = pageProp ?? internalPage;

  useEffect(() => () => clearTimeout(copyTimer.current), []);

  useEffect(() => {
    if (openDetails.size || editingSchedule) return undefined;
    const loader = onFetchRef.current;
    if (typeof loader !== 'function') {
      if (!dataRef.current) setError(true);
      return undefined;
    }
    const controller = new AbortController();
    let timer;
    async function load() {
      try {
        const next = await loader({ page, signal: controller.signal });
        if (controller.signal.aborted) return;
        if (!next) throw new Error(uiText('Activity response missing'));
        setData(next);
        setError(false);
        if (next.active) timer = setTimeout(load, pollInterval);
      } catch {
        if (!controller.signal.aborted) setError(true);
      }
    }
    load();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [page, retry, openDetails.size, editingSchedule, pollInterval]);

  function changePage(nextPage) {
    if (nextPage < 1) return;
    setData(null);
    setError(false);
    if (pageProp === undefined) setInternalPage(nextPage);
    onPageChange?.(nextPage);
  }

  function retryLoad() {
    setError(false);
    setRetry(value => value + 1);
    onRetry?.();
  }

  function openDetail(result) {
    setOpenDetails(previous => {
      const next = new Set(previous);
      next.add(result.id);
      return next;
    });
    setDetail(result);
  }

  function closeDetail() {
    if (!detail) return;
    const id = detail.id;
    setDetail(null);
    setOpenDetails(previous => {
      const next = new Set(previous);
      next.delete(id);
      return next;
    });
  }

  async function copyDetails(result) {
    try {
      if (typeof onCopy !== 'function') throw new Error(uiText('Clipboard adapter missing'));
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
  const pagingLocked = openDetails.size > 0;
  const List = colors.pageCards ? View : ActivityList;
  const listProps = colors.pageCards ? { role: 'list', style: { gap: 12 } } : { palette: colors };
  const nativeRow = colors.pageCards ? { paddingVertical: 16, paddingHorizontal: 16, gap: 4, backgroundColor: colors.surfaceStrong, borderRadius: colors.radius } : null;
  const nativeEmpty = colors.pageCards ? { padding: 24, gap: 4, backgroundColor: colors.surfaceStrong, borderRadius: colors.radius, alignItems: 'center' } : { gap: 4 };

  return <View testID="provider-activity" style={[styles.container, colors.pageCards && { gap: 24 }]}>
    {error ? <View accessibilityRole="alert" style={[styles.alert, { borderColor: colors.danger }]}>
      <Text style={[styles.copy, { color: colors.textSecondary }]}>{copy.loadError}</Text>
      <Button label={copy.retry} tone="surface" onPress={retryLoad} palette={buttons} />
    </View> : null}
    {!data && !error ? <Text accessibilityLiveRegion="polite" style={[styles.copy, { color: colors.textMuted }]}>
      {copy.loading}
    </Text> : null}

    {data ? <>
      <Section title={copy.schedulesTitle} description={copy.schedulesCopy} colors={colors} headingLevel={headingLevel} icon={icons.schedules}>
        {schedules.length ? <List {...listProps}>
          {schedules.map((schedule, index) => <View key={schedule.id}
            style={[styles.row, nativeRow, !colors.pageCards && index > 0 && { borderTopWidth: 1, borderTopColor: colors.border }]}>
            <View style={styles.rowHeading}>
              {showSources ? <Source row={schedule} colors={colors} /> : null}
              <Text style={[styles.rowTitle, { color: colors.text }]}>{schedule.schedule}</Text>
              <View style={{ flexDirection: 'row', alignItems: 'center', gap: 8 }}>
                {schedule.edit ? <Button label={copy.editSchedule} tone="surface"
                  onPress={() => setEditingSchedule(schedule)} palette={buttons} /> : null}
                <Form key={schedule.name} action={schedule.action} csrf={model.csrf} returnTo={model.next}
                  defaultValues={{ task_name: schedule.name }}
                  onSubmit={onSubmit} onConfirm={onConfirm}>
                  <SubmitButton label={copy.removeSchedule} tone="danger-solid" palette={buttons} />
                </Form>
              </View>
            </View>
            {schedule.username ? <Text style={[styles.copy, { color: colors.textSecondary }]}>
              {copy.username}: {schedule.username}
            </Text> : null}
            <Text style={[styles.copy, { color: colors.textMuted }]}>{copy.mode}: {schedule.mode}</Text>
            <Text style={[styles.copy, { color: colors.textMuted }]}>{copy.lastImport}: {schedule.lastRun || '-'}</Text>
            <Text style={[styles.copy, { color: colors.textMuted }]}>{copy.nextImport}: {schedule.nextRun || '-'}</Text>
          </View>)}
        </List> : <View style={nativeEmpty}>
          <Text style={[styles.copy, { color: colors.textMuted }, colors.pageCards && { fontSize: 14, lineHeight: 20, textAlign: 'center' }]}>{copy.noSchedules}</Text>
          {copy.noSchedulesHint ? <Text style={[styles.meta, { color: colors.textMuted }, colors.pageCards && { lineHeight: 16, textAlign: 'center' }]}>{copy.noSchedulesHint}</Text> : null}
        </View>}
      </Section>

      <Section title={copy.historyTitle} description={copy.historyWindow} colors={colors} headingLevel={headingLevel} icon={icons.history}>
        {results.length ? <List {...listProps}>
          {results.map((result, index) => <View key={result.id}
            style={[styles.row, nativeRow, !colors.pageCards && index > 0 && { borderTopWidth: 1, borderTopColor: colors.border }]}>
            <View style={styles.rowHeading}>
              <Chip label={result.statusLabel} palette={chipPalette(colors, statusTone(result.status))} />
              {showSources ? <Source row={result} colors={colors} /> : null}
              <Text style={[styles.meta, { color: colors.textSecondary }]}>{result.date}</Text>
            </View>
            {result.summary ? <Text style={[styles.copy, { color: colors.textSecondary }]}>{result.summary}</Text> : null}
            {result.status === 'STARTED' && result.current != null ? <View style={styles.progressBlock}>
              <Text style={[styles.copy, { color: colors.textMuted }]}>
                {result.progressLabel || copy.importLabel}: {result.current}{result.total ? ` / ${result.total}` : ''}
              </Text>
              {result.total ? <View accessibilityRole="progressbar"
                accessibilityLabel={result.progressLabel || copy.importLabel}
                accessibilityValue={{ min: 0, max: Number(result.total), now: Number(result.current) }}
                style={[styles.progressTrack, { backgroundColor: colors.surfaceStrong }]}>
                <View style={[styles.progressFill, {
                  backgroundColor: colors.accent,
                  width: `${progressPercent(result.current, result.total)}%`,
                }]} />
              </View> : null}
            </View> : null}
            {result.cancelAction ? <Form action={result.cancelAction} csrf={model.csrf} returnTo={model.next}
              confirm={copy.cancelConfirm} onSubmit={onSubmit} onConfirm={onConfirm}>
              <SubmitButton label={copy.cancelImport} tone="danger-solid" palette={buttons} />
            </Form> : null}
            {result.errors ? <View style={styles.actions}>
              <Button label={result.status === 'FAILURE' ? copy.showTraceback : copy.showDetails}
                tone="surface" onPress={() => openDetail(result)} palette={buttons} />
            </View> : null}
          </View>)}
        </List> : <View style={nativeEmpty}>
          <Text style={[styles.copy, { color: colors.textMuted }, colors.pageCards && { fontSize: 14, lineHeight: 20, textAlign: 'center' }]}>{copy.noHistory}</Text>
          {copy.noHistoryHint ? <Text style={[styles.meta, { color: colors.textMuted }, colors.pageCards && { lineHeight: 16, textAlign: 'center' }]}>{copy.noHistoryHint}</Text> : null}
        </View>}
        {copied === 'error' ? <Text accessibilityRole="alert" style={[styles.copy, { color: colors.danger }]}>
          {copy.copyError}
        </Text> : null}
        {paging ? <View style={styles.pagination}>
          <Button label={copy.previous} tone="surface"
            disabled={page === 1 || pagingLocked} onPress={() => changePage(page - 1)} palette={buttons} />
          <Text style={[styles.pageLabel, { color: colors.textSecondary }]}>{page}</Text>
          <Button label={copy.next} tone="surface"
            disabled={!data.hasMore || pagingLocked} onPress={() => changePage(page + 1)} palette={buttons} />
        </View> : null}
      </Section>

      {runs.length ? <Section title={copy.runsTitle} description={copy.runsWindow} colors={colors} headingLevel={headingLevel} icon={icons.runs}>
        <List {...listProps}>
          {runs.map((run, index) => <View key={run.id}
            style={[styles.row, nativeRow, colors.pageCards && { gap: 0 }, !colors.pageCards && index > 0 && { borderTopWidth: 1, borderTopColor: colors.border }]}>
            <View style={colors.pageCards ? { gap: 8, marginBottom: 8 } : undefined}>
            <View style={[styles.rowHeading, colors.pageCards && { justifyContent: 'flex-start', gap: 12 }]}>
              {colors.pageCards && run.status === 'completed' ? <Text style={{ color: colors.importRunCompletedText,
                backgroundColor: colors.importRunCompletedBackground, paddingHorizontal: 8, paddingVertical: 4,
                fontSize: 12, lineHeight: 16, borderRadius: colors.radius }}>{run.statusLabel}</Text>
                : <Chip label={run.statusLabel} palette={chipPalette(colors, statusTone(run.status))} />}
              {showSources ? <Source row={run} colors={colors} /> : null}
              {!colors.pageCards ? <Text style={[styles.meta, { color: colors.textSecondary }]}>{run.date}</Text> : null}
            </View>
            {colors.pageCards ? <Text style={[styles.meta, { color: colors.textMuted, lineHeight: 16 }]}>{run.date}</Text> : null}
            </View>
            <Text style={[styles.copy, { color: colors.textMuted }, colors.pageCards && { fontSize: 14, lineHeight: 20, color: colors.textSecondary }]}>
              {copy.created}: {run.created} · {copy.updated}: {run.updated} · {copy.skipped}: {run.skipped} · {copy.failed}: {run.failed}
              {run.remaining != null ? ` · ${copy.remaining}: ${run.remaining}` : ''}
            </Text>
            <View style={colors.pageCards ? { marginTop: 8 } : undefined}><Form action={run.action} csrf={model.csrf} returnTo={model.next}
              confirm={run.status === 'running' ? copy.cancelConfirm : copy.removeItemsConfirm}
              onSubmit={onSubmit} onConfirm={onConfirm}>
              <SubmitButton label={run.status === 'running' ? copy.cancelImport : copy.undoImport}
                tone="danger-solid" palette={buttons} textOnly={Boolean(colors.pageCards)} />
            </Form></View>
          </View>)}
        </List>
      </Section> : null}

      {cleanup.length ? <Section title={copy.cleanupTitle} description={copy.cleanupWindow} colors={colors} headingLevel={headingLevel} icon={icons.cleanup}>
        <List {...listProps}>
          {cleanup.map((row, index) => <View key={`${row.source || ''}-${row.mediaType}`}
            style={[styles.cleanupRow, nativeRow, colors.pageCards && { gap: 12 }, !colors.pageCards && index > 0 && { borderTopWidth: 1, borderTopColor: colors.border }]}>
            {colors.pageCards ? <View style={{ flexDirection: 'row', alignItems: 'center', gap: 12, flexShrink: 1 }}>
              {showSources ? <Source row={row} colors={colors} /> : null}
              <Text style={{ color: colors.textSecondary, fontSize: 14, lineHeight: 20 }}>{row.mediaLabel} · {row.count} {row.count === 1 ? uiText('item') : uiText('items')}</Text>
            </View> : <>
              {showSources ? <Source row={row} colors={colors} /> : null}
              <Text style={[styles.copy, { color: colors.textSecondary }]}>{row.mediaLabel} · {row.count}</Text>
            </>}
            <Form action={row.action} csrf={model.csrf} returnTo={model.next}
              confirm={row.confirm || copy.deleteAllConfirm} onSubmit={onSubmit} onConfirm={onConfirm}>
              <SubmitButton label={copy.deleteAll} tone="danger-solid" palette={buttons} textOnly={Boolean(colors.pageCards)} />
            </Form>
          </View>)}
        </List>
      </Section> : null}
    </> : null}

    {editingSchedule ? <ScheduleEditDialog schedule={editingSchedule}
      frequencies={data?.scheduleFrequencies || []} csrf={model.csrf} returnTo={model.next}
      copy={copy} colors={colors} buttons={buttons} onSubmit={onSubmit}
      onClose={() => setEditingSchedule(null)}
      onSaved={() => setRetry(value => value + 1)} /> : null}

    <Dialog open={Boolean(detail)} title={detail?.statusLabel || copy.detailsTitle}
      closeLabel={copy.close} onClose={closeDetail} palette={colors}
      actions={detail ? [
        <Button key="copy" label={copied === detail.id ? copy.copied : copy.copy} tone="surface"
          onPress={() => copyDetails(detail)} palette={buttons} />,
        <Button key="close" label={copy.close} onPress={closeDetail} palette={buttons} />,
      ] : null}>
      {detail?.errors ? <Text selectable style={[styles.errorText, { color: colors.textSecondary }]}>
        {detail.errors}
      </Text> : null}
      {copied === 'error' ? <Text accessibilityRole="alert" style={[styles.copy, { color: colors.danger }]}>
        {copy.copyError}
      </Text> : null}
    </Dialog>
  </View>;
}

const styles = StyleSheet.create({
  container: { gap: 12 },
  alert: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', gap: 8, borderWidth: 1, borderRadius: 8, padding: 12 },
  description: { fontSize: 12, lineHeight: 17 },
  copy: { fontSize: 12, lineHeight: 17 },
  meta: { fontSize: 12, lineHeight: 17 },
  row: { gap: 4, paddingVertical: 10, paddingHorizontal: 4 },
  rowHeading: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 8 },
  rowTitle: { flexShrink: 1, fontSize: 14, fontWeight: '600' },
  progressBlock: { gap: 4, paddingTop: 2 },
  progressTrack: { height: 6, borderRadius: 3, overflow: 'hidden' },
  progressFill: { height: 6 },
  actions: { flexDirection: 'row', flexWrap: 'wrap', gap: 8, paddingTop: 2 },
  pagination: { flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 12, paddingTop: 4 },
  pageLabel: { fontSize: 12 },
  cleanupRow: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 8, paddingVertical: 10, paddingHorizontal: 4 },
  errorText: { fontSize: 12, lineHeight: 18 },
});
