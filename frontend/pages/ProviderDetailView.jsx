import React, { useEffect, useState } from 'react';
import { StyleSheet, View } from 'react-native';
import { ProviderActivityView } from '../providers/ProviderActivityView';
import { ProviderImportPanel } from '../providers/ProviderImportPanel';
import { InstallCredentials } from '../providers/InstallCredentials';
import { ProviderLinkCard } from '../providers/ProviderLinkCard';
import { AccountSettings } from '../providers/AccountSettings';
import { ProviderMetadataView } from '../providers/ProviderMetadataView';
import { ImportPreferencesCard } from '../providers/ImportSettings';
import { ProviderFileImportView } from '../providers/ProviderFileImportView';
import { ProviderPageView } from '../providers/ProviderPageView';
import { PlaylistTagsPreview } from '../providers/PlaylistTagsPreview';
import { ProviderSendView } from '../providers/ProviderSendView';
import { TrackerSyncView } from '../providers/TrackerSyncView';
import { ConfirmDialog } from '../settings/ConfirmDialog';
import { ProviderSettingsFormView } from '../providers/ProviderSettingsFormView';
import { ProviderSettingsView, accountSettingsModel, setupGuideProps } from '../providers/ProviderSettingsView';
import { GroupColumns, GroupNote, GroupedRow, RowGroup } from '../ui/GroupedRows';
import { Button } from '../ui/Button';
import { SetupGuide } from '../ui/SetupGuide';

export const providerDetailCopy = {
  testTitle: 'Test connection',
  testCopy: 'Check the saved server',
  testAction: 'Test',
  testFailed: 'The check failed. Try again.',
  noTracking: 'Connect your account to set up tracking.',
  openConnection: 'Open Connection',
  guidesSession: 'Sign in with your username and password to manage this.',
  catalogTitle: 'Catalog status',
  catalogLoading: 'Counting titles…',
  catalogFailed: 'Could not count the titles.',
  catalogEmpty: 'No titles to show yet.',
  importOptions: 'Import options',
  blocked: 'This import mode is not supported by this provider.',
  formSaved: 'Saved.',
  formFailed: 'Could not save these settings.',
  importQueued: 'Import queued. Progress appears under Activity.',
  uploading: 'Uploading',
  viewActivity: 'View activity',
  importFailed: 'Could not start the import.',
  readOnly: 'This account is view-only, so provider settings cannot be changed.',
};

// Titles for forms that carry none of their own. A form says which tab it belongs to (`tab`); these do not.
const FORMS_BY_TAB = {
  connection: ['koreader', 'seerr_settings'],
  tracking: ['jellyfin_events', 'plex_usernames', 'seerr_settings', 'group_scrobbled_anime'],
};
const FORM_TITLES = {
  jellyfin_events: 'Jellyfin Webhook Events',
  plex_usernames: 'Plex Webhook Filter',
  plex_mark_watched: 'Plex Watched Changes',
  koreader: 'KOReader',
  seerr_settings: 'Seerr Settings',
  group_scrobbled_anime: 'Media Server Scrobbles',
};

const messageOf = result => {
  const message = result?.messages?.at(-1);
  return message?.text || message || '';
};

