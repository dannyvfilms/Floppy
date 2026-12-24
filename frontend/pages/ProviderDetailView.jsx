import React, { useEffect, useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';
import { ProviderActivityList, ProviderImportPanel } from '../providers/ProviderImportPanel';
import { ProviderLinkCard } from '../providers/ProviderLinkCard';
import { AccountSettings } from '../providers/AccountSettings';
import { ProviderMetadataView } from '../providers/ProviderMetadataView';
import { ImportPreferencesCard } from '../providers/ImportSettings';
import { ProviderFileImportView } from '../providers/ProviderFileImportView';
import { ProviderPageView } from '../providers/ProviderPageView';
import { ProviderSendView } from '../providers/ProviderSendView';
import { TrackerSyncView } from '../providers/TrackerSyncView';
import { ConfirmDialog } from '../settings/ConfirmDialog';
import { ProviderSettingsFormView } from '../providers/ProviderSettingsFormView';
import { ProviderSettingsView, accountSettingsModel, setupGuideProps } from '../providers/ProviderSettingsView';
import { GroupNote, RowGroup } from '../ui/GroupedRows';
import { Button } from '../ui/Button';
import { SetupGuide } from '../ui/SetupGuide';

export const providerDetailCopy = {
  browserTitle: 'Connect in your browser',
  browserCopy: 'This provider signs in through its own page. Finish there, then come back and refresh.',
  browserAction: 'Open in browser',
  statusTitle: 'Connection status',
  testTitle: 'Test connection',
  testCopy: 'Check that the saved server still accepts the connection.',
  testAction: 'Test connection',
  testing: 'Testing…',
  syncTitle: 'Sync',
  syncCopy: 'Watched-state sync directions and conflicts are managed in Connections.',
  syncAction: 'Open Connections',
  noTracking: 'Tracking for this provider is set up on the server.',
  formSaved: 'Saved.',
  formFailed: 'Could not save these settings.',
  importQueued: 'Import queued. Progress appears under Activity.',
  uploading: 'Uploading',
  viewActivity: 'View activity',
  importFailed: 'Could not start the import.',
  readOnly: 'This account is view-only, so provider settings cannot be changed.',
};

// Option forms the detail payload lists under `forms`, by the tab that shows them
// on the web. Each saves through the adapter and reports its own result.
const FORMS_BY_TAB = {
  connection: ['koreader', 'seerr_settings'],
  tracking: ['jellyfin_events', 'plex_usernames', 'seerr_settings', 'group_scrobbled_anime'],
  import: ['plex_mark_watched'],
};
const FORM_TITLES = {
  jellyfin_events: 'Jellyfin Webhook Events',
  plex_usernames: 'Plex Webhook Filter',
  plex_mark_watched: 'Plex Watched Changes',
  koreader: 'KOReader',
  seerr_settings: 'Seerr Settings',
  group_scrobbled_anime: 'Media Server Scrobbles',
};

function FormCard({ formKey, form, copy, onSaveForm, preferences, palette, plain = false }) {
  const [status, setStatus] = useState({ message: '', ok: true });
  const [question, setQuestion] = useState(null);
  const answer = value => { question?.resolve(value); setQuestion(null); };
  async function save({ values }) {
    setStatus({ message: '', ok: true });
    try {
      await onSaveForm?.(formKey, values);
      setStatus({ message: copy.formSaved, ok: true });
    } catch (reason) {
      setStatus({ message: reason?.message || copy.formFailed, ok: false });
    }
  }
  return <View style={styles.stack}>
    <ProviderSettingsFormView form={form} title={plain ? undefined : FORM_TITLES[formKey] || form.title}
      preferences={preferences} palette={palette} onSubmit={save}
      onConfirm={message => new Promise(resolve => { setQuestion({ message, resolve }); })}
      onSubmitError={reason => setStatus({ message: reason?.message || copy.formFailed, ok: false })} />
    {status.message ? <Text accessibilityLiveRegion="polite"
      style={[styles.copy, { color: status.ok ? palette.success : palette.danger }]}>{status.message}</Text> : null}
    {question ? <ConfirmDialog visible title={form.title} message={question.message} confirmLabel={form.submit}
      palette={palette} onConfirm={() => answer(true)} onCancel={() => answer(false)} /> : null}
  </View>;
}

// The shared import-preference card, fed the same options the web island builds.
function importPreferencesModel(initial) {
  const t = text => initial.labels?.[text] ?? text;
  const options = list => list.map(option => ({ ...option, label: t(option.label) }));
  return {
    title: initial.title || t('Import preferences'),
    profile: initial.profile,
    editable: initial.editable,
    fixed: initial.fixed,
    fixedFrequency: initial.fixedFrequency,
    fixedFrequencyHelp: initial.fixedFrequencyHelp,
    values: initial.values || {},
    statuses: initial.statuses || [],
    tags: initial.tags || [],
    tagNames: initial.tagNames || [],
    hideTime: initial.hideTime,
    note: initial.note,
    modeOptions: initial.modeOptions || options([{ value: 'history', label: 'History' }, { value: 'watchlist', label: 'Watchlist' },
      { value: 'update_collection', label: 'Collection' }]),
    overrideOptions: initial.overrideOptions || options([{ value: 'new', label: 'New Items Only' }, { value: 'overwrite', label: 'Overwrite Existing' }]),
    frequencyOptions: initial.frequencyOptions || options([{ value: 'once', label: 'One Time Import' }, { value: 'daily', label: 'Every Day' },
      { value: '2days', label: 'Every 2 Days' }]),
    labels: initial.labels || {},
  };
}

// The metadata tab with a result line for its save, move and proxy actions.
function MetadataActions({ model, copy, onSaveSource, onLoadFieldPreferences, onSaveFieldPreferences, onMove, onSaveProxy, palette, onOpenUrl }) {
  const [status, setStatus] = useState({ message: '', ok: true });
  const run = action => async (...args) => {
    setStatus({ message: '', ok: true });
    try {
      const result = await action?.(...args);
      setStatus({ message: result?.messages?.[0]?.text || result?.messages?.[0] || copy.formSaved, ok: true });
    } catch (reason) {
      setStatus({ message: reason?.message || copy.formFailed, ok: false });
    }
  };
  return <View style={styles.stack}>
    <ProviderMetadataView model={model} palette={palette} onOpenUrl={onOpenUrl}
      onLoadFieldPreferences={onLoadFieldPreferences} onSaveFieldPreferences={onSaveFieldPreferences}
      onSaveSource={action => run(onSaveSource)(action)} onMove={action => run(onMove)(action)}
      onSaveProxy={url => run(onSaveProxy)(url)} />
    {status.message ? <Text accessibilityLiveRegion="polite"
      style={[styles.copy, { color: status.ok ? palette.success : palette.danger }]}>{status.message}</Text> : null}
  </View>;
}

function formatSize(size) {
  if (!Number.isFinite(size) || size <= 0) return '';
  if (size < 1024 * 1024) return `${Math.max(1, Math.round(size / 1024))} KB`;
  return `${(size / (1024 * 1024)).toFixed(1)} MB`;
}

function FileImportCard({ model, copy, preferences, onImportFile, onSaveForm, onImport, onTab, pickFiles, onOpenUrl, onOpenActivity, palette }) {
  const [status, setStatus] = useState({ message: '', ok: true, busy: false, done: false });
  // `source` is the chosen entry of a provider with several ways to import.
  async function submit({ values }, source = model) {
    if (source.native) {
      setStatus({ message: '', ok: true, busy: true, done: false });
      try {
        if (source.native.type === 'form') await onSaveForm?.(source.native.key, values);
        else await onImport?.({ username: values.user, mode: values.mode, frequency: values.frequency, time: values.time });
        setStatus({ message: copy.importQueued, ok: true, busy: false, done: true });
      } catch (reason) {
        setStatus({ message: reason?.message || copy.importFailed, ok: false, busy: false, done: false });
      }
      return;
    }
    const picked = values?.[source.fileField];
    const file = Array.isArray(picked) ? picked[0] : null;
    if (!file) return;
    const size = formatSize(file.size);
    setStatus({ message: `${copy.uploading} ${file.name}${size ? ` (${size})` : ''}…`, ok: true, busy: true, done: false });
    try {
      await onImportFile?.({
        name: file.name, content: file.text, contentBase64: file.base64, mode: values.mode,
        // A provider that holds several connections says which one this file belongs to.
        accountId: source.hidden?.account_id,
      });
      setStatus({ message: copy.importQueued, ok: true, busy: false, done: true });
    } catch (reason) {
      setStatus({ message: reason?.message || copy.importFailed, ok: false, busy: false, done: false });
    }
  }
  const fail = reason => setStatus({ message: reason?.message || copy.importFailed, ok: false, busy: false, done: false });
  return <View style={styles.stack}>
    <ProviderFileImportView model={model.title ? model : { ...model, description: '' }}
      title={model.cardTitle || model.title || (model.sources ? copy.importOptions || 'Import options' : model.description)}
      preferences={preferences} pickFiles={pickFiles} onSubmit={submit}
      onOpenHref={(url, source) => (source.native?.type === 'tab' ? onTab?.(source.native.tab) : onOpenUrl?.(url))}
      onOpenUrl={onOpenUrl} onPickError={fail} onSubmitError={fail}
      palette={palette} />
    {status.message ? <Text accessibilityLiveRegion="polite"
      style={[styles.copy, { color: status.ok ? (status.done ? palette.success : palette.textMuted) : palette.danger }]}>{status.message}</Text> : null}
    {status.done && onOpenActivity ? <View style={styles.row}>
      <Button label={copy.viewActivity} tone="surface" onPress={onOpenActivity} />
    </View> : null}
  </View>;
}

// Forms a provider generates per saved connection (one set each) name their own tab in the model.
function connectionFormKeys(tab, forms) {
  const fixed = new Set(Object.values(FORMS_BY_TAB).flat());
  return Object.keys(forms || {}).filter(key => !fixed.has(key) && forms[key]?.tab === tab);
}

function FormStack({ tab, forms, copy, onSaveForm, preferences, palette, plain }) {
  const keys = [...(FORMS_BY_TAB[tab] || []).filter(key => forms?.[key]), ...connectionFormKeys(tab, forms)];
  return keys.map(key => <FormCard key={key} formKey={key} form={forms[key]} copy={copy}
    onSaveForm={onSaveForm} preferences={preferences} palette={palette} plain={plain} />);
}

function TestCard({ copy, onTest, palette }) {
  const [state, setState] = useState({ busy: false, message: '', ok: true });
  async function run() {
    setState({ busy: true, message: '', ok: true });
    try {
      const result = await onTest?.();
      setState({ busy: false, message: result?.message || '', ok: result?.ok !== false });
    } catch (reason) {
      setState({ busy: false, message: reason?.message || 'The check failed. Try again.', ok: false });
    }
  }
  return <View style={styles.stack}>
    <RowGroup title={copy.testTitle} palette={palette} note={copy.testCopy} />
    <Button label={state.busy ? copy.testing : copy.testAction} busy={state.busy} disabled={state.busy}
      width="full" tone="surface" onPress={run} />
    {state.message ? <GroupNote tone={state.ok ? 'success' : 'danger'} palette={palette}>{state.message}</GroupNote> : null}
  </View>;
}

/**
 * Native provider detail: the shared provider page shell with every tab body
 * supplied from the provider detail API model. Handlers return promises so the
 * shared cards can show their own saving, error and retry states.
 */
export function ProviderDetailView({
  detail,
  tab,
  labels,
  palette = {},
  onTab,
  onConnect,
  onDisconnect,
  onSaveCredentials,
  onClearCredentials,
  onSaveForm,
  onImportFile,
  onSavePreferences,
  pickFiles,
  onOpenUrl,
  onCopy,
  onStartLink,
  onPollLink,
  onCancelLink,
  onLinked,
  onTest,
  onSync,
  onImport,
  onDeleteSchedule,
  onOpenConnections,
  onOpenActivity,
  onSaveSource,
  onLoadFieldPreferences,
  onSaveFieldPreferences,
  onMove,
  onSaveProxy,
  stremioInstallContent,
  onSendStep,
  onTrackerStep,
}) {
  const copy = { ...providerDetailCopy, ...(labels || {}) };
  const { page, connection, settingsModel, schedules, activity, readOnly, slug } = detail;
  const model = { ...page, tab };
  const linkable = Boolean(connection.canLink && onStartLink);
  // The live choice from the preferences card, shared with every import control.
  const [preferences, setPreferences] = useState(detail.importPreferences?.values);
  useEffect(() => { setPreferences(detail.importPreferences?.values); }, [detail.importPreferences]);

  function selectTab(url, item) {
    const keys = Object.keys(page.urls || {});
    const key = item?.key && keys.includes(item.key) ? item.key : keys.find(name => page.urls[name] === url);
    if (key) onTab?.(key);
  }

  const guideList = (settingsModel.setupGuides || []).map((guide, index) => <SetupGuide key={`guide-${index}`} grouped
    {...setupGuideProps(guide, settingsModel.guideCopy, page.labels)} onCopy={onCopy} onOpenLink={onOpenUrl}
    onAction={onSaveForm ? key => onSaveForm(key, {}) : undefined}
    palette={palette} />);

  const formProps = { forms: detail.forms, copy, onSaveForm, preferences: detail.importPreferences?.values, palette };
  const browserAccount = connection.mode === 'browser' && linkable ? <ProviderLinkCard
    label={page.provider?.label} needsServerUrl={slug === 'storyteller'} palette={palette}
    onStart={onStartLink} onPoll={onPollLink} onCancel={onCancelLink} onOpenUrl={onOpenUrl} onCopy={onCopy}
    onConnected={onLinked} initialDevice={connection.account?.device || undefined}
    renderIdle={connection.account && slug !== 'storyteller' ? ({ onConnect: connect, error }) => <View style={styles.stack}>
      <AccountSettings model={accountSettingsModel(connection.account, page.labels)}
        onConnect={connect} onDisconnect={onDisconnect} palette={palette} />
      {error ? <Text accessibilityRole="alert" style={[styles.copy, { color: palette.danger }]}>{error}</Text> : null}
    </View> : undefined} /> : null;
  const accountContent = slug === 'koreader' && connection.account ? <AccountSettings
    model={accountSettingsModel(connection.account, page.labels)} onDisconnect={onDisconnect}
    formContent={<FormStack tab="connection" {...formProps} plain />}
    palette={palette} /> : browserAccount;
  // A heading for the forms, not a card around them: each form is its own card.
  const seerrForm = slug === 'seerr' ? <View style={styles.stack}>
    <RowGroup title="Seerr Integration" palette={palette}
      note="Use a Seerr webhook to automatically add requested/approved media into Floppy." />
    <FormStack tab={tab} {...formProps} />
  </View> : null;
  const tracker = detail.trackerSync ? <TrackerSyncView model={detail.trackerSync} request={onTrackerStep} palette={palette}
    onConnect={() => onTab?.('connection')} onOpenTitle={onOpenUrl}
    settings={<FormStack tab="sync" {...formProps} />} /> : null;
  const slots = {
    connection: <View style={styles.stack}>
      {readOnly ? <Text style={[styles.copy, { color: palette.warning }]}>{copy.readOnly}</Text> : null}
      {connection.mode === 'browser' && !linkable ? <View style={styles.stack}>
        <RowGroup title={copy.browserTitle} palette={palette} note={copy.browserCopy} />
        <Button label={copy.browserAction} width="full" onPress={() => onOpenUrl?.(connection.browserUrl)} />
      </View> : null}
      {slug === 'seerr' ? seerrForm : slug === 'koreader' ? null : <FormStack tab="connection" {...formProps} />}
      {connection.canTest ? <TestCard copy={copy} onTest={onTest} palette={palette} /> : null}
      <ProviderSettingsView model={settingsModel} accountContent={accountContent}
        tab="connection" palette={palette}
        onSave={onSaveCredentials} onClear={onClearCredentials} onConnect={onConnect} onDisconnect={onDisconnect}
        onOpenLink={onOpenUrl} onCopy={onCopy} />
      {!connection.account ? browserAccount : null}
    </View>,
    tracking: <View style={styles.stack}>
      {settingsModel.guidesSessionRequired ? <Text style={[styles.copy, { color: palette.textMuted }]}>Sign in with your username and password to manage this.</Text> : guideList.length ? guideList : (detail.forms && FORMS_BY_TAB.tracking.some(key => detail.forms[key]) ? null
        : <Text style={[styles.copy, { color: palette.textMuted }]}>{copy.noTracking}</Text>)}
      {slug === 'seerr' ? seerrForm : <FormStack tab="tracking" {...formProps} />}
      {slug === 'stremio' ? stremioInstallContent : null}
    </View>,
    import: <View style={styles.stack}>
      {detail.importPreferences && onSavePreferences && !detail.fileImports?.some(upload => upload.preferences) ? <ImportPreferencesCard model={importPreferencesModel(detail.importPreferences)}
        onSave={values => { setPreferences(values); return onSavePreferences(values); }}
        palette={palette} /> : null}
      {detail.fileImport?.sources ? <FileImportCard model={detail.fileImport} copy={copy} onImportFile={onImportFile}
        preferences={preferences} onSaveForm={onSaveForm} onImport={onImport} onTab={onTab}
        pickFiles={pickFiles} onOpenUrl={onOpenUrl} onOpenActivity={onOpenActivity ? () => onOpenActivity('activity') : undefined}
        palette={palette} /> : null}
      <ProviderImportPanel slug={slug}
        connection={detail.fileImport?.sources ? { ...connection, canSchedule: false } : connection}
        schedules={schedules} hasFileImport={Boolean(detail.fileImport || detail.fileImports?.length)}
        defaults={preferences} palette={palette}
        onSync={onSync} onImport={onImport} onDeleteSchedule={onDeleteSchedule} />
      {detail.fileImport && !detail.fileImport.sources ? <FileImportCard model={detail.fileImport} copy={copy} onImportFile={onImportFile}
        preferences={preferences} onSaveForm={onSaveForm} onImport={onImport} onTab={onTab}
        pickFiles={pickFiles} onOpenUrl={onOpenUrl} onOpenActivity={onOpenActivity ? () => onOpenActivity('activity') : undefined}
        palette={palette} /> : null}
      <FormStack tab="import" {...formProps} />
      {(detail.fileImports || []).map(upload => <React.Fragment key={upload.id}>
        {upload.preferences ? <ImportPreferencesCard model={importPreferencesModel(upload.preferences)}
          onSave={upload.preferences.post ? values => onSaveForm?.(upload.preferences.post.formKey,
            { [upload.preferences.post.field]: values.frequency === upload.preferences.post.onValue }) : undefined}
          palette={palette} /> : null}
        <FileImportCard model={upload} copy={copy} onTab={onTab}
          preferences={preferences} onSaveForm={onSaveForm} onImportFile={onImportFile} pickFiles={pickFiles} onOpenUrl={onOpenUrl}
          onOpenActivity={onOpenActivity ? () => onOpenActivity('activity') : undefined}
          palette={palette} />
      </React.Fragment>)}
    </View>,
    activity: <View style={styles.stack}>
      {detail.trackerSync?.reportOnly ? tracker : <FormStack tab="activity" {...formProps} />}
      <ProviderActivityList activity={activity} schedules={schedules} palette={palette} />
    </View>,
    sync: detail.trackerSync ? tracker : page.connectFirst ? <View style={styles.stack}>
      <GroupNote palette={palette}>{page.connectFirst.text}</GroupNote>
      <Button label={page.connectFirst.label} width="full" onPress={() => onTab?.('connection')} />
    </View> : page.send ? <ProviderSendView send={page.send} request={onSendStep}
      palette={palette} /> : connectionFormKeys('sync', detail.forms).length
      ? <View style={styles.stack}><FormStack tab="sync" {...formProps} /></View>
      : <View style={styles.stack}>
        <RowGroup title={copy.syncTitle} palette={palette} note={copy.syncCopy} />
        <Button label={copy.syncAction} width="full" tone="surface" onPress={onOpenConnections} />
      </View>,
    metadata: <MetadataActions model={model} copy={copy} palette={palette} onOpenUrl={onOpenUrl}
      onSaveSource={onSaveSource} onMove={onMove} onSaveProxy={onSaveProxy}
      onLoadFieldPreferences={onLoadFieldPreferences} onSaveFieldPreferences={onSaveFieldPreferences} />,
  };

  return <ProviderPageView model={model} slots={slots} palette={palette}
    onNavigate={selectTab} onOpenUrl={onOpenUrl} />;
}

const styles = StyleSheet.create({
  stack: { gap: 12 },
  row: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  copy: { fontSize: 13, lineHeight: 19 },
});
