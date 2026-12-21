import { uiLabels, uiText } from '../ui/uiText';
import React, { useEffect, useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';
import { Button } from '../ui/Button';
import { FormSaveBar } from '../ui/FormSaveBar';
import { GroupBody, GroupedRow, GroupedSwitchRow, GroupedTextRow, GroupNote, RowGroup } from '../ui/GroupedRows';
import { ConfirmDialog } from './ConfirmDialog';

const defaultPalette = {
  background: '#18181b',
  pageBackground: '#18181b',
  surface: '#27272a',
  surfaceStrong: '#3f3f46',
  surfaceMuted: '#52525b',
  border: '#52525b',
  text: '#fafafa',
  textSecondary: '#d4d4d8',
  textMuted: '#a1a1aa',
  accent: '#6366f1',
  accentStrong: '#4f46e5',
  link: '#818cf8',
  success: '#10b981',
  warning: '#f59e0b',
  danger: '#ef4444',
  badgeBorder: '#52525b',
  badgeBackground: '#3f3f46',
  badgeText: '#d4d4d8',
  badgeHover: '#52525b',
  radius: 6,
  focusStyle: {},
};

const defaultButtonPalette = {
  primary: { background: '#4f46e5', pressed: '#4338ca', hovered: '#4338ca', text: '#ffffff', border: 'transparent' },
  surface: { background: '#3f3f46', pressed: '#52525b', hovered: '#52525b', text: '#fafafa', border: '#3f3f46' },
  'danger-solid': { background: '#dc2626', pressed: '#b91c1c', hovered: '#b91c1c', text: '#ffffff', border: 'transparent' },
  'ghost-danger': { background: 'transparent', pressed: 'rgba(220, 38, 38, 0.18)', hovered: 'rgba(220, 38, 38, 0.18)', text: '#f87171', border: 'transparent' },
  radius: 6,
  focusStyle: {},
};

const defaultCacheCopy = {
  search: {
    title: uiText('Clear Search Cache?'),
    message: uiText('This is the one shared cache here. Clearing it affects every user on this Floppy instance, not just you.'),
    warning: 'No data is lost. The next search anyone makes will be a bit slower while it re-fetches from TMDB, TVDB, and the other providers.',
  },
  history: {
    title: uiText('Clear History Cache?'),
    message: uiText('Only affects your own account. Your watch history itself is not touched. This only clears the cached, day-by-day rendering of it.'),
    warning: 'The History page will rebuild itself the next time you open it, which may take a moment the first time.',
  },
  statistics: {
    title: uiText('Clear Statistics Cache?'),
    message: uiText('Only affects your own account. No underlying data is touched, only the cached charts and totals.'),
    warning: 'Statistics rebuild in the background rather than on your next page load. Expect placeholder values for a bit until that finishes.',
  },
  discover: {
    title: uiText('Clear Discover Cache?'),
    message: uiText('Only affects your own account. Your recommendation rows and taste profile get recomputed from scratch.'),
    warning: 'Rows may look different or take a moment to repopulate. Shared provider data other users draw on is not affected.',
  },
  all: {
    title: uiText('Clear All Caches?'),
    message: uiText('This runs all four clears at once: Search (instance-wide) plus your History, Statistics, and Discover caches.'),
    warning: 'Search results go stale for every user until re-fetched. History and Discover rebuild as you browse, and Statistics shows placeholders until a background task finishes. No watch history, ratings, lists, or tracked media is deleted.',
  },
};

const defaultCacheRows = [
  { key: 'search', title: uiText('Search Cache'), description: uiText('Provider search results (shared instance-wide)') },
  { key: 'history', title: uiText('History Cache'), description: uiText('Your cached History page (just you)') },
  { key: 'statistics', title: uiText('Statistics Cache'), description: uiText('Your cached Statistics page (just you)') },
  { key: 'discover', title: uiText('Discover Cache'), description: uiText('Your recommendation rows & taste profile (just you)') },
];

const defaultCacheConfirms = Object.fromEntries(
  Object.entries(defaultCacheCopy).map(([key, value]) => [key, {
    ...value,
    confirmLabel: key === 'all'
      ? uiText('Clear All Caches')
      : `Clear ${key.charAt(0).toUpperCase()}${key.slice(1)} Cache`,
  }]),
);

const defaultLabels = uiLabels({
  working: 'Working…',
  logs: {
    title: 'Logs & Bug Reports',
    intro: 'Logs may contain private activity. Administrators can download redacted logs and should review them before sharing. Everyone can download a diagnostic report with only server details and recent warnings and errors.',
    covers: 'Covers {when} onward.',
    lastUnclean: 'Last unclean shutdown: {when}',
    download: 'Download Sanitized Logs',
    downloadDiagnostics: 'Download Diagnostic Report',
    bugReport: 'File a Bug Report',
  },
  imageCache: {
    title: 'External Image Caching',
    intro: 'Proxy artwork from approved metadata providers through Floppy so browsers and API clients do not need direct access to those providers. Cached images use disk space and are removed automatically after 30 days without access.',
    cachedImages: 'Cached images',
    diskUsage: 'Disk usage',
    hosts: 'Only known provider image hosts are cached (including TMDB, TVDB, MyAnimeList, IGDB, Open Library, Hardcover, ComicVine, BoardGameGeek, MusicBrainz, Pocket Casts, iTunes, Kitsu, and AniList). Manual URLs, local services, placeholders, and unknown hosts stay unchanged.',
    toggleLabel: 'Enable external image caching',
    disabled: 'Disabled',
    enabled: 'Enabled',
    save: 'Save',
    clear: 'Clear Image Cache',
    confirmTitle: 'Clear Image Cache?',
    confirmMessage: 'Clear all cached external images? They will be downloaded again if caching remains enabled.',
    confirmWarning: 'Artwork may briefly reload the next time it is requested.',
    confirmLabel: 'Clear Image Cache',
    clearError: 'Could not clear the image cache.',
    saveError: 'Could not update image caching.',
    superuserOnly: 'Only a superuser can change this setting or clear the cache.',
    status: 'Status:',
    archiveForced: 'LOCAL_ARCHIVE is on, so image caching is forced on even if the saved preference is off. Turn the environment variable off and restart Floppy to return to the saved setting.',
    archiveTitle: 'Local library archive',
    archiveIntro: 'Tracked covers and stored metadata are kept under the Floppy data directory. Archived artwork is protected from stale cleanup and Clear Image Cache while the item stays tracked.',
    archiveTracked: 'Tracked items',
    archiveReady: 'Archived artwork',
    archivePending: 'Pending',
    archiveUnavailable: 'Unavailable',
    archiveMissing: 'Known missing',
    archiveBytes: 'Archive size',
    archiveLastScan: 'Last scan: {when}',
    archiveNever: 'not yet run',
    archiveReconcile: 'Reconcile archive now',
    archiveStorage: 'Archive storage is not writable. Existing good files are kept; new artwork will be retried after storage is repaired.',
    archiveReconcileError: 'Could not queue archive reconciliation.',
  },
  cache: {
    title: 'Cache Management',
    intro: 'Floppy caches computed pages (History, Statistics, Discover) and provider search results so they load fast. If one looks stale or wrong, clearing it forces a rebuild from your actual data. Nothing about your library, watch history, ratings, or lists is touched by any of these.',
    clear: 'Clear',
    clearAll: 'Clear All Caches',
    clearing: '{kind} cache is clearing…',
    confirmError: 'Could not clear that cache.',
    rows: defaultCacheRows,
    confirms: defaultCacheConfirms,
  },
  serverPort: {
    title: 'Server port',
    introManage: 'Change the public HTTP port only when another process in the same network namespace already uses port 8000. A normal Docker host-port change does not need this setting.',
    introReadOnly: 'This status is read-only for your account. An instance administrator can change the saved listener.',
    runningListener: 'Running listener',
    configuredPort: 'Configured port',
    notReported: 'Not reported',
    unavailable: 'Unavailable',
    savedFallback: 'Saved fallback',
    runningHelp: 'Listener reported by the current packaged launcher.',
    configuredHelp: 'Source: {source}',
    configuredUnavailable: 'Correct the active configuration before restart.',
    unreadable: 'Unreadable',
    notEvaluated: 'Not evaluated',
    unreadableHelp: 'Repair or reset the saved value before it can be used.',
    notEvaluatedHelp: 'Correct the environment value before evaluating fallbacks.',
    storedHelp: 'Stored under the Floppy data directory.',
    defaultHelp: 'No saved override. The default is {port}.',
    environmentTitle: 'Environment override is active',
    environmentBody: 'controls this instance. This form cannot replace it. Change or remove the environment variable, then restart Floppy.',
    configEnvironmentTitle: 'Environment server port is invalid',
    configSavedTitle: 'Saved server port cannot be read',
    configAdminTitle: 'Server port configuration needs administrator attention',
    configAdminBody: 'Detailed configuration errors and recovery controls are hidden for this account.',
    configEnvironmentHelp: 'Correct {name} before you restart Floppy.',
    configSavedHelp: 'Reset the saved value below, or correct the file before you restart Floppy.',
    formTitle: 'Internal listener',
    formHelp: 'Use an integer from 1 through 65535. Saving changes the next listener value. It does not restart Floppy.',
    portLabel: 'Port',
    portHelp: 'Priority: {name}, then the saved value, then {port}.',
    save: 'Save port',
    reset: 'Reset saved value',
    invalidPort: 'Use an integer from 1 through 65535.',
    readOnlyNote: 'Need to change the internal listener? Ask an instance administrator, or use the documented environment or CLI configuration for the host.',
    notesTitle: 'Deployment notes',
    notes: [
      '• For a normal host-port change, keep Floppy on 8000 and map another host port, for example 9000:8000.',
      '• If the internal listener must move, use the same target in the container mapping, for example 9000:9000.',
      '• If Floppy shares another container\'s network namespace, publish the selected port on the container that owns that namespace.',
      '• The private application hop remains internal and is not changed by this setting.',
    ],
  },
});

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
  buttonPalette = {},
  labels = {},
  icons = {},
}) {
  const colors = useColors(palette);
  const buttons = { ...defaultButtonPalette, ...buttonPalette, radius: buttonPalette.radius ?? colors.radius ?? defaultButtonPalette.radius };
  const copy = mergeLabels(defaultLabels.logs, labels);
  return <RowGroup title={copy.title} headingLevel={3} palette={colors} note={copy.intro}>
    <GroupBody>
    {logsSince || lastUncleanExit ? <Text style={[styles.copy, { color: colors.textMuted }]}>
      <>
        {logsSince ? format(copy.covers, { when: logsSince }) : ''}
        {lastUncleanExit ? `${logsSince ? ' ' : ''}${format(copy.lastUnclean, { when: lastUncleanExit })}` : ''}
      </>
    </Text> : null}
    <View style={styles.actions}>
      {isSuperuser ? <Button label={copy.download} busy={busy} icon={icons.download}
        onPress={onDownloadLogs} palette={buttons} width="auto" /> : null}
      {onDownloadDiagnostics ? <Button label={copy.downloadDiagnostics} busy={busy}
        icon={icons.download} tone={isSuperuser ? 'surface' : undefined}
        onPress={onDownloadDiagnostics} palette={buttons} width="auto" /> : null}
      <Button label={copy.bugReport} tone="surface" disabled={!onOpenUrl}
        onPress={() => onOpenUrl?.(bugReportUrl)} palette={buttons} width="auto" />
    </View>
    <StatusLine busy={busy} error={error} success={success} colors={colors}
      working={defaultLabels.working} />
    </GroupBody>
  </RowGroup>;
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
  buttonPalette = {},
  labels = {},
  icons = {},
}) {
  const colors = useColors(palette);
  const buttons = { ...defaultButtonPalette, ...buttonPalette, radius: buttonPalette.radius ?? colors.radius ?? defaultButtonPalette.radius };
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
    <RowGroup title={copy.title} headingLevel={3} palette={colors} note={`${copy.intro} ${copy.hosts}`}>
      <GroupedRow label={copy.cachedImages} value={String(count)} palette={colors} />
      <GroupedRow label={copy.diskUsage} value={size} palette={colors} />
      {isSuperuser ? <GroupedSwitchRow label={copy.toggleLabel} value={draft}
        onValueChange={setDraft} disabled={busy} palette={colors} /> :
        <GroupedRow label={copy.status} value={enabled ? copy.enabled : copy.disabled} palette={colors} />}
    </RowGroup>
    {isSuperuser ? <>
      <FormSaveBar dirty={draft !== saved} saving={busy} disabled={draft === saved}
        error={error} onSave={() => onSave?.(draft)} saveLabel={copy.save}
        palette={colors} buttonPalette={buttons} />
      <Button label={copy.clear} tone="ghost-danger" palette={buttons}
        onPress={() => { setConfirmError(''); setConfirming(true); }} />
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
      {isSuperuser && onReconcile ? <GroupBody>
        <Button label={copy.archiveReconcile} busy={archiveBusy} onPress={onReconcile}
          tone="surface" palette={buttons} />
      </GroupBody> : null}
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
        palette={colors} buttonPalette={buttons}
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
  buttonPalette = {},
  labels = {},
  icons = {},
}) {
  const colors = useColors(palette);
  const buttons = { ...defaultButtonPalette, ...buttonPalette, radius: buttonPalette.radius ?? colors.radius ?? defaultButtonPalette.radius };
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
    <GroupBody>
      <Button label={copy.clearAll} tone="ghost-danger" palette={buttons}
        onPress={() => { setConfirmError(''); setPending('all'); }} />
    </GroupBody>
  </RowGroup>
    {busyKind || error || success ? <StatusLine busy={busyKind ? format(copy.clearing, { kind: busyKind }) : ''}
      error={error} success={success} colors={colors} working={defaultLabels.working} /> : null}
    <ConfirmDialog visible={Boolean(pending)} title={confirmCopy.title} message={confirmCopy.message}
      warning={confirmCopy.warning} confirmLabel={confirmCopy.confirmLabel}
      busy={Boolean(busyKind)} error={confirmError} palette={colors} buttonPalette={buttons}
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
  buttonPalette = {},
  labels = {},
  icons = {},
}) {
  const colors = useColors(palette);
  const buttons = { ...defaultButtonPalette, ...buttonPalette, radius: buttonPalette.radius ?? colors.radius ?? defaultButtonPalette.radius };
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

  return <RowGroup title={copy.title} headingLevel={3} palette={colors} note={canManage ? copy.introManage : copy.introReadOnly}>
      <GroupedRow label={copy.runningListener} value={runtimePort ? String(runtimePort) : copy.notReported}
        detail={copy.runningHelp} palette={colors} />
      <GroupedRow label={copy.configuredPort} value={configuredPort ? String(configuredPort) : copy.unavailable}
        detail={configuredPort ? format(copy.configuredHelp, { source: configuredSource || 'default' }) : copy.configuredUnavailable}
        palette={colors} />
      {canManage ? <GroupedRow label={copy.savedFallback} value={savedLabel}
        detail={savedFallbackUnreadable ? copy.unreadableHelp
          : configErrorSource === 'environment' ? copy.notEvaluatedHelp
            : savedPort ? copy.storedHelp
              : format(copy.defaultHelp, { port: defaultPort })}
        palette={colors} /> : null}
    {environmentOverride ? <GroupBody>
      <Text style={[styles.noticeTitle, { color: colors.warning }]}>{copy.environmentTitle}</Text>
      <Text style={[styles.copy, { color: colors.textMuted }]}>
        <Text style={styles.mono}>{environmentName}</Text> {copy.environmentBody}
      </Text>
    </GroupBody> : null}
    {configError || configErrorPresent ? <GroupBody>
      <Text style={[styles.noticeTitle, { color: colors.danger }]}>{canManage
        ? configErrorSource === 'environment' ? copy.configEnvironmentTitle : copy.configSavedTitle
        : copy.configAdminTitle}</Text>
      <Text style={[styles.copy, { color: colors.textMuted }]}>{canManage
        ? configError
        : copy.configAdminBody}</Text>
      {canManage ? <Text style={[styles.copy, { color: colors.textMuted }]}>{configErrorSource === 'environment'
        ? format(copy.configEnvironmentHelp, { name: environmentName })
        : copy.configSavedHelp}</Text> : null}
    </GroupBody> : null}
    {canManage ? <GroupBody>
      <Text style={[styles.formTitle, { color: colors.text }]}>{copy.formTitle}</Text>
      <Text style={[styles.formHelp, { color: colors.textMuted }]}>{copy.formHelp}</Text>
      <GroupedTextRow label={copy.portLabel} keyboardType="number-pad" editable={!environmentOverride && !busy}
        onChangeText={setPort} value={port} error={formError} palette={colors}
        help={format(copy.portHelp, { name: environmentName, port: defaultPort })} />
      <Button label={copy.save} busy={busy} disabled={environmentOverride} onPress={save}
        palette={buttons} />
      {showReset ? <View style={styles.reset}>
        <Button label={copy.reset} tone="surface" disabled={busy} onPress={onReset}
          palette={buttons} width="auto" />
      </View> : null}
    </GroupBody> : <GroupBody>
      <Text style={[styles.copy, { color: colors.textMuted }]}>{copy.readOnlyNote}</Text>
    </GroupBody>}
    {busy || error || success ? <StatusLine busy={busy} error={error} success={success} colors={colors}
      working={defaultLabels.working} /> : null}
    <View style={styles.notes}>
      <Text style={[styles.notesTitle, { color: colors.text }]}>{copy.notesTitle}</Text>
      <View style={styles.noteList}>
        {(copy.notes || defaultLabels.serverPort.notes).map(note => <Text key={note}
          style={[styles.noteItem, { color: colors.textMuted }]}>{note}</Text>)}
      </View>
    </View>
  </RowGroup>;
}

const styles = StyleSheet.create({
  groupStack: { gap: 16, minWidth: 0 },
  copy: { fontSize: 14, lineHeight: 20 },
  status: { fontSize: 12, lineHeight: 17, marginTop: 8 },
  actions: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', gap: 12 },
  noticeTitle: { fontSize: 16, lineHeight: 24, fontWeight: '500' },
  mono: { fontFamily: 'Courier', fontSize: 13 },
  formTitle: { fontSize: 16, lineHeight: 24, fontWeight: '500', marginBottom: 4 },
  formHelp: { fontSize: 14, lineHeight: 20, marginBottom: 16 },
  reset: { marginTop: 12, alignSelf: 'flex-start' },
  notes: { marginTop: 20, maxWidth: 896 },
  notesTitle: { fontSize: 16, lineHeight: 24, fontWeight: '500' },
  noteList: { gap: 8, marginTop: 8 },
  noteItem: { fontSize: 14, lineHeight: 20 },
});