function FormCard({ formKey, form, copy, t, onSaveForm, preferences, palette, plain = false, onOpenUrl }) {
  const [status, setStatus] = useState({ message: '', ok: true });
  const [question, setQuestion] = useState(null);
  // A switch that could not be saved goes back to its saved position.
  const [attempt, setAttempt] = useState(0);
  const answer = value => { question?.resolve(value); setQuestion(null); };
  async function save({ values }) {
    setStatus({ message: '', ok: true });
    try {
      setStatus({ message: messageOf(await onSaveForm?.(formKey, values)) || copy.formSaved, ok: true });
    } catch (reason) {
      setStatus({ message: reason?.message || copy.formFailed, ok: false });
      if ((form.fields || []).every(field => field.type === 'toggle')) setAttempt(count => count + 1);
    }
  }
  const card = <View style={styles.stack}>
    {/* The form keeps what is typed; new saved values from the server start it again. */}
    <ProviderSettingsFormView key={JSON.stringify([form.fields, form.submit, attempt])} instantSwitches form={form}
      title={plain ? undefined : form.title || (FORM_TITLES[formKey] && t(FORM_TITLES[formKey]))}
      preferences={preferences} palette={palette} onSubmit={save} onOpenUrl={onOpenUrl} labels={{ blocked: copy.blocked }}
      onConfirm={message => new Promise(resolve => { setQuestion({ message, resolve }); })}
      onSubmitError={reason => setStatus({ message: reason?.message || copy.formFailed, ok: false })} />
    {status.message ? <GroupNote tone={status.ok ? 'success' : 'danger'} palette={palette}>{status.message}</GroupNote> : null}
    {question ? <ConfirmDialog visible title={form.title || form.submit} message={question.message} confirmLabel={form.submit}
      palette={palette} onConfirm={() => answer(true)} onCancel={() => answer(false)} /> : null}
  </View>;
  return form.groupColumn ? <GroupColumns>{card}</GroupColumns> : card;
}

// Read-only facts an Activity tab leads with: a webhook's state, what was sent, titles that need a match.
function StatusGroups({ groups, onAction, onOpenUrl, palette }) {
  const [state, setState] = useState({ busy: '', error: '' });
  async function run(action) {
    setState({ busy: action.url, error: '' });
    try { await onAction?.(action.url); setState({ busy: '', error: '' }); } catch (reason) {
      setState({ busy: '', error: reason?.message || '' });
    }
  }
  return <>
    {groups.map(group => <RowGroup key={group.title} title={group.title} note={group.note || null} palette={palette}>
      {group.rows.map((row, index) => <GroupedRow key={`${row.label}-${index}`} palette={palette} label={row.label}
        multiline={Boolean(row.detail || row.action)} detail={row.detail || undefined} value={row.value}
        tone={row.tone === 'danger' ? 'danger' : undefined}
        accessory={row.action ? <View style={styles.rowActions}>
          {row.link ? <Button label={row.link.label} tone="surface" size="sm" width="auto" onPress={() => onOpenUrl?.(row.link.url)} /> : null}
          <Button label={row.action.label} tone="ghost-danger" size="sm" width="auto" busy={state.busy === row.action.url}
            disabled={Boolean(state.busy)} onPress={() => run(row.action)} />
        </View> : undefined} />)}
    </RowGroup>)}
    {state.error ? <GroupNote tone="danger" palette={palette}>{state.error}</GroupNote> : null}
  </>;
}

// How much of each add-on catalog Stremio can show. Counting reads the whole library, so it loads after the page.
function CatalogStatus({ onLoad, copy, palette }) {
  const [rows, setRows] = useState(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let active = true;
    onLoad().then(next => { if (active) setRows(next); }).catch(() => { if (active) setFailed(true); });
    return () => { active = false; };
    // Read once per visit; the server caches it.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  return <RowGroup title={copy.catalogTitle} palette={palette}>
    {rows?.length ? rows.map(row => <GroupedRow key={row.label} label={row.label} value={row.value}
      detail={row.detail || undefined} multiline={Boolean(row.detail)} palette={palette} />)
      : <GroupedRow label={failed ? copy.catalogFailed : rows ? copy.catalogEmpty : copy.catalogLoading} palette={palette} />}
  </RowGroup>;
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
      setStatus({ message: messageOf(result) || copy.formSaved, ok: true });
    } catch (reason) {
      setStatus({ message: reason?.message || copy.formFailed, ok: false });
    }
  };
  return <View style={styles.stack}>
    <ProviderMetadataView model={model} palette={palette} onOpenUrl={onOpenUrl}
      onLoadFieldPreferences={onLoadFieldPreferences} onSaveFieldPreferences={onSaveFieldPreferences}
      onSaveSource={action => run(onSaveSource)(action)} onMove={action => run(onMove)(action)}
      onSaveProxy={url => run(onSaveProxy)(url)} />
    {status.message ? <GroupNote tone={status.ok ? 'success' : 'danger'} palette={palette}>{status.message}</GroupNote> : null}
  </View>;
}

