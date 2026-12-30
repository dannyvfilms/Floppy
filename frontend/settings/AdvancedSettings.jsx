import React, { useEffect, useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';
import { FormSaveBar } from '../ui/FormSaveBar';
import { ExpandableRow, GroupedRow, GroupedSwitchRow, GroupedTextRow, GroupNote, RowGroup } from '../ui/GroupedRows';
import { ConfirmDialog } from './ConfirmDialog';
import { themePalette } from '../ui/themePalette';

const defaultPalette = themePalette([
  'background', 'pageBackground', 'surface', 'surfaceStrong', 'surfaceMuted', 'border', 'text',
  'textSecondary', 'textMuted', 'accent', 'accentStrong', 'link', 'success', 'warning', 'danger',
  'badgeBorder', 'badgeBackground', 'badgeText', 'badgeHover',
], {
  radius: 6,
  focusStyle: {},
});

const defaultCacheCopy = {
  search: {
    title: 'Clear Search Cache?',
    message: 'This is the one shared cache here. Clearing it affects every user on this Floppy instance, not just you.',
    warning: 'No data is lost. The next search anyone makes will be a bit slower while it re-fetches from TMDB, TVDB, and the other providers.',
  },
  history: {
    title: 'Clear History Cache?',
    message: 'Only affects your own account. Your watch history itself is not touched. This only clears the cached, day-by-day rendering of it.',
    warning: 'The History page will rebuild itself the next time you open it, which may take a moment the first time.',
  },
  statistics: {
    title: 'Clear Statistics Cache?',
    message: 'Only affects your own account. No underlying data is touched, only the cached charts and totals.',
    warning: 'Statistics rebuild in the background rather than on your next page load. Expect placeholder values for a bit until that finishes.',
  },
  discover: {
    title: 'Clear Discover Cache?',
    message: 'Only affects your own account. Your recommendation rows and taste profile get recomputed from scratch.',
    warning: 'Rows may look different or take a moment to repopulate. Shared provider data other users draw on is not affected.',
  },
  all: {
    title: 'Clear All Caches?',
    message: 'This runs all four clears at once: Search (instance-wide) plus your History, Statistics, and Discover caches.',
    warning: 'Search results go stale for every user until re-fetched. History and Discover rebuild as you browse, and Statistics shows placeholders until a background task finishes. No watch history, ratings, lists, or tracked media is deleted.',
  },
};

const defaultCacheRows = [
  { key: 'search', title: 'Search', description: 'Shared by everyone here' },
  { key: 'history', title: 'History', description: 'Your History page' },
  { key: 'statistics', title: 'Statistics', description: 'Your Statistics page' },
  { key: 'discover', title: 'Discover', description: 'Your recommendations' },
];

const defaultCacheConfirms = Object.fromEntries(
  Object.entries(defaultCacheCopy).map(([key, value]) => [key, {
    ...value,
    confirmLabel: key === 'all'
      ? 'Clear All Caches'
      : `Clear ${key.charAt(0).toUpperCase()}${key.slice(1)} Cache`,
  }]),
);

const defaultLabels = {
  working: 'Working…',
  logs: {
    title: 'Logs',
    intro: 'Read logs before you share them.',
    covers: 'Covers since',
    lastUnclean: 'Last unclean shutdown',
    download: 'Sanitized logs',
    downloadDiagnostics: 'Diagnostic report',
    bugReport: 'Report a bug',
  },
  imageCache: {
    title: 'Image caching',
    intro: 'Serves artwork through this server.',
    cachedImages: 'Cached images',
    diskUsage: 'Disk usage',
    toggleLabel: 'Cache external images',
    disabled: 'Disabled',
    enabled: 'Enabled',
    save: 'Save',
    clear: 'Clear image cache',
    confirmTitle: 'Clear Image Cache?',
    confirmMessage: 'Clear all cached external images? They will be downloaded again if caching remains enabled.',
    confirmWarning: 'Artwork may briefly reload the next time it is requested.',
    confirmLabel: 'Clear Image Cache',
    clearError: 'Could not clear the image cache.',
    saveError: 'Could not update image caching.',
    superuserOnly: 'Only a superuser can change this.',
    status: 'Status:',
    archiveForced: 'LOCAL_ARCHIVE keeps caching on.',
    archiveTitle: 'Local library archive',
    archiveIntro: 'Keeps tracked artwork and metadata.',
    archiveTracked: 'Tracked items',
    archiveReady: 'Archived artwork',
    archivePending: 'Pending',
    archiveUnavailable: 'Unavailable',
    archiveMissing: 'Known missing',
    archiveBytes: 'Archive size',
    archiveLastScan: 'Last scan: {when}',
    archiveNever: 'not yet run',
    archiveReconcile: 'Reconcile archive now',
    archiveStorage: 'Archive storage is not writable.',
    archiveReconcileError: 'Could not queue archive reconciliation.',
  },
  cache: {
    title: 'Caches',
    intro: 'Rebuilds from your data. Nothing is lost.',
    clear: 'Clear',
    clearAll: 'Clear all caches',
    clearing: '{kind} cache is clearing…',
    confirmError: 'Could not clear that cache.',
    rows: defaultCacheRows,
    confirms: defaultCacheConfirms,
  },
  serverPort: {
    title: 'Server port',
    introManage: 'Only change if port 8000 is taken.',
    introReadOnly: 'An administrator can change this.',
    runningListener: 'Running',
    configuredPort: 'Configured',
    notReported: 'Not reported',
    unavailable: 'Unavailable',
    savedFallback: 'Saved',
    configuredHelp: 'From {source}',
    unreadable: 'Unreadable',
    notEvaluated: 'Not evaluated',
    environmentBody: '{name} is set, so change it there.',
    configEnvironmentTitle: 'Environment server port is invalid',
    configSavedTitle: 'Saved server port cannot be read',
    configAdminTitle: 'Ask an administrator to fix the port.',
    configEnvironmentHelp: 'Correct {name} before you restart Floppy.',
    configSavedHelp: 'Reset the saved value or correct the file.',
    portLabel: 'New port',
    save: 'Save port',
    reset: 'Reset saved value',
    invalidPort: 'Use an integer from 1 through 65535.',
    notesTitle: 'Deployment notes',
    notes: [
      { label: 'Change the host port', value: '9000:8000' },
      { label: 'Move the listener too', value: '9000:9000' },
      { label: 'Shared network', value: 'Publish on owner' },
    ],
  },
};

function format(template, values) {
  return String(template || '').replace(/\{(\w+)\}/g, (match, key) =>
    values[key] === undefined ? match : String(values[key]));
}

function mergeLabels(defaults, labels) {
  return { ...defaults, ...(labels || {}) };
}

function useColors(palette) {
  return { ...defaultPalette, ...palette, link: palette?.link || palette?.accent || defaultPalette.link };
}

function StatusLine({ busy, error, success, colors, working = 'Working…' }) {
  if (!busy && !error && !success) return null;
  const color = error ? colors.danger : success ? colors.success : colors.textMuted;
  return <Text accessibilityRole={error ? 'alert' : undefined} accessibilityLiveRegion="polite"
    style={[styles.status, { color }]}>{error || success || (typeof busy === 'string' ? busy : working)}</Text>;
}

export function LogsCard({
  isSuperuser = false,
  logsSince,
  lastUncleanExit,
  bugReportUrl,
  busy = false,
  error,
  success,
  onDownloadLogs,
  onDownloadDiagnostics,
  onOpenUrl,
  palette = {},
  labels = {},
  icons = {},
}) {
  const colors = useColors(palette);
  const copy = mergeLabels(defaultLabels.logs, labels);
  return <View>
    <RowGroup title={copy.title} headingLevel={3} palette={colors} note={copy.intro}>
      {logsSince ? <GroupedRow label={copy.covers} value={logsSince} multiline palette={colors} /> : null}
      {lastUncleanExit ? <GroupedRow label={copy.lastUnclean} value={lastUncleanExit} multiline palette={colors} /> : null}
      {isSuperuser ? <GroupedRow label={copy.download} chevron disabled={busy} palette={colors}
        onPress={onDownloadLogs} /> : null}
      {onDownloadDiagnostics ? <GroupedRow label={copy.downloadDiagnostics} chevron disabled={busy} palette={colors}
        onPress={onDownloadDiagnostics} /> : null}
      <GroupedRow label={copy.bugReport} chevron disabled={!onOpenUrl} palette={colors}
        onPress={() => onOpenUrl?.(bugReportUrl)} />
    </RowGroup>
    <StatusLine busy={busy} error={error} success={success} colors={colors}
      working={defaultLabels.working} />
  </View>;
}

export function ImageCacheCard({
  isSuperuser = false,
  enabled = false,
  configured,
  count = 0,
  size = '0 B',
  archiveEnabled = false,
  archive = {},
  archiveSize = '0 B',
  archiveBusy = false,
  archiveError,
  archiveSuccess,
  onReconcile,
  busy = false,
  error,
  success,
  onSave,
  onClear,
  palette = {},
  labels = {},
  icons = {},
}) {
  const colors = useColors(palette);
  const copy = mergeLabels(defaultLabels.imageCache, labels);
  const saved = configured === undefined ? Boolean(enabled) : Boolean(configured);
  const [draft, setDraft] = useState(saved);
  const [confirming, setConfirming] = useState(false);
  const [confirmError, setConfirmError] = useState('');

  useEffect(() => {
    setDraft(saved);
  }, [saved]);

  async function clear() {
    setConfirmError('');
    try {
      await onClear?.();
      setConfirming(false);
    } catch (failure) {
      setConfirmError(failure?.message || copy.clearError);
    }
  }

  return <View style={styles.groupStack}>
    <RowGroup title={copy.title} headingLevel={3} palette={colors} note={copy.intro}>
      <GroupedRow label={copy.cachedImages} value={String(count)} palette={colors} />
      <GroupedRow label={copy.diskUsage} value={size} palette={colors} />
      {isSuperuser ? <GroupedSwitchRow label={copy.toggleLabel} value={draft}
        onValueChange={setDraft} disabled={busy} palette={colors} /> :
        <GroupedRow label={copy.status} value={enabled ? copy.enabled : copy.disabled} palette={colors} />}
      {isSuperuser ? <GroupedRow label={copy.clear} tone="danger" palette={colors}
        onPress={() => { setConfirmError(''); setConfirming(true); }} /> : null}
    </RowGroup>
    {isSuperuser ? <>
      <FormSaveBar dirty={draft !== saved} saving={busy} disabled={draft === saved}
        error={error} onSave={() => onSave?.(draft)} saveLabel={copy.save}
        palette={colors} />
    </> : null}
    {!isSuperuser ? <GroupNote palette={colors}>{copy.superuserOnly}</GroupNote> : null}
    {archiveEnabled ? <RowGroup title={copy.archiveTitle} headingLevel={3} palette={colors} note={copy.archiveIntro}>
      {[
        [copy.archiveTracked, archive.tracked_items ?? 0],
        [copy.archiveReady, archive.ready_assets ?? 0],
        [copy.archivePending, archive.pending_assets ?? 0],
        [copy.archiveUnavailable, archive.unavailable_assets ?? 0],
        [copy.archiveMissing, archive.missing_assets ?? 0],
        [copy.archiveBytes, archiveSize || '0 B'],
      ].map(([label, value]) => <GroupedRow key={label} label={label} value={String(value)} palette={colors} />)}
      <GroupedRow label={format(copy.archiveLastScan, { when: archive.last_scan_at || copy.archiveNever })} palette={colors} />
      {isSuperuser && onReconcile ? <GroupedRow label={copy.archiveReconcile} tone="accent" disabled={archiveBusy}
        onPress={onReconcile} palette={colors} /> : null}
    </RowGroup> : null}
    {archiveEnabled ? <GroupNote palette={colors}>{copy.archiveForced}</GroupNote> : null}
    {archiveEnabled && archive.storage_writable === false ?
      <GroupNote tone="danger" palette={colors}>{copy.archiveStorage}</GroupNote> : null}
    {archiveEnabled ? <StatusLine busy={archiveBusy} error={archiveError} success={archiveSuccess}
      colors={colors} working={defaultLabels.working} /> : null}
    {isSuperuser ? <>
      <ConfirmDialog visible={confirming} title={copy.confirmTitle}
        message={copy.confirmMessage}
        warning={copy.confirmWarning}
        confirmLabel={copy.confirmLabel} busy={busy} error={confirmError}
        palette={colors}
        onCancel={() => setConfirming(false)} onConfirm={clear} />
    </> : null}
    <StatusLine success={success} colors={colors}
      working={defaultLabels.working} />
  </View>;
}

export function CacheManagementCard({
  busyKind = '',
  error,
  success,
  onClear,
  palette = {},
  labels = {},
  icons = {},
}) {
  const colors = useColors(palette);
  const copy = mergeLabels(defaultLabels.cache, labels);
  const [pending, setPending] = useState('');
  const [confirmError, setConfirmError] = useState('');
  const confirmCopy = (copy.confirms || defaultLabels.cache.confirms)[pending]
    || defaultLabels.cache.confirms.all;

  async function confirm() {
    setConfirmError('');
    try {
      await onClear?.(pending);
      setPending('');
    } catch (failure) {
      setConfirmError(failure?.message || copy.confirmError);
    }
  }

  return <>
  <RowGroup title={copy.title} headingLevel={3} palette={colors} note={copy.intro}>
    {(copy.rows || defaultLabels.cache.rows).map(row => <GroupedRow key={row.key}
      label={row.title} detail={row.description} palette={colors}
      onPress={() => { setConfirmError(''); setPending(row.key); }} />)}
    <GroupedRow label={copy.clearAll} tone="danger"
      onPress={() => { setConfirmError(''); setPending('all'); }} palette={colors} />
  </RowGroup>
    {busyKind || error || success ? <StatusLine busy={busyKind ? format(copy.clearing, { kind: busyKind }) : ''}
      error={error} success={success} colors={colors} working={defaultLabels.working} /> : null}
    <ConfirmDialog visible={Boolean(pending)} title={confirmCopy.title} message={confirmCopy.message}
      warning={confirmCopy.warning} confirmLabel={confirmCopy.confirmLabel}
      busy={Boolean(busyKind)} error={confirmError} palette={colors}
      onCancel={() => setPending('')} onConfirm={confirm} />
  </>;
}

export function ServerPortCard({
  canManage = false,
  runtimePort,
  configuredPort,
  configuredSource,
  savedPort,
  defaultPort = 8000,
  savedFallbackUnreadable = false,
  environmentOverride = false,
  environmentName = 'FLOPPY_PORT',
  configError,
  configErrorPresent = false,
  configErrorSource = '',
  showReset = false,
  busy = false,
  error,
  success,
  onSave,
  onReset,
  palette = {},
  labels = {},
  icons = {},
}) {
  const colors = useColors(palette);
  const copy = mergeLabels(defaultLabels.serverPort, labels);
  const [port, setPort] = useState(String(savedPort ?? configuredPort ?? defaultPort));
  const [formError, setFormError] = useState('');

  useEffect(() => {
    setPort(String(savedPort ?? configuredPort ?? defaultPort));
    setFormError('');
  }, [savedPort, configuredPort, defaultPort]);

  function save() {
    const value = Number(port);
    if (!Number.isInteger(value) || value < 1 || value > 65535) {
      setFormError(copy.invalidPort);
      return;
    }
    setFormError('');
    onSave?.(value);
  }

  const savedLabel = savedFallbackUnreadable ? copy.unreadable
    : configErrorSource === 'environment' ? copy.notEvaluated
      : savedPort ? String(savedPort) : String(defaultPort);

  const problem = configError || configErrorPresent;
  const invalid = canManage
    ? [configErrorSource === 'environment' ? copy.configEnvironmentTitle : copy.configSavedTitle, configError,
      configErrorSource === 'environment' ? format(copy.configEnvironmentHelp, { name: environmentName }) : copy.configSavedHelp]
    : [copy.configAdminTitle];

  return <View style={styles.groupStack}>
    <View>
      <RowGroup title={copy.title} headingLevel={3} palette={colors} note={canManage ? copy.introManage : copy.introReadOnly}>
        <GroupedRow label={copy.runningListener} value={runtimePort ? String(runtimePort) : copy.notReported} palette={colors} />
        <GroupedRow label={copy.configuredPort} value={configuredPort ? String(configuredPort) : copy.unavailable}
          detail={configuredPort ? format(copy.configuredHelp, { source: configuredSource || 'default' }) : undefined}
          palette={colors} />
        {canManage ? <GroupedRow label={copy.savedFallback} value={savedLabel} palette={colors} /> : null}
        {canManage ? <GroupedTextRow label={copy.portLabel} keyboardType="number-pad" editable={!environmentOverride && !busy}
          onChangeText={setPort} value={port} error={formError} palette={colors} /> : null}
        {canManage ? <GroupedRow label={copy.save} tone="accent" disabled={environmentOverride || busy} onPress={save}
          palette={colors} /> : null}
        {canManage && showReset ? <GroupedRow label={copy.reset} disabled={busy} onPress={onReset} palette={colors} /> : null}
      </RowGroup>
      {environmentOverride ? <GroupNote palette={colors}>
        {format(copy.environmentBody, { name: environmentName })}
      </GroupNote> : null}
      {problem ? <GroupNote tone="danger" palette={colors}>{invalid.filter(Boolean).join(' ')}</GroupNote> : null}
      {busy || error || success ? <StatusLine busy={busy} error={error} success={success} colors={colors}
        working={defaultLabels.working} /> : null}
    </View>
    <RowGroup palette={colors}>
      <ExpandableRow label={copy.notesTitle} palette={colors}>
        {(copy.notes || defaultLabels.serverPort.notes).map(note => <GroupedRow key={note.label}
          label={note.label} value={note.value} multiline palette={colors} />)}
      </ExpandableRow>
    </RowGroup>
  </View>;
}

const styles = StyleSheet.create({
  groupStack: { gap: 16, minWidth: 0 },
  status: { fontSize: 12, lineHeight: 17, marginTop: 8 },
});