function formatSize(size) {
  if (!Number.isFinite(size) || size <= 0) return '';
  if (size < 1024 * 1024) return `${Math.max(1, Math.round(size / 1024))} KB`;
  return `${(size / (1024 * 1024)).toFixed(1)} MB`;
}

function FileImportCard({ model, copy, preferences, onImportFile, onUpload, onPostImport, onSaveForm, onImport, onTab, pickFiles, onOpenUrl, onOpenActivity, palette }) {
  const [status, setStatus] = useState({ message: '', ok: true, busy: false, done: false });
  const report = (message, ok, extra = {}) => setStatus({ message, ok, busy: false, done: false, ...extra });
  const fail = reason => report(reason?.message || copy.importFailed, false);

  // `source` is the chosen entry of a provider with several ways to import.
  async function submit({ values }, source = model) {
    // The web posts the page's own form: the browser streams a large export, and sign-in imports redirect.
    // The app has no form post, so it sends the same fields through the API.
    if (onPostImport) return onPostImport(source, values);
    if (source.native?.type === 'browser') return onOpenUrl?.(source.browserUrl);
    try {
      let result;
      if (source.native) {
        report('', true, { busy: true });
        result = source.native.type === 'form' ? await onSaveForm?.(source.native.key, values)
          : await onImport?.({ username: values.user, mode: values.mode, frequency: values.frequency, time: values.time, media_types: values.media_types });
      } else {
        const fields = (source.files || [{ field: source.fileField }]).map(file => file.field).filter(Boolean);
        const picked = fields.flatMap(field => [].concat(values?.[field] || []).map(file => ({ field, ...file })));
        if (!picked.length) return undefined;
        const [file] = picked;
        const size = formatSize(file.size);
        report(`${copy.uploading} ${file.name}${size ? ` (${size})` : ''}…`, true, { busy: true });
        // A provider that holds several connections says which one its single file belongs to.
        const accountId = source.hidden?.account_id;
        result = accountId ? await onImportFile?.({ name: file.name, content: file.text, contentBase64: file.base64, mode: values.mode, accountId, media_types: values.media_types })
          : await onUpload?.(picked.map(({ field, name, text, base64 }) => ({ field, name, content: text, contentBase64: base64 })),
            Object.fromEntries(Object.entries(values).filter(([name]) => !fields.includes(name))));
      }
      report(messageOf(result) || copy.importQueued, true, { done: true });
    } catch (reason) {
      fail(reason);
    }
    return undefined;
  }

  return <View style={styles.stack}>
    <ProviderFileImportView model={model.title ? model : { ...model, description: model.sources ? '' : model.description }}
      title={model.cardTitle || model.title || copy.importOptions}
      labels={{ blocked: copy.blocked }}
      preferences={preferences} pickFiles={pickFiles} onSubmit={submit}
      onOpenHref={(url, source) => (source.native?.type === 'tab' ? onTab?.(source.native.tab) : onOpenUrl?.(url))}
      onOpenUrl={onOpenUrl} onPickError={fail} onSubmitError={fail}
      palette={palette} />
    {status.message ? <GroupNote tone={status.busy ? undefined : status.ok ? 'success' : 'danger'} palette={palette}>{status.message}</GroupNote> : null}
    {status.done && onOpenActivity ? <Button label={copy.viewActivity} tone="surface" size="base" width="auto" onPress={onOpenActivity} /> : null}
  </View>;
}

// Forms a provider generates per saved connection (one set each) name their own tab in the model.
function connectionFormKeys(tab, forms) {
  const fixed = new Set(Object.values(FORMS_BY_TAB).flat());
  return Object.keys(forms || {}).filter(key => !fixed.has(key) && forms[key]?.tab === tab);
}

function formKeys(tab, forms) {
  return [...(FORMS_BY_TAB[tab] || []).filter(key => forms?.[key]), ...connectionFormKeys(tab, forms)];
}

function FormStack({ tab, forms, copy, t, onSaveForm, preferences, palette, plain, onOpenUrl, after = false }) {
  // A form marked `after` follows the account card: it may depend on the keys saved there.
  const keys = formKeys(tab, forms).filter(key => (forms[key].placement === 'after') === after);
  return keys.map(key => <FormCard key={key} formKey={key} form={forms[key]} copy={copy} t={t}
    onSaveForm={onSaveForm} preferences={preferences} palette={palette} plain={plain} onOpenUrl={onOpenUrl} />);
}

function TestCard({ copy, onTest, palette }) {
  const [state, setState] = useState({ busy: false, message: '', ok: true });
  async function run() {
    setState({ busy: true, message: '', ok: true });
    try {
      const result = await onTest?.();
      setState({ busy: false, message: result?.message || '', ok: result?.ok !== false });
    } catch (reason) {
      setState({ busy: false, message: reason?.message || copy.testFailed, ok: false });
    }
  }
  return <View style={styles.stack}>
    <RowGroup title={copy.testTitle} palette={palette}>
      <GroupedRow label={copy.testCopy} palette={palette}
        accessory={<Button label={copy.testAction} busy={state.busy} disabled={state.busy} width="auto" size="sm" tone="surface" onPress={run} />} />
    </RowGroup>
    {state.message ? <GroupNote tone={state.ok ? 'success' : 'danger'} palette={palette}>{state.message}</GroupNote> : null}
  </View>;
}

/** Asks the service whether a saved sign-in still works once the tab is drawn, and speaks up only if it does not. */
function AccountCheck({ copy, onTest, onOpenConnection, palette }) {
  const [message, setMessage] = useState('');
  useEffect(() => {
    let live = true;
    Promise.resolve(onTest?.()).then(result => { if (live && result?.ok === false) setMessage(result.message || copy.testFailed); }).catch(() => {});
    return () => { live = false; };
    // Once per visit: reading the tab again after the check must not start another.
  }, []);
  return message ? <RowGroup palette={palette}>
    <GroupedRow label={message} tone="danger" chevron onPress={onOpenConnection} palette={palette} />
  </RowGroup> : null;
}

/**
 * One provider, every tab, on the web and in the app: the page shell with each tab body drawn from the
 * provider detail payload. Handlers return promises so the shared cards show their own saving, error and
 * retry states. `onPostImport` and `onBrowserConnect` exist only on the web, where the page can post a real
 * form; without them imports go through the API and sign-ins through the link card.
 */
export function ProviderDetailView({
  detail,
  tab,
  labels,
  palette = {},
  linkPropsForUrl,
  onTab,
  onNavigate,
  onConnect,
  onBrowserConnect,
  onDisconnect,
  onSaveCredentials,
  onClearCredentials,
  onSetDefault,
  onSaveForm,
  onImportFile,
  onUpload,
  onPostImport,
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
  onFetchActivity,
  onActivityAction,
  renderSheet,
  onLoadCatalogs,
  installCredentials,
  onSaveSource,
  onLoadFieldPreferences,
  onSaveFieldPreferences,
  onMove,
  onSaveProxy,
  onSendStep,
  onPlaylistTagsStep,
  onTrackerStep,
  onReview,
}) {
  const { page, connection, settingsModel, readOnly, slug } = detail;
  const t = text => page.labels?.[text] ?? text;
  const copy = { ...Object.fromEntries(Object.entries(providerDetailCopy).map(([key, text]) => [key, t(text)])), ...(labels || {}) };
  const model = { ...page, tab };
  const linkable = Boolean(connection.canLink && onStartLink && (!onBrowserConnect || connection.account?.link));
  const browserConnect = connection.mode === 'browser' && !linkable ? onBrowserConnect : undefined;
  // The live choice from the preferences card, shared with every import control.
  const [preferences, setPreferences] = useState(detail.importPreferences?.values);
  useEffect(() => { setPreferences(detail.importPreferences?.values); }, [detail.importPreferences]);
  const hasTab = key => Object.keys(page.urls || {}).includes(key);
  const openTab = key => () => onTab?.(key);

  function selectTab(url, item) {
    const keys = Object.keys(page.urls || {});
    const key = item?.key && keys.includes(item.key) ? item.key : keys.find(name => page.urls[name] === url);
    if (key) onTab?.(key);
    else onNavigate?.(url);
  }

  const formProps = { forms: detail.forms, copy, t, onSaveForm, preferences, palette, onOpenUrl };
  const forms = <FormStack key={`forms-${tab}`} tab={tab} {...formProps} />;
  const guides = (settingsModel.setupGuides || []).map((guide, index) => <SetupGuide key={`guide-${index}`} grouped
    {...setupGuideProps(guide, settingsModel.guideCopy, page.labels)} onCopy={onCopy} onOpenLink={onOpenUrl}
    onAction={onSaveForm ? key => onSaveForm(key, {}) : undefined}
    palette={palette} />);
  const guideContent = settingsModel.guidesSessionRequired
    ? <GroupNote key="guides" palette={palette}>{copy.guidesSession}</GroupNote> : guides;

  const linkAccount = connection.mode === 'browser' && linkable ? <ProviderLinkCard
    label={page.provider?.label} needsServerUrl={slug === 'storyteller'} palette={palette}
    onStart={onStartLink} onPoll={onPollLink} onCancel={onCancelLink} onOpenUrl={onOpenUrl} onCopy={onCopy}
    onConnected={onLinked} initialDevice={connection.account?.device || undefined}
    renderIdle={connection.account && slug !== 'storyteller' ? ({ onConnect: connect, error }) => <View style={styles.stack}>
      <AccountSettings model={accountSettingsModel(connection.account, page.labels)}
        onConnect={connect} onDisconnect={onDisconnect} onFollowUp={followUp => onOpenUrl?.(followUp?.url)} palette={palette} />
      {error ? <GroupNote tone="danger" palette={palette}>{error}</GroupNote> : null}
    </View> : undefined} /> : null;
  const accountContent = slug === 'koreader' && connection.account ? <AccountSettings
    model={accountSettingsModel(connection.account, page.labels)} onDisconnect={onDisconnect}
    formContent={<FormStack tab="connection" {...formProps} plain />}
    palette={palette} /> : linkAccount;

  const importCard = (card, extra = {}) => <FileImportCard model={{ ...card, websiteLinkProps: linkPropsForUrl?.(card.website) }} copy={copy} onImportFile={onImportFile}
    onUpload={onUpload} onPostImport={onPostImport} preferences={preferences} onSaveForm={onSaveForm} onImport={onImport}
    onTab={onTab} pickFiles={pickFiles} onOpenUrl={onOpenUrl} onOpenActivity={hasTab('activity') ? openTab('activity') : undefined}
    palette={palette} {...extra} />;
  const tracker = detail.trackerSync ? <TrackerSyncView model={detail.trackerSync} request={onTrackerStep} palette={palette}
    onConnect={openTab('connection')} onOpenTitle={onOpenUrl} settings={<FormStack tab="sync" {...formProps} />} /> : null;

  const bodies = {
    connection: () => <>
      {slug === 'koreader' ? null : forms}
      <ProviderSettingsView renderSheet={renderSheet} model={settingsModel} accountContent={accountContent}
        tab="connection" palette={palette} linkPropsForUrl={linkPropsForUrl}
        onSave={onSaveCredentials} onClear={onClearCredentials} onSetDefault={onSetDefault}
        onConnect={browserConnect || onConnect} onDisconnect={onDisconnect}
        onFollowUp={onOpenUrl} onOpenLink={onOpenUrl} onCopy={onCopy} />
      {!connection.account ? linkAccount : null}
      <FormStack key="forms-after" tab="connection" {...formProps} after />
      {connection.canTest && connection.account?.saved !== false ? <TestCard copy={copy} onTest={onTest} palette={palette} /> : null}
    </>,
    tracking: () => <>
      {guideContent}
      {forms}
      {slug === 'stremio' && onLoadCatalogs ? <CatalogStatus onLoad={onLoadCatalogs} copy={copy} palette={palette} /> : null}
      {slug === 'stremio' && installCredentials ? <InstallCredentials {...installCredentials} onCopy={onCopy} palette={palette} /> : null}
      {!settingsModel.guidesSessionRequired && !guides.length && !formKeys('tracking', detail.forms).length ? <>
        <RowGroup palette={palette}><GroupedRow label={copy.noTracking} palette={palette} /></RowGroup>
        {hasTab('connection') ? <Button label={copy.openConnection} width="full" size="base" onPress={openTab('connection')} /> : null}
      </> : null}
    </>,
    import: () => <>
      {detail.checkOnOpen && onTest ? <AccountCheck key={slug} copy={copy} onTest={onTest} onOpenConnection={openTab('connection')} palette={palette} /> : null}
      {guides}
      {detail.importPreferences && onSavePreferences && !detail.fileImports?.some(upload => upload.preferences) ? <ImportPreferencesCard
        model={importPreferencesModel(detail.importPreferences)} onValuesChange={setPreferences} onSave={onSavePreferences} palette={palette} /> : null}
      {detail.accountImport ? <ProviderImportPanel model={detail.accountImport} preferences={preferences} onSync={onSync}
        onOpenConnection={openTab('connection')} t={t} palette={palette} /> : null}
      {detail.accountImport?.connect ? null : forms}
      {detail.fileImport ? importCard(detail.fileImport) : null}
      {detail.importReview ? <RowGroup palette={palette}><GroupedRow label={detail.importReview.label} chevron palette={palette}
        onPress={onReview || (() => (onNavigate || onOpenUrl)?.(detail.importReview.url))} /></RowGroup> : null}
      {(detail.fileImports || []).map(upload => <React.Fragment key={upload.id}>
        {upload.preferences ? <ImportPreferencesCard model={importPreferencesModel(upload.preferences)}
          onSave={upload.preferences.post ? values => onSaveForm?.(upload.preferences.post.formKey,
            { [upload.preferences.post.field]: values.frequency === upload.preferences.post.onValue }) : undefined}
          palette={palette} /> : null}
        {importCard(upload)}
      </React.Fragment>)}
      {detail.forms?.plex_mark_watched ? <FormCard formKey="plex_mark_watched" form={detail.forms.plex_mark_watched} {...formProps} /> : null}
      {page.playlistTags ? <PlaylistTagsPreview model={page.playlistTags} request={onPlaylistTagsStep} palette={palette} /> : null}
    </>,
    activity: () => <>
      <StatusGroups groups={detail.statusGroups || []} onAction={onActivityAction} onOpenUrl={onOpenUrl} palette={palette} />
      {detail.trackerSync?.reportOnly ? tracker : forms}
      {onFetchActivity ? <ProviderActivityView model={{ labels: page.labels }} t={t} palette={palette} renderSheet={renderSheet}
        onFetch={onFetchActivity} onAction={({ action, values }) => onActivityAction(action, values)} onCopy={onCopy} /> : null}
    </>,
    // One idle template for every provider: a custom Sync view only draws once connected.
    sync: () => page.connectFirst ? <>
      <RowGroup palette={palette}><GroupedRow label={page.connectFirst.text} palette={palette} /></RowGroup>
      <Button label={page.connectFirst.label} width="full" size="base" onPress={openTab('connection')} />
    </> : detail.trackerSync ? tracker : <>
      {page.send ? <ProviderSendView send={page.send} request={onSendStep} palette={palette} /> : null}
      {forms}
    </>,
    metadata: () => <MetadataActions model={model} copy={copy} palette={palette} onOpenUrl={onNavigate || onOpenUrl}
      onSaveSource={onSaveSource} onMove={onMove} onSaveProxy={onSaveProxy}
      onLoadFieldPreferences={onLoadFieldPreferences} onSaveFieldPreferences={onSaveFieldPreferences} />,
  };
  const body = bodies[tab];
  const slots = body ? { [tab]: <View style={styles.sections}>
    {readOnly && tab !== 'activity' ? <GroupNote palette={palette}>{copy.readOnly}</GroupNote> : null}
    {body()}
  </View> } : {};

  return <ProviderPageView model={model} slots={slots} palette={palette}
    onNavigate={selectTab} onOpenUrl={onNavigate || onOpenUrl} />;
}

const styles = StyleSheet.create({
  sections: { gap: 24, minWidth: 0 },
  stack: { gap: 12, minWidth: 0 },
  rowActions: { flexDirection: 'row', gap: 8 },
});
